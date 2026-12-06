#!/usr/bin/env python3
import gi, subprocess, json, os, re, math
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib

BANDS = [("eq00","31"),("eq01","62"),("eq02","125"),("eq03","250"),
         ("eq04","500"),("eq05","1k"),("eq06","2k"),("eq07","4k"),
         ("eq08","8k"),("eq09","16k")]
FREQS = [31,62,125,250,500,1000,2000,4000,8000,16000]
Q = [0.9,1.0,1.0,1.0,1.0,1.0,1.0,1.0,1.0,0.9]
LBL = ["bq_lowshelf","bq_peaking","bq_peaking","bq_peaking",
       "bq_peaking","bq_peaking","bq_peaking","bq_peaking",
       "bq_peaking","bq_highshelf"]

CONF_DIR = os.path.expanduser("~/.config/pipewire/pipewire.conf.d")
CONF = os.path.join(CONF_DIR, "sys-eq.conf")
PRESET_DIR = os.path.expanduser("~/.config/pipewire/eq-presets")
STATE_FILE = os.path.expanduser("~/.config/pipewire/eq-state.json")

BUILTIN_PRESETS = {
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

def apply_batch(gains):
    """One pw-cli call for all 10 bands using PipeWire filter-chain params syntax."""
    for attempt in range(2):
        n = node_id(force=(attempt == 1))
        if n is None:
            return False
        pairs = " ".join(f'"{b}:Gain" {float(round(g, 2))}' for (b, _), g in zip(BANDS, gains))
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
    """Set sys_eq_input as default sink and move active non-EQ streams onto it."""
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

def detect_output_device():
    """Detect active physical PipeWire sink (ignoring sys_eq_input & auto_null)."""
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
    if "bluez" in low:
        return "Bluetooth"
    if "hdmi" in low:
        return "HDMI"
    if "usb" in low:
        return "USB Audio"
    if "alsa" in low or "pci" in low:
        return "Speakers"
    return dev_name[:14]

def save_config(g):
    os.makedirs(CONF_DIR, exist_ok=True)
    nodes = "".join(
        f'{{ type = builtin, name = "{b}", label = {LBL[i]}, '
        f'control = {{ "Freq" = {FREQS[i]}, "Q" = {Q[i]}, "Gain" = {round(g[i], 2)} }} }},\n'
        for i, (b, _) in enumerate(BANDS)
    )
    with open(CONF, "w") as f:
        f.write(
            'context.modules = [\n  { name = libpipewire-module-filter-chain\n'
            '    args = { node.description = "System EQ"\n      filter.graph = { nodes = [\n'
            + nodes +
            '      ] }\n      capture.props = { media.class = Audio/Sink, '
            'node.name = "sys_eq_input", audio.position = [ FL FR ] }\n    }\n  }\n]\n'
        )

def export_apo_txt(gains):
    peak = max(gains)
    preamp = round(-peak, 1) if peak > 0.0 else 0.0
    lines = [f"Preamp: {preamp:+.1f} dB"]
    for i, g in enumerate(gains):
        kind = "LSC" if LBL[i] == "bq_lowshelf" else ("HSC" if LBL[i] == "bq_highshelf" else "PK")
        lines.append(f"Filter {i+1}: ON {kind} Fc {FREQS[i]} Hz Gain {g:+.1f} dB Q {Q[i]:.2f}")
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
    else:  # bq_highshelf
        beta = 2.0 * math.sqrt(A) * alpha
        b0 = A * ((A + 1.0) + (A - 1.0) * cw + beta)
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cw)
        b2 = A * ((A + 1.0) + (A - 1.0) * cw - beta)
        a0 = (A + 1.0) - (A - 1.0) * cw + beta
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cw)
        a2 = (A + 1.0) - (A - 1.0) * cw - beta
    return (b0, b1, b2, a0, a1, a2)

def compute_curve(gains, freqs_eval, fs=48000.0):
    coeffs = [biquad_coeffs(LBL[i], FREQS[i], Q[i], gains[i], fs) for i in range(10)]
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

def parse_apo_txt(text):
    """Parse Equalizer APO / AutoEQ .txt (Parametric Filter or GraphicEQ) into 10-band gains."""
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
            out = []
            for f in FREQS:
                if f <= pts[0][0]:
                    val = pts[0][1]
                elif f >= pts[-1][0]:
                    val = pts[-1][1]
                else:
                    val = 0.0
                    for (f1, g1), (f2, g2) in zip(pts, pts[1:]):
                        if f1 <= f <= f2:
                            t = (math.log10(f) - math.log10(f1)) / max(math.log10(f2) - math.log10(f1), 1e-9)
                            val = g1 + t * (g2 - g1)
                            break
                out.append(max(-12.0, min(12.0, round(val, 1))))
            return out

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
        for f in FREQS:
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
                if isinstance(data, list) and len(data) == 10:
                    custom[fn[:-5]] = [float(x) for x in data]
            except Exception:
                pass
    return custom

class SystemEQ(Gtk.Window):
    def __init__(self):
        super().__init__(title="System EQ")
        self.set_default_size(740, 540)
        self.set_border_width(12)
        self.connect("destroy", self.on_quit)
        self.connect("key-press-event", self.on_key)

        self.byp = False
        self.slot = "A"
        self.slots = {"A": [0.0]*10, "B": [0.0]*10}
        self.scale = 1.0
        self.mini_mode = False
        self.auto_profile = False
        self.device_profiles = {}
        self.current_dev = detect_output_device()

        self.undo_stack = []
        self.redo_stack = []
        self.drag_idx = None
        self.hover_idx = None
        self.node_coords = []
        self.plot_geom = (34, 14, 12, 22, 600, 175)

        self.timer = None
        self.custom_presets = load_custom_presets()
        self.sliders = []
        self.val_labels = []
        self.updating_combo = False

        self.apply_css()
        self.build_ui()
        self.load_state()
        self.update_status(apply_batch([0.0]*10 if self.byp else self.effective_gains()))
        self.show_all()
        self.update_route_btn()
        GLib.timeout_add_seconds(2, self.poll_device)

    def apply_css(self):
        css = b"""
        .eq-title { font-weight: 700; font-size: 14px; }
        .eq-val { font-family: monospace; font-size: 11px; }
        .eq-freq { font-size: 11px; opacity: 0.8; }
        .status-ok { color: #2ecc71; font-size: 12px; }
        .status-err { color: #e74c3c; font-size: 12px; }
        .dev-badge { font-size: 12px; opacity: 0.85; padding: 2px 6px; border-radius: 4px; }
        .peak-warn { color: #f39c12; font-weight: 700; font-family: monospace; font-size: 12px; }
        .peak-ok { opacity: 0.75; font-family: monospace; font-size: 12px; }
        .route-warn { background: #b9770e; color: #ffffff; font-weight: 700; }
        """
        prov = Gtk.CssProvider()
        prov.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def build_ui(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        self.add(outer)

        # Top header bar
        hdr = Gtk.Box(spacing=6)
        title = Gtk.Label(label="System EQ")
        title.get_style_context().add_class("eq-title")
        hdr.pack_start(title, False, False, 0)

        self.status_lbl = Gtk.Label(label="● PipeWire")
        hdr.pack_start(self.status_lbl, False, False, 4)

        self.dev_lbl = Gtk.Label(label=f"[{device_label(self.current_dev)}]")
        self.dev_lbl.get_style_context().add_class("dev-badge")
        self.dev_lbl.set_tooltip_text(f"Active sink: {self.current_dev}")
        hdr.pack_start(self.dev_lbl, False, False, 2)

        self.peak_lbl = Gtk.Label(label="Peak: +0.0 dB")
        self.peak_lbl.get_style_context().add_class("peak-ok")
        hdr.pack_start(self.peak_lbl, False, False, 4)

        self.route_btn = Gtk.Button(label="Route Audio")
        self.route_btn.get_style_context().add_class("route-warn")
        self.route_btn.set_tooltip_text("Default sink is not System EQ — click to route audio through EQ")
        self.route_btn.connect("clicked", self.on_route_audio)
        hdr.pack_start(self.route_btn, False, False, 4)

        self.byp_btn = Gtk.ToggleButton(label="Bypass")
        self.byp_btn.set_tooltip_text("Toggle EQ Bypass (Shortcut: B)")
        self.byp_btn.connect("toggled", self.on_bypass)
        hdr.pack_end(self.byp_btn, False, False, 0)

        self.ab_btn = Gtk.Button(label="Slot: A")
        self.ab_btn.set_tooltip_text("Left-click: switch A/B (Shortcut: A) | Right-click: clone A → B")
        self.ab_btn.connect("clicked", self.on_ab_toggle)
        self.ab_btn.connect("button-press-event", self.on_ab_right_click)
        hdr.pack_end(self.ab_btn, False, False, 0)

        self.auto_btn = Gtk.ToggleButton(label="Auto-Profile")
        self.auto_btn.set_tooltip_text("Automatically save & switch EQ per output device (Speakers vs Bluetooth)")
        self.auto_btn.connect("toggled", self.on_auto_profile)
        hdr.pack_end(self.auto_btn, False, False, 0)

        self.mini_btn = Gtk.ToggleButton(label="Mini")
        self.mini_btn.set_tooltip_text("Toggle compact curve-only mini-mode (Shortcut: M)")
        self.mini_btn.connect("toggled", self.on_mini_toggle)
        hdr.pack_end(self.mini_btn, False, False, 0)

        outer.pack_start(hdr, False, False, 0)

        # Interactive Cairo EQ Curve
        self.canvas = Gtk.DrawingArea()
        self.canvas.set_size_request(-1, 175)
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
        outer.pack_start(self.canvas, True, True, 0)

        # 10-band sliders
        self.sliders_row = Gtk.Box(spacing=4, homogeneous=True)
        for i, (_, f_lbl) in enumerate(BANDS):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            vl = Gtk.Label(label="+0.0")
            vl.get_style_context().add_class("eq-val")

            s = Gtk.Scale.new(Gtk.Orientation.VERTICAL)
            s.set_range(-12.0, 12.0)
            s.set_inverted(True)
            s.set_draw_value(False)
            s.set_increments(0.5, 1.0)
            s.add_mark(0.0, Gtk.PositionType.RIGHT, None)
            s.connect("value-changed", self.on_slider_change, i)
            s.connect("button-press-event", self.on_slider_click, i)

            fl = Gtk.Label(label=f_lbl)
            fl.get_style_context().add_class("eq-freq")

            col.pack_start(vl, False, False, 0)
            col.pack_start(s, True, True, 0)
            col.pack_start(fl, False, False, 0)
            self.val_labels.append(vl)
            self.sliders.append(s)
            self.sliders_row.pack_start(col, True, True, 0)
        outer.pack_start(self.sliders_row, True, True, 0)

        # Intensity / Scale bar
        self.scale_bar = Gtk.Box(spacing=8)
        sc_lbl = Gtk.Label(label="Intensity:")
        sc_lbl.get_style_context().add_class("eq-freq")
        self.scale_bar.pack_start(sc_lbl, False, False, 0)

        self.scale_slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 5)
        self.scale_slider.set_value(100)
        self.scale_slider.set_draw_value(False)
        self.scale_slider.add_mark(100, Gtk.PositionType.BOTTOM, None)
        self.scale_slider.connect("value-changed", self.on_scale_change)
        self.scale_slider.connect("button-press-event", self.on_scale_dbl)
        self.scale_bar.pack_start(self.scale_slider, True, True, 0)

        self.scale_val_lbl = Gtk.Label(label="100%")
        self.scale_val_lbl.get_style_context().add_class("eq-val")
        self.scale_val_lbl.set_width_chars(5)
        self.scale_bar.pack_start(self.scale_val_lbl, False, False, 0)

        undo_btn = Gtk.Button(label="↶")
        undo_btn.set_tooltip_text("Undo (Ctrl+Z)")
        undo_btn.connect("clicked", lambda _: self.undo())
        self.scale_bar.pack_start(undo_btn, False, False, 0)

        redo_btn = Gtk.Button(label="↷")
        redo_btn.set_tooltip_text("Redo (Ctrl+Y)")
        redo_btn.connect("clicked", lambda _: self.redo())
        self.scale_bar.pack_start(redo_btn, False, False, 0)

        outer.pack_start(self.scale_bar, False, False, 0)

        # Preset & Action toolbar
        bar = Gtk.Box(spacing=6)
        self.combo = Gtk.ComboBoxText()
        self.combo.connect("changed", self.on_preset_selected)
        bar.pack_start(self.combo, True, True, 0)

        imp_btn = Gtk.Button(label="Import")
        imp_btn.set_tooltip_text("Import Equalizer APO / AutoEQ .txt profile")
        imp_btn.connect("clicked", self.on_import_apo)
        bar.pack_start(imp_btn, False, False, 0)

        exp_btn = Gtk.Button(label="Export")
        exp_btn.set_tooltip_text("Export current curve as Equalizer APO .txt")
        exp_btn.connect("clicked", self.on_export_apo)
        bar.pack_start(exp_btn, False, False, 0)

        save_btn = Gtk.Button(label="Save")
        save_btn.set_tooltip_text("Save current curve as custom preset (Ctrl+S)")
        save_btn.connect("clicked", self.on_save_preset)
        bar.pack_start(save_btn, False, False, 0)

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
        reset_btn.connect("clicked", lambda _: self.set_all([0.0]*10))
        bar.pack_start(reset_btn, False, False, 0)

        outer.pack_start(bar, False, False, 0)
        self.refresh_presets()

    def update_route_btn(self):
        routed = is_routed_to_eq()
        self.route_btn.set_visible(not routed)

    def on_route_audio(self, _):
        route_audio_to_eq()
        self.update_route_btn()

    def on_mini_toggle(self, btn):
        self.mini_mode = btn.get_active()
        self.sliders_row.set_visible(not self.mini_mode)
        self.scale_bar.set_visible(not self.mini_mode)
        if self.mini_mode:
            self.resize(680, 265)
        else:
            self.resize(740, 540)

    def current_gains(self):
        return [round(s.get_value(), 1) for s in self.sliders]

    def effective_gains(self):
        return [max(-12.0, min(12.0, round(g * self.scale, 1))) for g in self.current_gains()]

    def push_undo(self):
        snap = self.current_gains()
        if not self.undo_stack or self.undo_stack[-1] != snap:
            self.undo_stack.append(snap)
            if len(self.undo_stack) > 50:
                self.undo_stack.pop(0)
            self.redo_stack.clear()

    def undo(self):
        if not self.undo_stack:
            return
        self.redo_stack.append(self.current_gains())
        prev = self.undo_stack.pop()
        self.set_all(prev, record_undo=False)

    def redo(self):
        if not self.redo_stack:
            return
        self.undo_stack.append(self.current_gains())
        nxt = self.redo_stack.pop()
        self.set_all(nxt, record_undo=False)

    def refresh_presets(self, select_name=None):
        self.updating_combo = True
        self.combo.remove_all()
        all_names = list(BUILTIN_PRESETS.keys()) + list(self.custom_presets.keys())
        for name in all_names:
            self.combo.append_text(name)
        if select_name and select_name in all_names:
            self.combo.set_active(all_names.index(select_name))
        self.updating_combo = False
        self.update_delete_btn()

    def sync_combo_to_gains(self, gains):
        all_presets = {**BUILTIN_PRESETS, **self.custom_presets}
        match = None
        for name, vals in all_presets.items():
            if all(abs(a - b) < 0.05 for a, b in zip(gains, vals)):
                match = name
                break
        self.updating_combo = True
        if match:
            names = list(BUILTIN_PRESETS.keys()) + list(self.custom_presets.keys())
            self.combo.set_active(names.index(match))
        else:
            self.combo.set_active(-1)
        self.updating_combo = False
        self.update_delete_btn()

    def update_delete_btn(self):
        name = self.combo.get_active_text()
        self.del_btn.set_sensitive(name in self.custom_presets)

    def update_status(self, ok):
        ctx = self.status_lbl.get_style_context()
        ctx.remove_class("status-ok")
        ctx.remove_class("status-err")
        if ok:
            self.status_lbl.set_text(f"● PipeWire #{cache['id']}")
            ctx.add_class("status-ok")
        else:
            self.status_lbl.set_text("● PipeWire offline")
            ctx.add_class("status-err")

    def update_peak_label(self, eff):
        peak = max(eff)
        ctx = self.peak_lbl.get_style_context()
        ctx.remove_class("peak-ok")
        ctx.remove_class("peak-warn")
        if peak > 0.1 and not self.byp:
            self.peak_lbl.set_text(f"Peak: +{peak:.1f} dB (clip risk)")
            ctx.add_class("peak-warn")
        else:
            self.peak_lbl.set_text(f"Peak: {peak:+.1f} dB")
            ctx.add_class("peak-ok")

    def flush(self):
        self.timer = None
        gains = self.current_gains()
        self.slots[self.slot] = gains
        if self.auto_profile:
            self.device_profiles[self.current_dev] = gains
        if not self.byp:
            self.update_status(apply_batch(self.effective_gains()))
        self.save_state()
        return False

    def schedule_flush(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(35, self.flush)

    def on_slider_change(self, s, i):
        g = round(s.get_value(), 1)
        self.val_labels[i].set_text(f"{g:+.1f}")
        gains = self.current_gains()
        self.slots[self.slot] = gains
        self.update_peak_label(self.effective_gains())
        self.canvas.queue_draw()
        self.schedule_flush()

    def on_slider_click(self, s, ev, i):
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            self.push_undo()
            s.set_value(0.0)
            return True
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
            s.set_value(100)
            return True
        return False

    def set_all(self, vals, persist=True, record_undo=True):
        if record_undo:
            self.push_undo()
        clamped = [max(-12.0, min(12.0, round(v, 1))) for v in vals]
        for i, s in enumerate(self.sliders):
            s.handler_block_by_func(self.on_slider_change)
            s.set_value(clamped[i])
            s.handler_unblock_by_func(self.on_slider_change)
            self.val_labels[i].set_text(f"{clamped[i]:+.1f}")
        self.slots[self.slot] = clamped
        if self.auto_profile:
            self.device_profiles[self.current_dev] = clamped
        self.sync_combo_to_gains(clamped)
        eff = self.effective_gains()
        self.update_peak_label(eff)
        self.canvas.queue_draw()
        if not self.byp:
            self.update_status(apply_batch(eff))
        if persist:
            save_config(eff)
            self.save_state()

    def on_preset_selected(self, combo):
        if self.updating_combo:
            return
        name = combo.get_active_text()
        self.update_delete_btn()
        if name in BUILTIN_PRESETS:
            self.set_all(BUILTIN_PRESETS[name])
        elif name in self.custom_presets:
            self.set_all(self.custom_presets[name])

    def on_import_apo(self, _):
        dlg = Gtk.FileChooserDialog(
            title="Import Equalizer APO / AutoEQ .txt",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_OPEN, Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("APO / AutoEQ Text (*.txt)")
        flt.add_pattern("*.txt")
        dlg.add_filter(flt)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            try:
                gains = parse_apo_txt(open(path, "r", errors="ignore").read())
                if gains:
                    self.set_all(gains)
                else:
                    msg = Gtk.MessageDialog(
                        transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
                        buttons=Gtk.ButtonsType.OK, text="No valid APO/AutoEQ filters found in file."
                    )
                    msg.run()
                    msg.destroy()
            except Exception as e:
                print("Import error:", e)
        dlg.destroy()

    def on_export_apo(self, _):
        dlg = Gtk.FileChooserDialog(
            title="Export Equalizer APO .txt",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        name = self.combo.get_active_text() or "SystemEQ-curve"
        dlg.set_current_name(f"{name}.txt")
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            if not path.endswith(".txt"):
                path += ".txt"
            with open(path, "w") as f:
                f.write(export_apo_txt(self.effective_gains()))
        dlg.destroy()

    def on_save_preset(self, _):
        dlg = Gtk.Dialog(title="Save Custom Preset", transient_for=self, flags=0)
        dlg.add_buttons(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, Gtk.STOCK_SAVE, Gtk.ResponseType.OK)
        box = dlg.get_content_area()
        box.set_border_width(10)
        box.set_spacing(6)
        box.add(Gtk.Label(label="Preset name:"))
        entry = Gtk.Entry()
        entry.set_activates_default(True)
        dlg.set_default_response(Gtk.ResponseType.OK)
        box.add(entry)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.OK:
            name = re.sub(r'[^\w\s-]', '', entry.get_text()).strip()
            if name and name not in BUILTIN_PRESETS:
                os.makedirs(PRESET_DIR, exist_ok=True)
                gains = self.current_gains()
                with open(os.path.join(PRESET_DIR, f"{name}.json"), "w") as f:
                    json.dump(gains, f)
                self.custom_presets[name] = gains
                self.refresh_presets(select_name=name)
        dlg.destroy()

    def on_delete_preset(self, _):
        name = self.combo.get_active_text()
        if name in self.custom_presets:
            try:
                os.remove(os.path.join(PRESET_DIR, f"{name}.json"))
            except OSError:
                pass
            del self.custom_presets[name]
            self.refresh_presets()

    def on_normalize(self, _):
        gains = self.current_gains()
        peak = max(gains)
        if peak > 0.0:
            self.set_all([max(-12.0, round(g - peak, 1)) for g in gains])

    def on_bypass(self, btn):
        self.byp = btn.get_active()
        btn.set_label("Bypass ON" if self.byp else "Bypass")
        self.update_peak_label(self.effective_gains())
        self.canvas.queue_draw()
        self.update_status(apply_batch([0.0]*10 if self.byp else self.effective_gains()))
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
        if self.auto_profile:
            self.device_profiles[self.current_dev] = self.current_gains()
        self.save_state()

    def poll_device(self):
        self.update_route_btn()
        new_dev = detect_output_device()
        if new_dev != self.current_dev:
            if self.auto_profile:
                self.device_profiles[self.current_dev] = self.current_gains()
            self.current_dev = new_dev
            self.dev_lbl.set_text(f"[{device_label(new_dev)}]")
            self.dev_lbl.set_tooltip_text(f"Active sink: {new_dev}")
            if self.auto_profile and new_dev in self.device_profiles:
                self.set_all(self.device_profiles[new_dev], record_undo=False)
        return True

    def on_key(self, _, ev):
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(ev.state & Gdk.ModifierType.SHIFT_MASK)
        key = Gdk.keyval_name(ev.keyval)
        if ctrl and key in ("q", "Q"):
            self.destroy()
            return True
        if ctrl and key in ("r", "R"):
            self.set_all([0.0]*10)
            return True
        if ctrl and key in ("s", "S"):
            self.on_save_preset(None)
            return True
        if ctrl and key in ("z", "Z"):
            self.redo() if shift else self.undo()
            return True
        if ctrl and key in ("y", "Y"):
            self.redo()
            return True
        if not ctrl and key in ("b", "B"):
            self.byp_btn.set_active(not self.byp)
            return True
        if not ctrl and key in ("a", "A"):
            self.on_ab_toggle(None)
            return True
        if not ctrl and key in ("m", "M"):
            self.mini_btn.set_active(not self.mini_mode)
            return True
        return False

    # --- Interactive Cairo Graph Handlers ---
    def nearest_node(self, x, y, radius=18.0):
        best_i, best_d = None, radius
        for i, (nx, ny) in enumerate(self.node_coords):
            d = math.hypot(x - nx, y - ny)
            if d < best_d:
                best_d, best_i = d, i
        return best_i

    def y_to_db(self, y):
        _, _, pad_t, pad_b, _, h = self.plot_geom
        ph = max(1, h - pad_t - pad_b)
        db = 15.0 - (y - pad_t) / ph * 30.0
        return max(-12.0, min(12.0, db))

    def on_canvas_press(self, _, ev):
        idx = self.nearest_node(ev.x, ev.y)
        if idx is None:
            return False
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            self.push_undo()
            self.sliders[idx].set_value(0.0)
            return True
        if ev.type == Gdk.EventType.BUTTON_PRESS and ev.button == 1:
            self.push_undo()
            self.drag_idx = idx
            return True
        return False

    def on_canvas_release(self, _, ev):
        if self.drag_idx is not None:
            self.drag_idx = None
            self.canvas.queue_draw()
            return True
        return False

    def on_canvas_motion(self, _, ev):
        if self.drag_idx is not None:
            target_db = self.y_to_db(ev.y)
            base_db = max(-12.0, min(12.0, target_db / self.scale)) if self.scale > 0.05 else target_db
            step = 0.1 if (ev.state & Gdk.ModifierType.SHIFT_MASK) else 0.5
            snapped = round(base_db / step) * step
            self.sliders[self.drag_idx].set_value(snapped)
            return True
        idx = self.nearest_node(ev.x, ev.y)
        if idx != self.hover_idx:
            self.hover_idx = idx
            win = self.canvas.get_window()
            if win:
                cursor = Gdk.Cursor.new_from_name(Gdk.Display.get_default(), "grab" if idx is not None else "default")
                win.set_cursor(cursor)
            self.canvas.queue_draw()
        return False

    def on_canvas_scroll(self, _, ev):
        idx = self.nearest_node(ev.x, ev.y)
        if idx is None:
            return False
        step = 0.1 if (ev.state & Gdk.ModifierType.SHIFT_MASK) else 0.5
        delta = step if ev.direction == Gdk.ScrollDirection.UP else (-step if ev.direction == Gdk.ScrollDirection.DOWN else 0.0)
        if delta != 0.0:
            self.push_undo()
            self.sliders[idx].set_value(max(-12.0, min(12.0, self.sliders[idx].get_value() + delta)))
            return True
        return False

    def on_canvas_leave(self, _, __):
        if self.hover_idx is not None:
            self.hover_idx = None
            self.canvas.queue_draw()
        return False

    def on_draw(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        pad_l, pad_r, pad_t, pad_b = 34, 14, 12, 22
        pw, ph = max(1, w - pad_l - pad_r), max(1, h - pad_t - pad_b)
        self.plot_geom = (pad_l, pad_r, pad_t, pad_b, w, h)

        r = 8
        cr.new_sub_path()
        cr.arc(w - r, r, r, -math.pi/2, 0)
        cr.arc(w - r, h - r, r, 0, math.pi/2)
        cr.arc(r, h - r, r, math.pi/2, math.pi)
        cr.arc(r, r, r, math.pi, 3*math.pi/2)
        cr.close_path()
        cr.set_source_rgb(0.09, 0.11, 0.14)
        cr.fill()

        f_min, f_max = 20.0, 20000.0
        log_min, log_max = math.log10(f_min), math.log10(f_max)

        def fx(f):
            return pad_l + (math.log10(f) - log_min) / (log_max - log_min) * pw

        def gy(db):
            clamped = max(-15.0, min(15.0, db))
            return pad_t + (15.0 - clamped) / 30.0 * ph

        cr.select_font_face("monospace", 0, 0)
        cr.set_font_size(10)
        for db in (12, 6, 0, -6, -12):
            y = gy(db)
            cr.set_source_rgba(1, 1, 1, 0.28 if db == 0 else 0.08)
            cr.set_line_width(1.2 if db == 0 else 0.8)
            cr.move_to(pad_l, y)
            cr.line_to(w - pad_r, y)
            cr.stroke()
            cr.set_source_rgba(0.75, 0.80, 0.86, 0.7)
            cr.move_to(4, y + 3)
            cr.show_text(f"{db:+d}" if db != 0 else " 0")

        for f, lbl in zip(FREQS, [x[1] for x in BANDS]):
            x = fx(f)
            cr.set_source_rgba(1, 1, 1, 0.07)
            cr.set_line_width(0.8)
            cr.move_to(x, pad_t)
            cr.line_to(x, h - pad_b)
            cr.stroke()
            cr.set_source_rgba(0.75, 0.80, 0.86, 0.65)
            ext = cr.text_extents(lbl)
            cr.move_to(x - ext.width / 2, h - 6)
            cr.show_text(lbl)

        eff = self.effective_gains()
        steps = 140
        eval_freqs = [10 ** (log_min + (log_max - log_min) * i / (steps - 1)) for i in range(steps)]
        resp = compute_curve(eff, eval_freqs)

        zero_y = gy(0)
        pts = [(fx(f), gy(db)) for f, db in zip(eval_freqs, resp)]

        cr.move_to(pts[0][0], zero_y)
        for x, y in pts:
            cr.line_to(x, y)
        cr.line_to(pts[-1][0], zero_y)
        cr.close_path()
        cr.set_source_rgba(0.6, 0.65, 0.7, 0.10) if self.byp else cr.set_source_rgba(0.30, 0.65, 1.0, 0.18)
        cr.fill()

        cr.move_to(*pts[0])
        for x, y in pts[1:]:
            cr.line_to(x, y)
        if self.byp:
            cr.set_dash([5, 4])
            cr.set_source_rgba(0.65, 0.7, 0.75, 0.6)
        else:
            cr.set_dash([])
            cr.set_source_rgb(0.30, 0.68, 1.0)
        cr.set_line_width(2.2)
        cr.stroke()
        cr.set_dash([])

        self.node_coords = []
        active_i = self.drag_idx if self.drag_idx is not None else self.hover_idx
        for i, (f, g) in enumerate(zip(FREQS, eff)):
            x, y = fx(f), gy(g)
            self.node_coords.append((x, y))
            if i == active_i:
                cr.arc(x, y, 8.5, 0, 2 * math.pi)
                cr.set_source_rgba(0.30, 0.78, 1.0, 0.25)
                cr.fill()
            cr.arc(x, y, 4.5 if i == active_i else 3.5, 0, 2 * math.pi)
            if self.byp:
                cr.set_source_rgba(0.65, 0.7, 0.75, 0.6)
            elif i == active_i:
                cr.set_source_rgb(0.70, 0.92, 1.0)
            elif g > 0.1:
                cr.set_source_rgb(0.45, 0.80, 1.0)
            else:
                cr.set_source_rgb(0.30, 0.68, 1.0)
            cr.fill()

        if active_i is not None:
            nx, ny = self.node_coords[active_i]
            txt = f"{BANDS[active_i][1]}Hz {eff[active_i]:+.1f}dB"
            ext = cr.text_extents(txt)
            bx = max(pad_l + 4, min(w - pad_r - ext.width - 10, nx - ext.width / 2 - 4))
            by = ny - 24 if ny > pad_t + 26 else ny + 10
            cr.set_source_rgba(0.14, 0.18, 0.24, 0.92)
            cr.rectangle(bx, by, ext.width + 8, 16)
            cr.fill()
            cr.set_source_rgb(0.92, 0.96, 1.0)
            cr.move_to(bx + 4, by + 12)
            cr.show_text(txt)

    def save_state(self):
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        data = {
            "slot": self.slot,
            "slots": self.slots,
            "byp": self.byp,
            "scale": self.scale,
            "auto_profile": self.auto_profile,
            "device_profiles": self.device_profiles,
        }
        with open(STATE_FILE, "w") as f:
            json.dump(data, f)

    def load_state(self):
        if os.path.exists(STATE_FILE):
            try:
                data = json.load(open(STATE_FILE))
                self.slot = data.get("slot", "A")
                self.slots = data.get("slots", {"A": [0.0]*10, "B": [0.0]*10})
                self.byp = bool(data.get("byp", False))
                self.scale = float(data.get("scale", 1.0))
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
            except Exception:
                pass
        last = [0.0]*10
        if os.path.exists(CONF):
            try:
                v = re.findall(r'"Gain" = (-?[\d.]+)', open(CONF).read())
                if len(v) >= 10:
                    last = [float(x) for x in v[:10]]
            except Exception:
                pass
        self.slots["A"] = last
        self.set_all(last, persist=False, record_undo=False)

    def on_quit(self, _):
        gains = self.current_gains()
        self.slots[self.slot] = gains
        if self.auto_profile:
            self.device_profiles[self.current_dev] = gains
        save_config(self.effective_gains())
        self.save_state()
        Gtk.main_quit()

if __name__ == "__main__":
    SystemEQ()
    Gtk.main()
