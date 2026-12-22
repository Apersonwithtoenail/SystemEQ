#!/usr/bin/env python3
import gi, subprocess, json, os, re, math, threading, time, struct, shutil
try:
    import numpy as np
except ImportError:
    np = None
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib
try:
    import cairo
except ImportError:
    cairo = None

BAND_MODES = {
    10: {
        "freqs": [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000],
        "q":     [0.9] + [1.0]*8 + [0.9],
    },
    15: {
        "freqs": [25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300, 10000, 16000],
        "q":     [0.9] + [2.0]*13 + [0.9],
    },
    31: {
        "freqs": [20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500,
                  630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000,
                  10000, 12500, 16000, 20000],
        "q":     [0.9] + [4.3]*29 + [0.9],
    },
}

def fmt_freq(f):
    if f >= 1000:
        v = f / 1000.0
        return f"{int(v)}k" if v == int(v) else f"{v:g}k"
    return f"{int(f)}" if f == int(f) else f"{f:g}"

def get_band_spec(n):
    spec = BAND_MODES[n]
    freqs, q = spec["freqs"], spec["q"]
    names = [f"eq{i:02d}" for i in range(n)]
    labels = [fmt_freq(f) for f in freqs]
    kinds = ["bq_lowshelf"] + ["bq_peaking"]*(n - 2) + ["bq_highshelf"]
    return names, labels, freqs, q, kinds

def resample_gains(vals, src_freqs, dst_freqs):
    if len(vals) == len(dst_freqs) and src_freqs == dst_freqs:
        return [round(float(v), 1) for v in vals]
    pts = list(zip(src_freqs, vals))
    out = []
    for f in dst_freqs:
        if f <= pts[0][0]:
            v = pts[0][1]
        elif f >= pts[-1][0]:
            v = pts[-1][1]
        else:
            v = 0.0
            for (f1, g1), (f2, g2) in zip(pts, pts[1:]):
                if f1 <= f <= f2:
                    t = (math.log10(f) - math.log10(f1)) / max(math.log10(f2) - math.log10(f1), 1e-9)
                    v = g1 + t * (g2 - g1)
                    break
        out.append(max(-12.0, min(12.0, round(v, 1))))
    return out

CONF_DIR = os.path.expanduser("~/.config/pipewire/pipewire.conf.d")
CONF = os.path.join(CONF_DIR, "sys-eq.conf")
PRESET_DIR = os.path.expanduser("~/.config/pipewire/eq-presets")
STATE_FILE = os.path.expanduser("~/.config/pipewire/eq-state.json")

BUILTIN_PRESETS_10 = {
    "Flat":       [0.0]*10,
    "Bass Boost": [6.0, 5.0, 4.0, 3.0, 2.0, 1.0, 0.0, 0.0, 0.0, 0.0],
    "Vocal":      [-1.0, -1.0, 0.0, 2.0, 3.0, 2.0, 1.0, 2.0, 3.0, 1.0],
    "Bright":     [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
    "V-Shape":    [4.5, 3.5, 1.5, -1.0, -2.0, -1.5, 0.5, 2.5, 4.0, 4.5],
    "Late Night": [-3.0, -1.5, 0.5, 1.5, 2.0, 2.0, 1.5, 0.5, -1.5, -2.5],
}

cache = {"id": None}

def find_node():
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=3).stdout
        objs = json.loads(out)
        for name in ("sys_eq", "sys_eq_input"):
            for o in objs:
                if o.get("info", {}).get("props", {}).get("node.name") == name:
                    return o["id"]
        for o in objs:
            if o.get("info", {}).get("props", {}).get("node.description") == "System EQ":
                return o["id"]
    except Exception:
        pass
    return None

def node_id(force=False):
    if force or cache["id"] is None:
        cache["id"] = find_node()
    return cache["id"]

LIMITER_SO = "/usr/lib/ladspa/fast_lookahead_limiter_1913.so"

def apply_batch(gains, band_names, smart_clean=True, boost_db=0.0, eq_peak_db=0.0):
    hp_freq = 30.0 if smart_clean else 10.0
    lim_in = max(-20.0, min(20.0, round(boost_db - (eq_peak_db if smart_clean else 0.0), 2)))
    lim_ceil = -0.5 if smart_clean else 0.0
    for attempt in range(2):
        n = node_id(force=(attempt == 1))
        if n is None:
            return False
        items = []
        for b, g in zip(band_names, gains):
            gv = float(round(g, 2))
            items.append(f'"{b}_L:Gain" {gv} "{b}_R:Gain" {gv}')
        items.append(f'"hp_L:Freq" {hp_freq} "hp_R:Freq" {hp_freq}')
        if os.path.exists(LIMITER_SO):
            items.append(f'"limiter:Input gain (dB)" {lim_in} "limiter:Limit (dB)" {lim_ceil} "limiter:Release time (s)" 0.18')
        pairs = " ".join(items)
        res = subprocess.run(["pw-cli", "s", str(n), "Props", f"{{ params = [ {pairs} ] }}"], capture_output=True)
        if res.returncode == 0:
            return True
        cache["id"] = None
    return False

def is_routed_to_eq():
    try:
        out = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=2).stdout.strip()
        return "sys_eq" in out
    except Exception:
        return True

def route_audio_to_eq():
    try:
        subprocess.run(["pactl", "set-default-sink", "sys_eq_input"], capture_output=True, timeout=2)
        out = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=2).stdout
        for block in out.split("Sink Input #")[1:]:
            if "sys_eq" in block or "System EQ" in block:
                continue
            sid = block.split("\n", 1)[0].strip()
            if sid.isdigit():
                subprocess.run(["pactl", "move-sink-input", sid, "sys_eq_input"], capture_output=True, timeout=2)
        return is_routed_to_eq()
    except Exception:
        return False

def route_audio_to_sink(target_sink):
    if not target_sink or target_sink == "default" or "sys_eq" in target_sink:
        return False
    try:
        subprocess.run(["pactl", "set-default-sink", target_sink], capture_output=True, timeout=2)
        out = subprocess.run(["pactl", "list", "sink-inputs"], capture_output=True, text=True, timeout=2).stdout
        for block in out.split("Sink Input #")[1:]:
            if "sys_eq" in block or "System EQ" in block:
                continue
            sid = block.split("\n", 1)[0].strip()
            if sid.isdigit():
                subprocess.run(["pactl", "move-sink-input", sid, target_sink], capture_output=True, timeout=2)
        return not is_routed_to_eq()
    except Exception:
        return False

def detect_output_device():
    try:
        out = subprocess.run(["pactl", "list", "sinks", "short"], capture_output=True, text=True, timeout=2).stdout
        sinks = []
        for line in out.strip().splitlines():
            parts = line.split("\t")
            if len(parts) >= 5:
                name, state = parts[1].strip(), parts[4].strip()
                if name in ("sys_eq_input", "auto_null") or "sys_eq" in name:
                    continue
                sinks.append((name, state))
        for name, state in sinks:
            if state == "RUNNING":
                return name
        for name, _ in sinks:
            if "bluez" in name:
                return name
        if sinks:
            return sinks[0][0]
    except Exception:
        pass
    return "default"

def device_label(dev_name):
    low = dev_name.lower()
    if "bluez" in low: return "Bluetooth"
    if "hdmi" in low:  return "HDMI"
    if "usb" in low:   return "USB Audio"
    if "alsa" in low or "pci" in low: return "Speakers"
    return dev_name[:14]

def save_config(g, band_count=None, smart_clean=True, boost_db=0.0, eq_peak_db=0.0):
    n = band_count or len(g)
    names, _, freqs, q, kinds = get_band_spec(n)
    os.makedirs(CONF_DIR, exist_ok=True)
    hp_freq = 30.0 if smart_clean else 10.0
    lim_in = max(-20.0, min(20.0, round(boost_db - (eq_peak_db if smart_clean else 0.0), 2)))
    lim_ceil = -0.5 if smart_clean else 0.0
    has_lim = os.path.exists(LIMITER_SO)

    nodes_list = [
        f'        {{ type = builtin, name = "hp_L", label = bq_highpass, control = {{ "Freq" = {hp_freq}, "Q" = 0.707 }} }}',
        f'        {{ type = builtin, name = "hp_R", label = bq_highpass, control = {{ "Freq" = {hp_freq}, "Q" = 0.707 }} }}',
    ]
    for i in range(n):
        gv = float(round(g[i], 2))
        nodes_list.append(
            f'        {{ type = builtin, name = "{names[i]}_L", label = {kinds[i]}, '
            f'control = {{ "Freq" = {float(freqs[i])}, "Q" = {float(q[i])}, "Gain" = {gv} }} }}'
        )
        nodes_list.append(
            f'        {{ type = builtin, name = "{names[i]}_R", label = {kinds[i]}, '
            f'control = {{ "Freq" = {float(freqs[i])}, "Q" = {float(q[i])}, "Gain" = {gv} }} }}'
        )
    if has_lim:
        nodes_list.append(
            f'        {{ type = ladspa, name = "limiter", plugin = "{LIMITER_SO}", label = fastLookaheadLimiter, '
            f'control = {{ "Input gain (dB)" = {lim_in}, "Limit (dB)" = {lim_ceil}, "Release time (s)" = 0.18 }} }}'
        )

    links_list = [
        f'        {{ output = "hp_L:Out" input = "{names[0]}_L:In" }}',
        f'        {{ output = "hp_R:Out" input = "{names[0]}_R:In" }}',
    ]
    for i in range(n - 1):
        links_list.append(f'        {{ output = "{names[i]}_L:Out" input = "{names[i+1]}_L:In" }}')
        links_list.append(f'        {{ output = "{names[i]}_R:Out" input = "{names[i+1]}_R:In" }}')
    if has_lim:
        links_list.append(f'        {{ output = "{names[-1]}_L:Out" input = "limiter:Input 1" }}')
        links_list.append(f'        {{ output = "{names[-1]}_R:Out" input = "limiter:Input 2" }}')
        outputs_str = '[ "limiter:Output 1" "limiter:Output 2" ]'
    else:
        outputs_str = f'[ "{names[-1]}_L:Out" "{names[-1]}_R:Out" ]'

    with open(CONF, "w") as f:
        f.write(
            'context.modules = [\n'
            '  { name = libpipewire-module-filter-chain\n'
            '    args = {\n'
            '      node.description = "System EQ"\n'
            '      media.name       = "System EQ"\n'
            '      filter.graph = {\n'
            '        nodes = [\n' + "\n".join(nodes_list) + '\n        ]\n'
            '        links = [\n' + "\n".join(links_list) + '\n        ]\n'
            '        inputs  = [ "hp_L:In" "hp_R:In" ]\n'
            f'        outputs = {outputs_str}\n'
            '      }\n'
            '      capture.props = {\n'
            '        node.name      = "sys_eq_input"\n'
            '        media.class    = Audio/Sink\n'
            '        audio.position = [ FL FR ]\n'
            '      }\n'
            '      playback.props = {\n'
            '        node.name      = "sys_eq_output"\n'
            '        node.passive   = true\n'
            '        audio.position = [ FL FR ]\n'
            '      }\n'
            '    }\n'
            '  }\n'
            ']\n'
        )

def export_apo_txt(gains, freqs, q, kinds):
    peak = max(gains)
    preamp = round(-peak, 1) if peak > 0.0 else 0.0
    lines = [f"Preamp: {preamp:+.1f} dB"]
    for i, g in enumerate(gains):
        k = "LSC" if kinds[i] == "bq_lowshelf" else ("HSC" if kinds[i] == "bq_highshelf" else "PK")
        lines.append(f"Filter {i+1}: ON {k} Fc {freqs[i]:g} Hz Gain {g:+.1f} dB Q {q[i]:.2f}")
    return "\n".join(lines) + "\n"

def biquad_coeffs(kind, f0, q, gain_db, fs=48000.0):
    if abs(gain_db) < 1e-4:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * f0 / fs
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2.0 * max(q, 0.05))
    if kind == "bq_peaking":
        b0, b1, b2 = 1.0 + alpha * A, -2.0 * cw, 1.0 - alpha * A
        a0, a1, a2 = 1.0 + alpha / A, -2.0 * cw, 1.0 - alpha / A
    elif kind == "bq_lowshelf":
        beta = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) - (A - 1.0) * cw + beta)
        b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cw)
        b2 = A * ((A + 1.0) - (A - 1.0) * cw - beta)
        a0 = (A + 1.0) + (A - 1.0) * cw + beta
        a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cw)
        a2 = (A + 1.0) + (A - 1.0) * cw - beta
    else:
        beta = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) + (A - 1.0) * cw + beta)
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cw)
        b2 = A * ((A + 1.0) + (A - 1.0) * cw - beta)
        a0 = (A + 1.0) - (A - 1.0) * cw + beta
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cw)
        a2 = (A + 1.0) - (A - 1.0) * cw - beta
    return (b0, b1, b2, a0, a1, a2)

def compute_curve(gains, freqs, q, kinds, freqs_eval, fs=48000.0):
    coeffs = [biquad_coeffs(kinds[i], freqs[i], q[i], gains[i], fs) for i in range(len(gains))]
    out = []
    for f in freqs_eval:
        w = 2.0 * math.pi * f / fs
        z1 = complex(math.cos(-w), math.sin(-w))
        z2 = z1 * z1
        db = 0.0
        for b0, b1, b2, a0, a1, a2 in coeffs:
            h = (b0 + b1 * z1 + b2 * z2) / (a0 + a1 * z1 + a2 * z2)
            db += 20.0 * math.log10(max(abs(h), 1e-12))
        out.append(db)
    return out

def parse_apo_txt(text, target_freqs):
    m = re.search(r'GraphicEQ:\s*(.+)', text, re.IGNORECASE)
    if m:
        pts = []
        for pair in m.group(1).split(";"):
            nums = pair.strip().split()
            if len(nums) == 2:
                try:
                    pts.append((float(nums[0]), float(nums[1])))
                except ValueError:
                    pass
        if pts:
            pts.sort()
            return resample_gains([g for _, g in pts], [f for f, _ in pts], target_freqs)

    preamp = 0.0
    pm = re.search(r'Preamp:\s*(-?[\d.]+)\s*dB', text, re.IGNORECASE)
    if pm:
        preamp = float(pm.group(1))

    filters = []
    pat = re.compile(
        r'Filter\s+\d+:\s+ON\s+(PK|LSC|LS|HSC|HS)\s+Fc\s+([\d.]+)\s*Hz\s+Gain\s+(-?[\d.]+)\s*dB(?:\s+Q\s+([\d.]+))?',
        re.IGNORECASE
    )
    for kind, fc, gain, q in pat.findall(text):
        k = kind.upper()
        bq_type = "bq_peaking" if k == "PK" else ("bq_lowshelf" if k.startswith("L") else "bq_highshelf")
        filters.append(biquad_coeffs(bq_type, float(fc), float(q) if q else 1.0, float(gain)))

    if filters:
        out = []
        for f in target_freqs:
            w = 2.0 * math.pi * f / 48000.0
            z1 = complex(math.cos(-w), math.sin(-w))
            z2 = z1 * z1
            db = preamp
            for b0, b1, b2, a0, a1, a2 in filters:
                h = (b0 + b1 * z1 + b2 * z2) / (a0 + a1 * z1 + a2 * z2)
                db += 20.0 * math.log10(max(abs(h), 1e-12))
            out.append(max(-12.0, min(12.0, round(db, 1))))
        return out
    return None

def load_custom_presets():
    os.makedirs(PRESET_DIR, exist_ok=True)
    custom = {}
    for fn in sorted(os.listdir(PRESET_DIR)):
        if fn.endswith(".json"):
            try:
                data = json.load(open(os.path.join(PRESET_DIR, fn)))
                if isinstance(data, list) and len(data) in BAND_MODES:
                    custom[fn[:-5]] = [float(x) for x in data]
            except Exception:
                pass
    return custom


def _py_fft(x):
    n = len(x)
    if n <= 1:
        return x
    even = _py_fft(x[0::2])
    odd = _py_fft(x[1::2])
    out = [0j] * n
    for k in range(n // 2):
        t = complex(math.cos(-2.0 * math.pi * k / n), math.sin(-2.0 * math.pi * k / n)) * odd[k]
        out[k] = even[k] + t
        out[k + n // 2] = even[k] - t
    return out

class SpectrumAnalyzer:
    def __init__(self, n_bins=72, fs=48000):
        self.n_fft = 4096 if np is not None else 1024
        self.n_bins = n_bins
        self.fs = fs
        self.bins = [0.0] * n_bins
        self.peaks = [0.0] * n_bins
        self.vu = 0.0
        self.vu_peak = 0.0
        self.running = False
        self.active = False
        self.proc = None
        self.win = [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (self.n_fft - 1))) for i in range(self.n_fft)]
        self.win_np = np.array(self.win, dtype=np.float32) if np is not None else None
        log_min, log_max = math.log10(20.0), math.log10(20000.0)
        self.bin_freqs = [10 ** (log_min + (log_max - log_min) * i / (n_bins - 1)) for i in range(n_bins)]
        # Precompute 4.5 dB/oct pink-noise tilt (centered at 1 kHz) & fractional FFT indices
        self.tilts = [4.5 * math.log2(f / 1000.0) for f in self.bin_freqs]
        self.k_pos = [max(1.0, min(self.n_fft / 2.0 - 1.001, f * self.n_fft / fs)) for f in self.bin_freqs]
        edges = [10 ** (log_min + (log_max - log_min) * i / n_bins) for i in range(n_bins + 1)]
        max_k = self.n_fft // 2
        self.ranges = []
        for i in range(n_bins):
            k0 = max(1, int(edges[i] * self.n_fft / fs))
            k1 = max(k0 + 1, min(max_k, int(math.ceil(edges[i + 1] * self.n_fft / fs))))
            self.ranges.append((k0, k1))

    def start(self):
        if self.running: return
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self.running = False
        self.active = False
        if self.proc:
            try: self.proc.terminate()
            except Exception: pass
            self.proc = None
        self.bins = [0.0] * self.n_bins
        self.peaks = [0.0] * self.n_bins
        self.vu = 0.0
        self.vu_peak = 0.0

    def _spawn(self):
        if shutil.which("parec"):
            cmd = ["parec", "-d", "sys_eq_input.monitor", "--format=float32le",
                   f"--rate={self.fs}", "--channels=1", "--latency-msec=25"]
        else:
            cmd = ["pw-cat", "--record", "-P", "stream.capture.sink=true", "--target", "sys_eq_input",
                   "--raw", "--format", "f32", "--rate", str(self.fs), "--channels", "1", "-"]
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _loop(self):
        hop = self.n_fft // 2  # 50% overlap for silky 24-48 Hz frame updates
        hop_bytes = hop * 4
        scale = 2.0 / self.n_fft
        ring = bytearray(self.n_fft * 4)
        while self.running:
            try:
                self.proc = self._spawn()
                buf = bytearray()
                while self.running and self.proc and self.proc.poll() is None:
                    data = self.proc.stdout.read(hop_bytes - len(buf))
                    if not data: break
                    buf.extend(data)
                    if len(buf) < hop_bytes: continue
                    ring = ring[hop_bytes:] + buf[:hop_bytes]
                    del buf[:hop_bytes]
                    raw = bytes(ring)
                    if np is not None:
                        samples = np.frombuffer(raw, dtype=np.float32)
                        pk_s = float(np.max(np.abs(samples)))
                        if pk_s < 1e-5:
                            self._decay(); continue
                        rms_s = float(np.sqrt(np.mean(samples * samples)))
                        mags = np.abs(np.fft.rfft(samples * self.win_np)) * scale
                    else:
                        samples = struct.unpack(f"<{self.n_fft}f", raw)
                        pk_s = max(abs(x) for x in samples)
                        if pk_s < 1e-5:
                            self._decay(); continue
                        rms_s = math.sqrt(sum(x * x for x in samples) / len(samples))
                        spec = _py_fft([complex(s * w, 0.0) for s, w in zip(samples, self.win)])
                        mags = [abs(c) * scale for c in spec[:self.n_fft // 2 + 1]]

                    vu_new = max(0.0, min(1.0, (20.0 * math.log10(rms_s + 1e-9) + 52.0) / 52.0))
                    pk_new = max(0.0, min(1.0, (20.0 * math.log10(pk_s + 1e-9) + 52.0) / 52.0))
                    self.vu = (0.70 * vu_new + 0.30 * self.vu) if vu_new > self.vu else (self.vu * 0.85)
                    self.vu_peak = max(pk_new, self.vu_peak - 0.012)

                    raw_bins = []
                    for i, (k0, k1) in enumerate(self.ranges):
                        if k1 - k0 <= 2:
                            kf = self.k_pos[i]
                            ki = int(kf)
                            frac = kf - ki
                            pk = float(mags[ki]) * (1.0 - frac) + float(mags[ki + 1]) * frac
                        else:
                            pk = float(np.max(mags[k0:k1])) if np is not None else max(mags[k0:k1])
                        db = 20.0 * math.log10(pk + 1e-9) + self.tilts[i]
                        raw_bins.append(max(0.0, min(1.0, (db + 64.0) / 56.0)))

                    # 3-point spatial smoothing so spectrum is organic & liquid-smooth
                    sm = [
                        0.22 * raw_bins[max(0, i - 1)] + 0.56 * raw_bins[i] + 0.22 * raw_bins[min(self.n_bins - 1, i + 1)]
                        for i in range(self.n_bins)
                    ]
                    prev = self.bins
                    self.bins = [
                        (0.65 * nv + 0.35 * ov) if nv > ov else (ov * 0.86)
                        for nv, ov in zip(sm, prev)
                    ]
                    self.peaks = [
                        max(nv, pk - 0.008) for nv, pk in zip(self.bins, self.peaks)
                    ]
                    self.active = True
            except Exception:
                pass
            if self.proc:
                try: self.proc.terminate()
                except Exception: pass
                self.proc = None
            if self.running:
                self._decay(); time.sleep(0.5)

    def _decay(self):
        if any(v > 0.004 for v in self.bins) or any(p > 0.004 for p in self.peaks):
            self.bins = [v * 0.82 if v > 0.004 else 0.0 for v in self.bins]
            self.peaks = [max(0.0, p - 0.014) for p in self.peaks]
            self.vu = self.vu * 0.80 if self.vu > 0.004 else 0.0
            self.vu_peak = max(0.0, self.vu_peak - 0.018)
            self.active = True
        else:
            self.bins = [0.0] * self.n_bins
            self.peaks = [0.0] * self.n_bins
            self.vu = 0.0
            self.vu_peak = 0.0
            self.active = False

class SystemEQ(Gtk.Window):
    def __init__(self):
        super().__init__(title="System EQ")
        self.set_default_size(860, 560)
        self.set_resizable(True)
        self.set_icon_name("multimedia-volume-control")
        self.set_border_width(14)
        self.get_style_context().add_class("eq-window")
        self.connect("destroy", self.on_quit)
        self.connect("key-press-event", self.on_key)

        self.band_count = 10
        self.set_band_spec(10)

        self.byp = False
        self.eq_enabled = True
        self.slot = "A"
        self.slots = {"A": [0.0]*10, "B": [0.0]*10}
        self.scale = 1.0
        self.smart_clean = True
        self.boost_db = 0.0
        self.mini_mode = False
        self.auto_profile = False
        self.device_profiles = {}
        self.current_dev = detect_output_device()

        self.undo_stack = []
        self.redo_stack = []
        self.drag_idx = None
        self.hover_idx = None
        self.node_coords = []
        self.fft_enabled = True
        self.analyzer = SpectrumAnalyzer()
        self.plot_geom = (36, 14, 20, 24, 600, 190)

        self.timer = None
        self.custom_presets = load_custom_presets()
        self.sliders = []
        self.val_labels = []
        self.updating_combo = False
        self.updating_bands = False

        self.apply_css()
        self.build_ui()
        self.load_state()
        self.update_status(self.push_dsp())
        self.show_all()
        self.update_route_btn()
        GLib.timeout_add_seconds(2, self.poll_device)
        GLib.timeout_add(33, self.on_spec_tick)
        if self.fft_enabled:
            self.analyzer.start()

    def set_band_spec(self, n):
        self.band_count = n
        self.band_names, self.band_labels, self.freqs, self.q, self.kinds = get_band_spec(n)

    def apply_css(self):
        css = b"""
        paned > separator { min-height: 6px; background-color: transparent; }
        paned > separator:hover { background-color: rgba(56, 189, 248, 0.25); border-radius: 3px; }
        window.eq-window {
            background-color: #0e1218;
            color: #e2e8f0;
        }
        .eq-card {
            background-color: #151b24;
            border: 1px solid rgba(148, 163, 184, 0.12);
            border-radius: 10px;
            padding: 10px 12px;
        }
        .eq-title {
            font-weight: 800;
            font-size: 15px;
            color: #f8fafc;
            letter-spacing: 0.3px;
        }
        .pill {
            font-size: 11px;
            font-weight: 600;
            padding: 3px 9px;
            border-radius: 999px;
            background-color: #1b2330;
            border: 1px solid rgba(148, 163, 184, 0.14);
        }
        .status-ok {
            color: #4ade80;
            background-color: rgba(34, 197, 94, 0.12);
            border-color: rgba(74, 222, 128, 0.28);
        }
        .status-err {
            color: #f87171;
            background-color: rgba(239, 68, 68, 0.14);
            border-color: rgba(248, 113, 113, 0.30);
        }
        .status-busy {
            color: #fbbf24;
            background-color: rgba(245, 158, 11, 0.14);
            border-color: rgba(251, 191, 36, 0.30);
        }
        .dev-badge {
            color: #94a3b8;
        }
        .peak-ok {
            font-family: monospace;
            color: #94a3b8;
        }
        .peak-warn {
            font-family: monospace;
            color: #fbbf24;
            background-color: rgba(245, 158, 11, 0.14);
            border-color: rgba(251, 191, 36, 0.35);
        }
        button, combobox button {
            background-image: none;
            background-color: #1c2432;
            color: #e2e8f0;
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 7px;
            padding: 5px 11px;
            font-size: 12px;
            font-weight: 600;
            box-shadow: none;
        }
        button:hover, combobox button:hover {
            background-color: #253042;
            border-color: rgba(56, 189, 248, 0.45);
        }
        button:disabled {
            opacity: 0.4;
        }
        button.toggle-clean:checked {
            background-color: rgba(34, 197, 94, 0.20);
            border-color: #22c55e;
            color: #86efac;
        }
        button.toggle-cyan:checked {
            background-color: rgba(56, 189, 248, 0.22);
            border-color: #38bdf8;
            color: #7dd3fc;
        }
        button.toggle-byp:checked {
            background-color: rgba(239, 68, 68, 0.24);
            border-color: #ef4444;
            color: #fca5a5;
        }
        button.route-warn {
            background-color: #d97706;
            border-color: #f59e0b;
            color: #ffffff;
        }
        button.route-warn:hover {
            background-color: #b45309;
        }
        button.btn-icon {
            padding: 4px 10px;
            font-size: 14px;
        }
        /* Studio mixing-console vertical faders */
        scale.eq-fader {
            padding: 2px 0;
        }
        scale.eq-fader trough {
            min-width: 4px;
            background-color: #0b0e14;
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 3px;
        }
        scale.eq-fader highlight {
            background-color: #38bdf8;
            border-radius: 3px;
        }
        scale.eq-fader slider {
            min-width: 14px;
            min-height: 8px;
            margin: 0 -6px;
            border-radius: 3px;
            background-image: linear-gradient(to bottom, #cbd5e1, #94a3b8);
            border: 1px solid #0f172a;
            box-shadow: 0 1px 3px rgba(0, 0, 0, 0.65);
        }
        scale.eq-fader slider:hover {
            background-image: linear-gradient(to bottom, #e0f2fe, #38bdf8);
            border-color: #38bdf8;
        }
        scale.eq-fader-31 slider {
            min-width: 11px;
            min-height: 7px;
            margin: 0 -4px;
        }
        /* Horizontal intensity slider */
        scale.eq-horiz trough {
            min-height: 5px;
            background-color: #0b0e14;
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 3px;
        }
        scale.eq-horiz highlight {
            background-color: #38bdf8;
            border-radius: 3px;
        }
        scale.eq-horiz slider {
            min-width: 13px;
            min-height: 13px;
            margin: -5px 0;
            border-radius: 999px;
            background-image: none;
            background-color: #e2e8f0;
            border: 2px solid #38bdf8;
        }
        .eq-val {
            font-family: monospace;
            font-size: 10px;
            font-weight: 600;
            color: #64748b;
        }
        .eq-val-31 {
            font-family: monospace;
            font-size: 8.5px;
            font-weight: 600;
            color: #64748b;
        }
        .val-pos { color: #38bdf8; }
        .val-neg { color: #fb923c; }
        .eq-freq {
            font-size: 10px;
            font-weight: 600;
            color: #94a3b8;
        }
        .eq-freq-31 {
            font-size: 8.5px;
            font-weight: 600;
            color: #94a3b8;
        }
        """
        prov = Gtk.CssProvider()
        prov.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def build_ui(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(outer)

        # Top header bar
        hdr = Gtk.Box(spacing=7)
        title = Gtk.Label(label="System EQ")
        title.get_style_context().add_class("eq-title")
        hdr.pack_start(title, False, False, 2)

        self.status_lbl = Gtk.Label(label="● PipeWire")
        self.status_lbl.get_style_context().add_class("pill")
        hdr.pack_start(self.status_lbl, False, False, 0)

        self.dev_lbl = Gtk.Label(label=device_label(self.current_dev))
        self.dev_lbl.get_style_context().add_class("pill")
        self.dev_lbl.get_style_context().add_class("dev-badge")
        self.dev_lbl.set_tooltip_text(f"Active sink: {self.current_dev}")
        hdr.pack_start(self.dev_lbl, False, False, 0)

        self.peak_lbl = Gtk.Label(label="Peak +0.0 dB")
        self.peak_lbl.get_style_context().add_class("pill")
        self.peak_lbl.get_style_context().add_class("peak-ok")
        hdr.pack_start(self.peak_lbl, False, False, 0)

        self.route_btn = Gtk.Button(label="Route Audio")
        self.route_btn.get_style_context().add_class("route-warn")
        self.route_btn.set_tooltip_text("Click to route system audio through System EQ")
        self.route_btn.connect("clicked", self.on_route_audio)
        hdr.pack_start(self.route_btn, False, False, 2)

        self.byp_btn = Gtk.ToggleButton(label="Bypass")
        self.byp_btn.get_style_context().add_class("toggle-byp")
        self.byp_btn.set_tooltip_text("Toggle EQ Bypass (B)")
        self.byp_btn.connect("toggled", self.on_bypass)
        hdr.pack_end(self.byp_btn, False, False, 0)

        self.power_btn = Gtk.ToggleButton(label="On")
        self.power_btn.get_style_context().add_class("toggle-clean")
        self.power_btn.set_active(True)
        self.power_btn.set_tooltip_text("Stop/Start System EQ routing (restore direct speaker volume controls)")
        self.power_btn.connect("toggled", self.on_power_toggle)
        hdr.pack_end(self.power_btn, False, False, 0)

        self.ab_btn = Gtk.Button(label="Slot: A")
        self.ab_btn.set_tooltip_text("Left-click: switch A/B (A) | Right-click: clone A → B")
        self.ab_btn.connect("clicked", self.on_ab_toggle)
        self.ab_btn.connect("button-press-event", self.on_ab_right_click)
        hdr.pack_end(self.ab_btn, False, False, 0)

        self.auto_btn = Gtk.ToggleButton(label="Auto-Profile")
        self.auto_btn.get_style_context().add_class("toggle-cyan")
        self.auto_btn.set_tooltip_text("Save & switch EQ automatically per output device")
        self.auto_btn.connect("toggled", self.on_auto_profile)
        hdr.pack_end(self.auto_btn, False, False, 0)

        self.mini_btn = Gtk.ToggleButton(label="Mini")
        self.mini_btn.get_style_context().add_class("toggle-cyan")
        self.mini_btn.set_tooltip_text("Compact curve-only mode (M)")
        self.mini_btn.connect("toggled", self.on_mini_toggle)
        hdr.pack_end(self.mini_btn, False, False, 0)

        self.spec_btn = Gtk.ToggleButton(label="Spectrum")
        self.spec_btn.get_style_context().add_class("toggle-cyan")
        self.spec_btn.set_active(True)
        self.spec_btn.set_tooltip_text("Toggle live FFT spectrum analyzer (S)")
        self.spec_btn.connect("toggled", self.on_spec_toggle)
        hdr.pack_end(self.spec_btn, False, False, 0)

        self.clean_btn = Gtk.ToggleButton(label="Smart Clean")
        self.clean_btn.get_style_context().add_class("toggle-clean")
        self.clean_btn.set_active(True)
        self.clean_btn.set_tooltip_text("Anti-distortion: 30Hz rumble filter + auto-headroom + -0.5dB lookahead limiter (C)")
        self.clean_btn.connect("toggled", self.on_clean_toggle)
        hdr.pack_end(self.clean_btn, False, False, 0)

        self.band_combo = Gtk.ComboBoxText()
        for n in (10, 15, 31):
            self.band_combo.append(str(n), f"{n}-Band")
        self.band_combo.set_active_id("10")
        self.band_combo.set_tooltip_text("Switch between 10, 15, or 31 ISO frequency bands")
        self.band_combo.connect("changed", self.on_band_mode_changed)
        hdr.pack_end(self.band_combo, False, False, 0)

        outer.pack_start(hdr, False, False, 0)

        # Draggable vertical splitter so user can resize graph vs faders freely
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        self.paned.set_wide_handle(True)

        self.canvas = Gtk.DrawingArea()
        self.canvas.set_size_request(320, 120)
        self.canvas.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.canvas.connect("draw", self.on_draw)
        self.canvas.connect("button-press-event", self.on_canvas_press)
        self.canvas.connect("button-release-event", self.on_canvas_release)
        self.canvas.connect("motion-notify-event", self.on_canvas_motion)
        self.canvas.connect("scroll-event", self.on_canvas_scroll)
        self.canvas.connect("leave-notify-event", self.on_canvas_leave)
        self.paned.pack1(self.canvas, True, True)

        # Mixing-console faders card inside auto-scroll so window can shrink smoothly
        self.fader_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.fader_card.get_style_context().add_class("eq-card")

        ruler = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        ruler.set_size_request(26, -1)
        ruler.set_margin_top(16)
        ruler.set_margin_bottom(16)
        for rtxt in ("+12", "0", "-12"):
            rl = Gtk.Label(label=rtxt)
            rl.get_style_context().add_class("eq-val")
            rl.set_xalign(1.0)
            if rtxt == "+12":
                ruler.pack_start(rl, False, False, 0)
            elif rtxt == "0":
                ruler.pack_start(rl, True, True, 0)
            else:
                ruler.pack_end(rl, False, False, 0)
        self.fader_card.pack_start(ruler, False, False, 2)

        self.fader_scroll = Gtk.ScrolledWindow()
        self.fader_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.fader_scroll.set_min_content_height(110)
        self.sliders_row = Gtk.Box(spacing=0, homogeneous=True)
        self.fader_scroll.add(self.sliders_row)
        self.fader_card.pack_start(self.fader_scroll, True, True, 0)
        self.paned.pack2(self.fader_card, True, True)
        self.paned.set_position(210)
        outer.pack_start(self.paned, True, True, 0)
        self.rebuild_sliders()

        # Bottom controls card (Intensity + Presets)
        self.ctrl_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.ctrl_card.get_style_context().add_class("eq-card")

        self.scale_bar = Gtk.Box(spacing=10)
        sc_lbl = Gtk.Label(label="Intensity")
        sc_lbl.get_style_context().add_class("eq-freq")
        self.scale_bar.pack_start(sc_lbl, False, False, 0)

        self.scale_slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 5)
        self.scale_slider.get_style_context().add_class("eq-horiz")
        self.scale_slider.set_value(100)
        self.scale_slider.set_draw_value(False)
        self.scale_slider.connect("value-changed", self.on_scale_change)
        self.scale_slider.connect("button-press-event", self.on_scale_dbl)
        self.scale_bar.pack_start(self.scale_slider, True, True, 0)

        self.scale_val_lbl = Gtk.Label(label="100%")
        self.scale_val_lbl.get_style_context().add_class("pill")
        self.scale_val_lbl.set_width_chars(5)
        self.scale_bar.pack_start(self.scale_val_lbl, False, False, 0)

        bst_lbl = Gtk.Label(label="Clean Boost")
        bst_lbl.get_style_context().add_class("eq-freq")
        self.scale_bar.pack_start(bst_lbl, False, False, 4)

        self.boost_slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 12.0, 0.5)
        self.boost_slider.get_style_context().add_class("eq-horiz")
        self.boost_slider.set_value(0.0)
        self.boost_slider.set_draw_value(False)
        self.boost_slider.set_tooltip_text("Clean loudness boost via stereo lookahead limiter (double-click to reset)")
        self.boost_slider.connect("value-changed", self.on_boost_change)
        self.boost_slider.connect("button-press-event", self.on_boost_dbl)
        self.scale_bar.pack_start(self.boost_slider, True, True, 0)

        self.boost_val_lbl = Gtk.Label(label="+0.0 dB")
        self.boost_val_lbl.get_style_context().add_class("pill")
        self.boost_val_lbl.set_width_chars(7)
        self.scale_bar.pack_start(self.boost_val_lbl, False, False, 0)

        undo_btn = Gtk.Button(label="↶")
        undo_btn.get_style_context().add_class("btn-icon")
        undo_btn.set_tooltip_text("Undo (Ctrl+Z)")
        undo_btn.connect("clicked", lambda _: self.undo())
        self.scale_bar.pack_start(undo_btn, False, False, 0)

        redo_btn = Gtk.Button(label="↷")
        redo_btn.get_style_context().add_class("btn-icon")
        redo_btn.set_tooltip_text("Redo (Ctrl+Y)")
        redo_btn.connect("clicked", lambda _: self.redo())
        self.scale_bar.pack_start(redo_btn, False, False, 0)

        self.ctrl_card.pack_start(self.scale_bar, False, False, 0)

        bar = Gtk.Box(spacing=6)
        self.combo = Gtk.ComboBoxText()
        self.combo.connect("changed", self.on_preset_selected)
        bar.pack_start(self.combo, True, True, 0)

        for lbl, tip, cb in (
            ("Import", "Import Equalizer APO / AutoEQ .txt profile", self.on_import_apo),
            ("Export", "Export current curve as Equalizer APO .txt", self.on_export_apo),
            ("Save",   "Save current curve as custom preset (Ctrl+S)", self.on_save_preset),
        ):
            b = Gtk.Button(label=lbl); b.set_tooltip_text(tip); b.connect("clicked", cb)
            bar.pack_start(b, False, False, 0)

        self.del_btn = Gtk.Button(label="Delete")
        self.del_btn.set_tooltip_text("Delete selected custom preset")
        self.del_btn.connect("clicked", self.on_delete_preset)
        bar.pack_start(self.del_btn, False, False, 0)

        norm_btn = Gtk.Button(label="Normalize")
        norm_btn.set_tooltip_text("Pull bands down so peak boost is 0 dB (prevents clipping)")
        norm_btn.connect("clicked", self.on_normalize)
        bar.pack_start(norm_btn, False, False, 0)

        reset_btn = Gtk.Button(label="Reset")
        reset_btn.set_tooltip_text("Reset all bands to 0 dB (Ctrl+R)")
        reset_btn.connect("clicked", lambda _: self.set_all([0.0]*self.band_count))
        bar.pack_start(reset_btn, False, False, 0)

        self.ctrl_card.pack_start(bar, False, False, 0)
        outer.pack_start(self.ctrl_card, False, False, 0)
        self.refresh_presets()

    def style_val_label(self, lbl, g):
        ctx = lbl.get_style_context()
        ctx.remove_class("val-pos")
        ctx.remove_class("val-neg")
        if self.band_count == 31:
            txt = f"{g:+.0f}" if abs(g - round(g)) < 0.05 else f"{g:+.1f}"
        else:
            txt = f"{g:+.1f}"
        lbl.set_text(txt)
        if g > 0.05:
            ctx.add_class("val-pos")
        elif g < -0.05:
            ctx.add_class("val-neg")

    def rebuild_sliders(self):
        for child in self.sliders_row.get_children():
            self.sliders_row.remove(child)
        self.sliders = []
        self.val_labels = []
        is_31 = (self.band_count == 31)
        self.sliders_row.set_spacing(0 if is_31 else 4)
        for i, f_lbl in enumerate(self.band_labels):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            vl = Gtk.Label(label="+0.0")
            vl.get_style_context().add_class("eq-val-31" if is_31 else "eq-val")

            s = Gtk.Scale.new(Gtk.Orientation.VERTICAL)
            s.get_style_context().add_class("eq-fader")
            if is_31:
                s.get_style_context().add_class("eq-fader-31")
            s.set_range(-12.0, 12.0)
            s.set_inverted(True)
            s.set_draw_value(False)
            s.set_increments(0.5, 1.0)
            s.connect("value-changed", self.on_slider_change, i)
            s.connect("button-press-event", self.on_slider_click, i)

            fl = Gtk.Label(label=f_lbl)
            fl.get_style_context().add_class("eq-freq-31" if is_31 else "eq-freq")

            col.pack_start(vl, False, False, 0)
            col.pack_start(s, True, True, 0)
            col.pack_start(fl, False, False, 0)
            self.val_labels.append(vl)
            self.sliders.append(s)
            self.sliders_row.pack_start(col, True, True, 0)
        self.sliders_row.show_all()

    def target_width(self):
        return 1120 if self.band_count == 31 else (880 if self.band_count == 15 else 820)

    def on_band_mode_changed(self, combo):
        if self.updating_bands:
            return
        new_n = int(combo.get_active_id())
        if new_n == self.band_count:
            return

        old_freqs = list(self.freqs)
        old_a = self.slots["A"] if len(self.slots["A"]) == len(old_freqs) else [0.0]*len(old_freqs)
        old_b = self.slots["B"] if len(self.slots["B"]) == len(old_freqs) else [0.0]*len(old_freqs)
        old_cur = self.current_gains()

        self.set_band_spec(new_n)
        new_cur = resample_gains(old_cur, old_freqs, self.freqs)
        self.slots["A"] = resample_gains(old_a, old_freqs, self.freqs)
        self.slots["B"] = resample_gains(old_b, old_freqs, self.freqs)
        self.slots[self.slot] = new_cur
        self.undo_stack.clear(); self.redo_stack.clear()
        self.hover_idx = None; self.drag_idx = None

        self.rebuild_sliders()
        if not self.mini_mode:
            self.resize(self.target_width(), 560)
        self.set_all(new_cur, persist=False, record_undo=False)
        save_config(self.effective_gains(), new_n, self.smart_clean, self.boost_db, self.curve_peak_db(self.effective_gains()))
        self.save_state()

        ctx = self.status_lbl.get_style_context()
        ctx.remove_class("status-ok"); ctx.remove_class("status-err"); ctx.add_class("status-busy")
        self.status_lbl.set_text(f"● Reloading {new_n}B...")

        eff_snap = self.effective_gains()
        names_snap = list(self.band_names)
        byp_snap = self.byp

        def reload_pw():
            subprocess.run(["systemctl", "--user", "restart", "pipewire", "pipewire-pulse", "wireplumber"], capture_output=True)
            time.sleep(1.8)
            cache["id"] = None
            route_audio_to_eq()
            ok = apply_batch([0.0]*len(names_snap) if byp_snap else eff_snap, names_snap, self.smart_clean, self.boost_db, self.curve_peak_db(eff_snap))
            GLib.idle_add(self.on_pw_reloaded, ok)

        threading.Thread(target=reload_pw, daemon=True).start()

    def on_pw_reloaded(self, ok):
        self.status_lbl.get_style_context().remove_class("status-busy")
        self.update_status(ok)
        self.update_route_btn()
        if self.fft_enabled:
            self.analyzer.stop()
            self.analyzer.start()
        return False

    def on_spec_toggle(self, btn):
        self.fft_enabled = btn.get_active()
        if self.fft_enabled:
            self.analyzer.start()
        else:
            self.analyzer.stop()
        self.canvas.queue_draw()

    def on_spec_tick(self):
        if self.fft_enabled and self.analyzer.active:
            self.canvas.queue_draw()
        return True

    def update_route_btn(self):
        if not self.eq_enabled:
            self.route_btn.set_visible(False)
            return
        self.route_btn.set_visible(not is_routed_to_eq())

    def on_power_toggle(self, btn):
        self.eq_enabled = btn.get_active()
        if self.eq_enabled:
            btn.set_label("On")
            route_audio_to_eq()
            self.update_status(self.push_dsp())
        else:
            btn.set_label("Off")
            dev = detect_output_device()
            route_audio_to_sink(dev)
            ctx = self.status_lbl.get_style_context()
            ctx.remove_class("status-ok"); ctx.remove_class("status-err"); ctx.remove_class("status-busy")
            self.status_lbl.set_text("● Direct audio")
        self.update_route_btn()

    def on_route_audio(self, _):
        if not self.eq_enabled:
            self.power_btn.set_active(True)
            return
        route_audio_to_eq()
        self.update_route_btn()

    def on_mini_toggle(self, btn):
        self.mini_mode = btn.get_active()
        self.fader_card.set_visible(not self.mini_mode)
        self.scale_bar.set_visible(not self.mini_mode)
        if self.mini_mode:
            self.resize(780, 295)
        else:
            self.resize(self.target_width(), 560)

    def current_gains(self):
        return [round(s.get_value(), 1) for s in self.sliders]

    def effective_gains(self):
        return [max(-12.0, min(12.0, round(g * self.scale, 1))) for g in self.current_gains()]

    def curve_peak_db(self, eff):
        eval_f = [10 ** (1.3 + 3.0 * i / 79.0) for i in range(80)]
        resp = compute_curve(eff, self.freqs, self.q, self.kinds, eval_f)
        return max(0.0, max(resp))

    def push_dsp(self, eff=None):
        if self.byp:
            return apply_batch([0.0]*self.band_count, self.band_names, smart_clean=False, boost_db=0.0, eq_peak_db=0.0)
        g = eff if eff is not None else self.effective_gains()
        return apply_batch(g, self.band_names, smart_clean=self.smart_clean, boost_db=self.boost_db, eq_peak_db=self.curve_peak_db(g))

    def on_clean_toggle(self, btn):
        self.smart_clean = btn.get_active()
        eff = self.effective_gains()
        self.update_peak_label(eff)
        self.update_status(self.push_dsp(eff))
        self.save_state()

    def on_boost_change(self, s):
        self.boost_db = round(s.get_value(), 1)
        self.boost_val_lbl.set_text(f"+{self.boost_db:.1f} dB")
        self.update_peak_label(self.effective_gains())
        self.schedule_flush()

    def on_boost_dbl(self, s, ev):
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            s.set_value(0.0); return True
        return False

    def push_undo(self):
        snap = self.current_gains()
        if not self.undo_stack or self.undo_stack[-1] != snap:
            self.undo_stack.append(snap)
            if len(self.undo_stack) > 50: self.undo_stack.pop(0)
            self.redo_stack.clear()

    def undo(self):
        if not self.undo_stack: return
        self.redo_stack.append(self.current_gains())
        self.set_all(self.undo_stack.pop(), record_undo=False)

    def redo(self):
        if not self.redo_stack: return
        self.undo_stack.append(self.current_gains())
        self.set_all(self.redo_stack.pop(), record_undo=False)

    def refresh_presets(self, select_name=None):
        self.updating_combo = True
        self.combo.remove_all()
        self.combo.append_text("Custom (unsaved)")
        all_names = list(BUILTIN_PRESETS_10.keys()) + list(self.custom_presets.keys())
        for name in all_names:
            self.combo.append_text(name)
        if select_name and select_name in all_names:
            self.combo.set_active(all_names.index(select_name) + 1)
        else:
            self.combo.set_active(0)
        self.updating_combo = False
        self.update_delete_btn()

    def preset_for_current_bands(self, name):
        if name in BUILTIN_PRESETS_10:
            return resample_gains(BUILTIN_PRESETS_10[name], BAND_MODES[10]["freqs"], self.freqs)
        if name in self.custom_presets:
            vals = self.custom_presets[name]
            return resample_gains(vals, BAND_MODES[len(vals)]["freqs"], self.freqs)
        return None

    def sync_combo_to_gains(self, gains):
        all_names = list(BUILTIN_PRESETS_10.keys()) + list(self.custom_presets.keys())
        match = None
        for name in all_names:
            vals = self.preset_for_current_bands(name)
            if vals and len(vals) == len(gains) and all(abs(a - b) < 0.05 for a, b in zip(gains, vals)):
                match = name; break
        self.updating_combo = True
        self.combo.set_active(all_names.index(match) + 1 if match else 0)
        self.updating_combo = False
        self.update_delete_btn()

    def update_delete_btn(self):
        self.del_btn.set_sensitive(self.combo.get_active_text() in self.custom_presets)

    def update_status(self, ok):
        ctx = self.status_lbl.get_style_context()
        ctx.remove_class("status-ok"); ctx.remove_class("status-err")
        if ok:
            self.status_lbl.set_text(f"● PipeWire #{cache['id']}")
            ctx.add_class("status-ok")
        else:
            self.status_lbl.set_text("● PipeWire offline")
            ctx.add_class("status-err")

    def update_peak_label(self, eff):
        peak = max(eff)
        ctx = self.peak_lbl.get_style_context()
        ctx.remove_class("peak-ok"); ctx.remove_class("peak-warn"); ctx.remove_class("status-ok")
        if self.smart_clean and not self.byp and os.path.exists(LIMITER_SO):
            self.peak_lbl.set_text(f"Clean Limit · +{self.boost_db:.1f}dB")
            ctx.add_class("status-ok")
        elif peak > 0.1 and not self.byp:
            self.peak_lbl.set_text(f"Peak +{peak:.1f} dB")
            ctx.add_class("peak-warn")
        else:
            self.peak_lbl.set_text(f"Peak {peak:+.1f} dB")
            ctx.add_class("peak-ok")

    def flush(self):
        self.timer = None
        gains = self.current_gains()
        self.slots[self.slot] = gains
        if self.auto_profile:
            self.device_profiles[self.current_dev] = gains
        if not self.byp:
            self.update_status(self.push_dsp())
        self.save_state()
        return False

    def schedule_flush(self):
        if self.timer: GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(35, self.flush)

    def on_slider_change(self, s, i):
        g = round(s.get_value(), 1)
        self.style_val_label(self.val_labels[i], g)
        self.slots[self.slot] = self.current_gains()
        self.update_peak_label(self.effective_gains())
        self.canvas.queue_draw()
        self.schedule_flush()

    def on_slider_click(self, s, ev, i):
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            self.push_undo(); s.set_value(0.0); return True
        if ev.type == Gdk.EventType.BUTTON_PRESS and ev.button == 1:
            self.push_undo()
        return False

    def on_scale_change(self, s):
        val = int(round(s.get_value()))
        self.scale = val / 100.0
        self.scale_val_lbl.set_text(f"{val}%")
        self.update_peak_label(self.effective_gains())
        self.canvas.queue_draw()
        self.schedule_flush()

    def on_scale_dbl(self, s, ev):
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            s.set_value(100); return True
        return False

    def set_all(self, vals, persist=True, record_undo=True):
        if len(vals) != self.band_count and len(vals) in BAND_MODES:
            vals = resample_gains(vals, BAND_MODES[len(vals)]["freqs"], self.freqs)
        if record_undo:
            self.push_undo()
        clamped = [max(-12.0, min(12.0, round(v, 1))) for v in vals]
        for i, s in enumerate(self.sliders):
            s.handler_block_by_func(self.on_slider_change)
            s.set_value(clamped[i])
            s.handler_unblock_by_func(self.on_slider_change)
            self.style_val_label(self.val_labels[i], clamped[i])
        self.slots[self.slot] = clamped
        if self.auto_profile:
            self.device_profiles[self.current_dev] = clamped
        self.sync_combo_to_gains(clamped)
        eff = self.effective_gains()
        self.update_peak_label(eff)
        self.canvas.queue_draw()
        if not self.byp:
            self.update_status(self.push_dsp(eff))
        if persist:
            save_config(eff, self.band_count, self.smart_clean, self.boost_db, self.curve_peak_db(eff))
            self.save_state()

    def on_preset_selected(self, combo):
        if self.updating_combo: return
        name = combo.get_active_text()
        self.update_delete_btn()
        vals = self.preset_for_current_bands(name)
        if vals is not None: self.set_all(vals)

    def on_import_apo(self, _):
        dlg = Gtk.FileChooserDialog(title="Import Equalizer APO / AutoEQ .txt", parent=self, action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        flt = Gtk.FileFilter(); flt.set_name("APO / AutoEQ Text (*.txt)"); flt.add_pattern("*.txt"); dlg.add_filter(flt)
        if dlg.run() == Gtk.ResponseType.OK:
            try:
                gains = parse_apo_txt(open(dlg.get_filename(), "r", errors="ignore").read(), self.freqs)
                if gains: self.set_all(gains)
                else:
                    msg = Gtk.MessageDialog(transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
                        buttons=Gtk.ButtonsType.OK, text="No valid APO/AutoEQ filters found in file.")
                    msg.run(); msg.destroy()
            except Exception as e:
                print("Import error:", e)
        dlg.destroy()

    def on_export_apo(self, _):
        dlg = Gtk.FileChooserDialog(title="Export Equalizer APO .txt", parent=self, action=Gtk.FileChooserAction.SAVE)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        name = self.combo.get_active_text() or f"SystemEQ-{self.band_count}band"
        dlg.set_current_name(f"{name}.txt")
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            if not path.endswith(".txt"): path += ".txt"
            with open(path, "w") as f:
                f.write(export_apo_txt(self.effective_gains(), self.freqs, self.q, self.kinds))
        dlg.destroy()

    def on_save_preset(self, _):
        dlg = Gtk.Dialog(title="Save Custom Preset", transient_for=self, flags=0)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        box = dlg.get_content_area(); box.set_border_width(10); box.set_spacing(6)
        box.add(Gtk.Label(label="Preset name:"))
        entry = Gtk.Entry(); entry.set_activates_default(True)
        dlg.set_default_response(Gtk.ResponseType.OK); box.add(entry); dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            name = re.sub(r'[^\w\s-]', '', entry.get_text()).strip()
            if name and name not in BUILTIN_PRESETS_10:
                os.makedirs(PRESET_DIR, exist_ok=True)
                gains = self.current_gains()
                with open(os.path.join(PRESET_DIR, f"{name}.json"), "w") as f: json.dump(gains, f)
                self.custom_presets[name] = gains
                self.refresh_presets(select_name=name)
        dlg.destroy()

    def on_delete_preset(self, _):
        name = self.combo.get_active_text()
        if name in self.custom_presets:
            try: os.remove(os.path.join(PRESET_DIR, f"{name}.json"))
            except OSError: pass
            del self.custom_presets[name]
            self.refresh_presets()

    def on_normalize(self, _):
        gains = self.current_gains()
        peak = max(gains)
        if peak > 0.0: self.set_all([max(-12.0, round(g - peak, 1)) for g in gains])

    def on_bypass(self, btn):
        self.byp = btn.get_active()
        btn.set_label("Bypass ON" if self.byp else "Bypass")
        self.update_peak_label(self.effective_gains())
        self.canvas.queue_draw()
        self.update_status(self.push_dsp())
        self.save_state()

    def on_ab_toggle(self, _):
        self.slots[self.slot] = self.current_gains()
        self.slot = "B" if self.slot == "A" else "A"
        self.ab_btn.set_label(f"Slot: {self.slot}")
        self.set_all(self.slots[self.slot], record_undo=False)

    def on_ab_right_click(self, btn, ev):
        if ev.type == Gdk.EventType.BUTTON_PRESS and ev.button == 3:
            other = "B" if self.slot == "A" else "A"
            self.slots[other] = list(self.current_gains())
            self.save_state()
            btn.set_label(f"Cloned {self.slot}→{other}")
            GLib.timeout_add(1100, lambda: (btn.set_label(f"Slot: {self.slot}"), False)[1])
            return True
        return False

    def on_auto_profile(self, btn):
        self.auto_profile = btn.get_active()
        if self.auto_profile: self.device_profiles[self.current_dev] = self.current_gains()
        self.save_state()

    def poll_device(self):
        self.update_route_btn()
        new_dev = detect_output_device()
        if new_dev != self.current_dev:
            if self.auto_profile: self.device_profiles[self.current_dev] = self.current_gains()
            self.current_dev = new_dev
            self.dev_lbl.set_text(device_label(new_dev))
            self.dev_lbl.set_tooltip_text(f"Active sink: {new_dev}")
            if self.auto_profile and new_dev in self.device_profiles:
                self.set_all(self.device_profiles[new_dev], record_undo=False)
        return True

    def on_key(self, _, ev):
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(ev.state & Gdk.ModifierType.SHIFT_MASK)
        key = Gdk.keyval_name(ev.keyval)
        if ctrl and key in ("q", "Q"): self.destroy(); return True
        if ctrl and key in ("r", "R"): self.set_all([0.0]*self.band_count); return True
        if ctrl and key in ("s", "S"): self.on_save_preset(None); return True
        if ctrl and key in ("z", "Z"): (self.redo() if shift else self.undo()); return True
        if ctrl and key in ("y", "Y"): self.redo(); return True
        if not ctrl and key in ("b", "B"): self.byp_btn.set_active(not self.byp); return True
        if not ctrl and key in ("a", "A"): self.on_ab_toggle(None); return True
        if not ctrl and key in ("m", "M"): self.mini_btn.set_active(not self.mini_mode); return True
        if not ctrl and key in ("s", "S"): self.spec_btn.set_active(not self.fft_enabled); return True
        if not ctrl and key in ("c", "C"): self.clean_btn.set_active(not self.smart_clean); return True
        return False

    def nearest_node(self, x, y):
        radius = 12.0 if self.band_count == 31 else 18.0
        best_i, best_d = None, radius
        for i, (nx, ny) in enumerate(self.node_coords):
            d = math.hypot(x - nx, y - ny)
            if d < best_d: best_d, best_i = d, i
        return best_i

    def y_to_db(self, y):
        _, _, pad_t, pad_b, _, h = self.plot_geom
        ph = max(1, h - pad_t - pad_b)
        return max(-12.0, min(12.0, 18.0 - (y - pad_t) / ph * 36.0))

    def on_canvas_press(self, _, ev):
        idx = self.nearest_node(ev.x, ev.y)
        if idx is None: return False
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            self.push_undo(); self.sliders[idx].set_value(0.0); return True
        if ev.type == Gdk.EventType.BUTTON_PRESS and ev.button == 1:
            self.push_undo(); self.drag_idx = idx; return True
        return False

    def on_canvas_release(self, _, ev):
        if self.drag_idx is not None:
            self.drag_idx = None; self.canvas.queue_draw(); return True
        return False

    def on_canvas_motion(self, _, ev):
        if self.drag_idx is not None:
            target_db = self.y_to_db(ev.y)
            base_db = max(-12.0, min(12.0, target_db / self.scale)) if self.scale > 0.05 else target_db
            step = 0.1 if (ev.state & Gdk.ModifierType.SHIFT_MASK) else 0.5
            self.sliders[self.drag_idx].set_value(round(base_db / step) * step)
            return True
        idx = self.nearest_node(ev.x, ev.y)
        if idx != self.hover_idx:
            self.hover_idx = idx
            win = self.canvas.get_window()
            if win:
                win.set_cursor(Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "grab" if idx is not None else "default"))
            self.canvas.queue_draw()
        return False

    def on_canvas_scroll(self, _, ev):
        idx = self.nearest_node(ev.x, ev.y)
        if idx is None: return False
        step = 0.1 if (ev.state & Gdk.ModifierType.SHIFT_MASK) else 0.5
        delta = step if ev.direction == Gdk.ScrollDirection.UP else (-step if ev.direction == Gdk.ScrollDirection.DOWN else 0.0)
        if delta != 0.0:
            self.push_undo()
            self.sliders[idx].set_value(max(-12.0, min(12.0, self.sliders[idx].get_value() + delta)))
            return True
        return False

    def on_canvas_leave(self, _, __):
        if self.hover_idx is not None:
            self.hover_idx = None; self.canvas.queue_draw()
        return False

    def on_draw(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        pad_l, pad_r, pad_t, pad_b = 36, 26, 22, 24
        pw, ph = max(1, w - pad_l - pad_r), max(1, h - pad_t - pad_b)
        self.plot_geom = (pad_l, pad_r, pad_t, pad_b, w, h)

        # Rounded obsidian panel + subtle border
        r = 10
        cr.new_sub_path()
        cr.arc(w - r - 0.5, r + 0.5, r, -math.pi/2, 0)
        cr.arc(w - r - 0.5, h - r - 0.5, r, 0, math.pi/2)
        cr.arc(r + 0.5, h - r - 0.5, r, math.pi/2, math.pi)
        cr.arc(r + 0.5, r + 0.5, r, math.pi, 3*math.pi/2)
        cr.close_path()
        cr.set_source_rgb(0.082, 0.106, 0.141)
        cr.fill_preserve()
        cr.set_source_rgba(0.58, 0.64, 0.72, 0.14)
        cr.set_line_width(1.0)
        cr.stroke()

        f_min, f_max = 18.0, 22000.0
        log_min, log_max = math.log10(f_min), math.log10(f_max)
        def fx(f): return pad_l + (math.log10(f) - log_min) / (log_max - log_min) * pw
        def gy(db): return pad_t + (18.0 - max(-18.0, min(18.0, db))) / 36.0 * ph

        # Subtle frequency zone headers along top
        cr.select_font_face("sans-serif", 0, 1)
        cr.set_font_size(8.5)
        zones = [(35, "SUB"), (120, "BASS"), (350, "LOW MID"), (1100, "MID"), (3600, "PRESENCE"), (12000, "AIR")]
        cr.set_source_rgba(0.58, 0.64, 0.72, 0.42)
        for zf, ztxt in zones:
            zx = fx(zf)
            ext = cr.text_extents(ztxt)
            cr.move_to(zx - ext.width / 2, 13)
            cr.show_text(ztxt)

        # Horizontal dB grid
        cr.select_font_face("monospace", 0, 0)
        cr.set_font_size(9.5)
        for db in (12, 6, 0, -6, -12):
            y = gy(db)
            cr.set_source_rgba(0.58, 0.64, 0.72, 0.30 if db == 0 else 0.08)
            cr.set_line_width(1.2 if db == 0 else 0.7)
            cr.move_to(pad_l, y); cr.line_to(w - pad_r, y); cr.stroke()
            cr.set_source_rgba(0.58, 0.64, 0.72, 0.75)
            cr.move_to(6, y + 3)
            cr.show_text(f"{db:+d}" if db != 0 else " 0")

        # Vertical frequency grid
        label_step = 2 if self.band_count == 31 else 1
        for i, (f, lbl) in enumerate(zip(self.freqs, self.band_labels)):
            x = fx(f)
            cr.set_source_rgba(0.58, 0.64, 0.72, 0.05 if self.band_count == 31 else 0.08)
            cr.set_line_width(0.7)
            cr.move_to(x, pad_t); cr.line_to(x, h - pad_b); cr.stroke()
            if i % label_step == 0:
                cr.set_source_rgba(0.58, 0.64, 0.72, 0.72)
                ext = cr.text_extents(lbl)
                cr.move_to(x - ext.width / 2, h - 7)
                cr.show_text(lbl)

        # Smooth Cubic-Bezier FFT Spectrum Analyzer + Peak-Hold behind the EQ curve
        if self.fft_enabled and (any(v > 0.004 for v in self.analyzer.bins) or any(p > 0.004 for p in self.analyzer.peaks)):
            bot_y = h - pad_b
            def trace_smooth(points):
                cr.move_to(*points[0])
                for i in range(len(points) - 1):
                    p0 = points[max(0, i - 1)]
                    p1 = points[i]
                    p2 = points[i + 1]
                    p3 = points[min(len(points) - 1, i + 2)]
                    c1x = p1[0] + (p2[0] - p0[0]) / 6.0
                    c1y = min(bot_y, max(pad_t, p1[1] + (p2[1] - p0[1]) / 6.0))
                    c2x = p2[0] - (p3[0] - p1[0]) / 6.0
                    c2y = min(bot_y, max(pad_t, p2[1] - (p3[1] - p1[1]) / 6.0))
                    cr.curve_to(c1x, c1y, c2x, c2y, p2[0], p2[1])

            s_pts = [(fx(f), bot_y - v * ph * 0.94) for f, v in zip(self.analyzer.bin_freqs, self.analyzer.bins)]
            trace_smooth(s_pts)
            cr.line_to(s_pts[-1][0], bot_y)
            cr.line_to(s_pts[0][0], bot_y)
            cr.close_path()
            if cairo is not None:
                sgrad = cairo.LinearGradient(0, pad_t, 0, bot_y)
                sgrad.add_color_stop_rgba(0.0, 0.85, 0.35, 0.98, 0.42)
                sgrad.add_color_stop_rgba(0.45, 0.50, 0.36, 0.96, 0.24)
                sgrad.add_color_stop_rgba(1.0, 0.22, 0.74, 0.97, 0.02)
                cr.set_source(sgrad)
            else:
                cr.set_source_rgba(0.55, 0.36, 0.96, 0.22)
            cr.fill()

            # Glowing spectrum crest line
            trace_smooth(s_pts)
            cr.set_source_rgba(0.76, 0.48, 1.0, 0.65)
            cr.set_line_width(1.4)
            cr.stroke()

            # Floating peak-hold ghost line
            pk_pts = [(fx(f), bot_y - p * ph * 0.94) for f, p in zip(self.analyzer.bin_freqs, self.analyzer.peaks)]
            trace_smooth(pk_pts)
            cr.set_source_rgba(0.92, 0.72, 1.0, 0.28)
            cr.set_line_width(1.0)
            cr.stroke()

        # Curve calculation (220 pts for silky smooth curve)
        eff = self.effective_gains()
        steps = 220
        eval_freqs = [10 ** (log_min + (log_max - log_min) * i / (steps - 1)) for i in range(steps)]
        resp = compute_curve(eff, self.freqs, self.q, self.kinds, eval_freqs)
        zero_y = gy(0)
        pts = [(fx(f), gy(db)) for f, db in zip(eval_freqs, resp)]

        # Vertical gradient fill under curve
        cr.move_to(pts[0][0], zero_y)
        for x, y in pts: cr.line_to(x, y)
        cr.line_to(pts[-1][0], zero_y); cr.close_path()
        if self.byp:
            cr.set_source_rgba(0.58, 0.64, 0.72, 0.09)
        elif cairo is not None:
            grad = cairo.LinearGradient(0, pad_t, 0, h - pad_b)
            grad.add_color_stop_rgba(0.0, 0.22, 0.74, 0.97, 0.34)
            grad.add_color_stop_rgba(0.5, 0.22, 0.74, 0.97, 0.04)
            grad.add_color_stop_rgba(1.0, 0.98, 0.57, 0.24, 0.28)
            cr.set_source(grad)
        else:
            cr.set_source_rgba(0.22, 0.74, 0.97, 0.18)
        cr.fill()

        # Soft outer glow pass + crisp inner curve stroke
        if not self.byp:
            cr.move_to(*pts[0])
            for x, y in pts[1:]: cr.line_to(x, y)
            cr.set_source_rgba(0.22, 0.74, 0.97, 0.22)
            cr.set_line_width(6.0); cr.stroke()

        cr.move_to(*pts[0])
        for x, y in pts[1:]: cr.line_to(x, y)
        if self.byp:
            cr.set_dash([5, 4]); cr.set_source_rgba(0.58, 0.64, 0.72, 0.6)
        else:
            cr.set_dash([]); cr.set_source_rgb(0.22, 0.74, 0.97)
        cr.set_line_width(2.2); cr.stroke(); cr.set_dash([])

        # Control nodes
        self.node_coords = []
        active_i = self.drag_idx if self.drag_idx is not None else self.hover_idx
        dot_r = 2.6 if self.band_count == 31 else 3.8
        for i, (f, g) in enumerate(zip(self.freqs, eff)):
            x, y = fx(f), gy(g)
            self.node_coords.append((x, y))
            if i == active_i:
                cr.arc(x, y, 8.5, 0, 2 * math.pi)
                cr.set_source_rgba(0.22, 0.74, 0.97, 0.28); cr.fill()
            cr.arc(x, y, dot_r + 1.3 if i == active_i else dot_r, 0, 2 * math.pi)
            if self.byp: cr.set_source_rgba(0.58, 0.64, 0.72, 0.6)
            elif i == active_i: cr.set_source_rgb(0.90, 0.98, 1.0)
            elif g < -0.1: cr.set_source_rgb(0.98, 0.57, 0.24)
            else: cr.set_source_rgb(0.22, 0.74, 0.97)
            cr.fill()

        # Live Output VU Meter on right edge of graph
        vx, vw = w - 16, 6
        cr.set_source_rgba(0.04, 0.06, 0.09, 0.9)
        cr.rectangle(vx, pad_t, vw, ph)
        cr.fill()
        if self.fft_enabled and (self.analyzer.vu > 0.004 or self.analyzer.vu_peak > 0.004):
            vh = self.analyzer.vu * ph
            if cairo is not None:
                vgrad = cairo.LinearGradient(0, pad_t, 0, pad_t + ph)
                vgrad.add_color_stop_rgb(0.0, 0.94, 0.27, 0.27)
                vgrad.add_color_stop_rgb(0.25, 0.96, 0.62, 0.04)
                vgrad.add_color_stop_rgb(0.65, 0.13, 0.77, 0.37)
                vgrad.add_color_stop_rgb(1.0, 0.09, 0.50, 0.28)
                cr.set_source(vgrad)
            else:
                cr.set_source_rgb(0.13, 0.77, 0.37)
            cr.rectangle(vx, pad_t + ph - vh, vw, vh)
            cr.fill()
            py = pad_t + ph - self.analyzer.vu_peak * ph
            cr.set_source_rgba(0.95, 0.98, 1.0, 0.85)
            cr.rectangle(vx, max(pad_t, py - 1.5), vw, 2.0)
            cr.fill()

        # Floating hover/drag readout pill
        if active_i is not None:
            nx, ny = self.node_coords[active_i]
            txt = f"{self.band_labels[active_i]}Hz  {eff[active_i]:+.1f} dB"
            ext = cr.text_extents(txt)
            bx = max(pad_l + 4, min(w - pad_r - ext.width - 12, nx - ext.width / 2 - 5))
            by = ny - 26 if ny > pad_t + 28 else ny + 12
            cr.set_source_rgba(0.11, 0.15, 0.21, 0.95)
            cr.rectangle(bx, by, ext.width + 10, 18); cr.fill()
            cr.set_source_rgba(0.22, 0.74, 0.97, 0.6)
            cr.set_line_width(1.0)
            cr.rectangle(bx + 0.5, by + 0.5, ext.width + 9, 17); cr.stroke()
            cr.set_source_rgb(0.95, 0.98, 1.0)
            cr.move_to(bx + 5, by + 13); cr.show_text(txt)

    def save_state(self):
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w") as f:
            json.dump({
                "band_count": self.band_count, "slot": self.slot, "slots": self.slots,
                "byp": self.byp, "scale": self.scale, "smart_clean": self.smart_clean, "boost_db": self.boost_db, "auto_profile": self.auto_profile,
                "device_profiles": self.device_profiles,
            }, f)

    def load_state(self):
        conf_n = 10
        if os.path.exists(CONF):
            try:
                txt = open(CONF).read()
                v = re.findall(r'name = "eq\d+_L"', txt) or re.findall(r'"Gain" = (-?[\d.]+)', txt)
                if len(v) in BAND_MODES: conf_n = len(v)
            except Exception: pass

        if os.path.exists(STATE_FILE):
            try:
                data = json.load(open(STATE_FILE))
                n = data.get("band_count", conf_n)
                if n not in BAND_MODES: n = conf_n
                if n != self.band_count:
                    self.set_band_spec(n)
                    self.rebuild_sliders()
                    self.resize(self.target_width(), 560)
                    self.updating_bands = True
                    self.band_combo.set_active_id(str(n))
                    self.updating_bands = False

                self.slot = data.get("slot", "A")
                self.slots = data.get("slots", {"A": [0.0]*n, "B": [0.0]*n})
                self.byp = bool(data.get("byp", False))
                self.scale = float(data.get("scale", 1.0))
                self.smart_clean = bool(data.get("smart_clean", True))
                self.boost_db = float(data.get("boost_db", 0.0))
                self.clean_btn.handler_block_by_func(self.on_clean_toggle)
                self.clean_btn.set_active(self.smart_clean)
                self.clean_btn.handler_unblock_by_func(self.on_clean_toggle)
                self.boost_slider.handler_block_by_func(self.on_boost_change)
                self.boost_slider.set_value(self.boost_db)
                self.boost_val_lbl.set_text(f"+{self.boost_db:.1f} dB")
                self.boost_slider.handler_unblock_by_func(self.on_boost_change)
                self.auto_profile = bool(data.get("auto_profile", False))
                self.device_profiles = data.get("device_profiles", {})

                self.ab_btn.set_label(f"Slot: {self.slot}")
                self.byp_btn.handler_block_by_func(self.on_bypass)
                self.byp_btn.set_active(self.byp)
                self.byp_btn.set_label("Bypass ON" if self.byp else "Bypass")
                self.byp_btn.handler_unblock_by_func(self.on_bypass)

                self.auto_btn.handler_block_by_func(self.on_auto_profile)
                self.auto_btn.set_active(self.auto_profile)
                self.auto_btn.handler_unblock_by_func(self.on_auto_profile)

                self.scale_slider.handler_block_by_func(self.on_scale_change)
                self.scale_slider.set_value(int(round(self.scale * 100)))
                self.scale_val_lbl.set_text(f"{int(round(self.scale * 100))}%")
                self.scale_slider.handler_unblock_by_func(self.on_scale_change)

                initial = self.device_profiles.get(self.current_dev, self.slots[self.slot]) if self.auto_profile else self.slots[self.slot]
                self.set_all(initial, persist=False, record_undo=False)
                return
            except Exception: pass
        self.slots["A"] = [0.0]*self.band_count
        self.set_all(self.slots["A"], persist=False, record_undo=False)

    def on_quit(self, _):
        self.analyzer.stop()
        gains = self.current_gains()
        self.slots[self.slot] = gains
        if self.auto_profile: self.device_profiles[self.current_dev] = gains
        save_config(self.effective_gains(), self.band_count, self.smart_clean, self.boost_db, self.curve_peak_db(self.effective_gains()))
        self.save_state()
        Gtk.main_quit()

if __name__ == "__main__":
    SystemEQ()
    Gtk.main()
