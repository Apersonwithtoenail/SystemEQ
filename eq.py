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
    """One pw-cli call for all 10 bands, with one auto-reconnect retry."""
    for attempt in range(2):
        n = node_id(force=(attempt == 1))
        if n is None:
            return False
        pairs = "".join(f' "{b}": {{"Gain": {round(g, 2)} }}' for (b, _), g in zip(BANDS, gains))
        res = subprocess.run(["pw-cli", "s", str(n), "Props", "{" + pairs + " }"], capture_output=True)
        if res.returncode == 0:
            return True
        cache["id"] = None
    return False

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

def biquad_coeffs(kind, f0, q, gain_db, fs=48000.0):
    if abs(gain_db) < 1e-4:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * f0 / fs
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2.0 * q)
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
        self.set_default_size(680, 500)
        self.set_border_width(12)
        self.connect("destroy", self.on_quit)
        self.connect("key-press-event", self.on_key)

        self.byp = False
        self.slot = "A"
        self.slots = {"A": [0.0]*10, "B": [0.0]*10}
        self.timer = None
        self.custom_presets = load_custom_presets()
        self.sliders = []
        self.val_labels = []
        self.updating_combo = False

        self.apply_css()
        self.build_ui()
        self.load_state()
        self.update_status(apply_batch([0.0]*10 if self.byp else self.current_gains()))
        self.show_all()

    def apply_css(self):
        css = b"""
        .eq-title { font-weight: 700; font-size: 14px; }
        .eq-val { font-family: monospace; font-size: 11px; }
        .eq-freq { font-size: 11px; opacity: 0.8; }
        .status-ok { color: #2ecc71; font-size: 12px; }
        .status-err { color: #e74c3c; font-size: 12px; }
        .peak-warn { color: #f39c12; font-weight: 700; font-family: monospace; font-size: 12px; }
        .peak-ok { opacity: 0.75; font-family: monospace; font-size: 12px; }
        """
        prov = Gtk.CssProvider()
        prov.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def build_ui(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(outer)

        # Header bar
        hdr = Gtk.Box(spacing=8)
        title = Gtk.Label(label="System EQ")
        title.get_style_context().add_class("eq-title")
        hdr.pack_start(title, False, False, 0)

        self.status_lbl = Gtk.Label(label="● PipeWire")
        hdr.pack_start(self.status_lbl, False, False, 6)

        self.peak_lbl = Gtk.Label(label="Peak: +0.0 dB")
        self.peak_lbl.get_style_context().add_class("peak-ok")
        hdr.pack_start(self.peak_lbl, False, False, 6)

        self.byp_btn = Gtk.ToggleButton(label="Bypass")
        self.byp_btn.connect("toggled", self.on_bypass)
        hdr.pack_end(self.byp_btn, False, False, 0)

        self.ab_btn = Gtk.Button(label="Slot: A")
        self.ab_btn.set_tooltip_text("Switch between A and B curves (Shortcut: A)")
        self.ab_btn.connect("clicked", self.on_ab_toggle)
        hdr.pack_end(self.ab_btn, False, False, 0)

        outer.pack_start(hdr, False, False, 0)

        # Live Cairo EQ Curve
        self.canvas = Gtk.DrawingArea()
        self.canvas.set_size_request(-1, 165)
        self.canvas.connect("draw", self.on_draw)
        outer.pack_start(self.canvas, False, True, 0)

        # 10-band sliders
        row = Gtk.Box(spacing=4, homogeneous=True)
        for i, (_, f_lbl) in enumerate(BANDS):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            vl = Gtk.Label(label="+0.0")
            vl.get_style_context().add_class("eq-val")

            s = Gtk.Scale.new(Gtk.Orientation.VERTICAL)
            s.set_range(-12.0, 12.0)
            s.set_inverted(True)  # +12 dB at top, -12 dB at bottom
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
            row.pack_start(col, True, True, 0)
        outer.pack_start(row, True, True, 0)

        # Preset & Action controls
        bar = Gtk.Box(spacing=6)
        self.combo = Gtk.ComboBoxText()
        self.combo.connect("changed", self.on_preset_selected)
        bar.pack_start(self.combo, True, True, 0)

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

    def update_delete_btn(self):
        name = self.combo.get_active_text()
        self.del_btn.set_sensitive(name in self.custom_presets)

    def current_gains(self):
        return [round(s.get_value(), 1) for s in self.sliders]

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

    def update_peak_label(self, gains):
        peak = max(gains)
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
        if not self.byp:
            self.update_status(apply_batch(gains))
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
        self.update_peak_label(gains)
        self.canvas.queue_draw()
        self.schedule_flush()

    def on_slider_click(self, s, ev, i):
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            s.set_value(0.0)
            return True
        return False

    def set_all(self, vals, persist=True):
        for i, s in enumerate(self.sliders):
            s.handler_block_by_func(self.on_slider_change)
            s.set_value(max(-12.0, min(12.0, vals[i])))
            s.handler_unblock_by_func(self.on_slider_change)
            self.val_labels[i].set_text(f"{vals[i]:+.1f}")
        self.slots[self.slot] = [round(v, 1) for v in vals]
        self.update_peak_label(self.slots[self.slot])
        self.canvas.queue_draw()
        if not self.byp:
            self.update_status(apply_batch(self.slots[self.slot]))
        if persist:
            save_config(self.slots[self.slot])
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
        self.update_peak_label(self.current_gains())
        self.canvas.queue_draw()
        self.update_status(apply_batch([0.0]*10 if self.byp else self.current_gains()))
        self.save_state()

    def on_ab_toggle(self, _):
        self.slots[self.slot] = self.current_gains()
        self.slot = "B" if self.slot == "A" else "A"
        self.ab_btn.set_label(f"Slot: {self.slot}")
        self.set_all(self.slots[self.slot])

    def on_key(self, _, ev):
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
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
        if not ctrl and key in ("b", "B"):
            self.byp_btn.set_active(not self.byp)
            return True
        if not ctrl and key in ("a", "A"):
            self.on_ab_toggle(None)
            return True
        return False

    def on_draw(self, widget, cr):
        w = widget.get_allocated_width()
        h = widget.get_allocated_height()
        pad_l, pad_r, pad_t, pad_b = 34, 14, 12, 22
        pw, ph = max(1, w - pad_l - pad_r), max(1, h - pad_t - pad_b)

        # Dark slate panel background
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

        # Horizontal dB grid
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

        # Vertical frequency grid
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

        # Compute & draw frequency response curve
        gains = self.current_gains()
        steps = 140
        eval_freqs = [10 ** (log_min + (log_max - log_min) * i / (steps - 1)) for i in range(steps)]
        resp = compute_curve(gains, eval_freqs)

        zero_y = gy(0)
        pts = [(fx(f), gy(db)) for f, db in zip(eval_freqs, resp)]

        # Shaded fill under curve
        cr.move_to(pts[0][0], zero_y)
        for x, y in pts:
            cr.line_to(x, y)
        cr.line_to(pts[-1][0], zero_y)
        cr.close_path()
        if self.byp:
            cr.set_source_rgba(0.6, 0.65, 0.7, 0.10)
        else:
            cr.set_source_rgba(0.30, 0.65, 1.0, 0.18)
        cr.fill()

        # Curve stroke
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

        # Band control dots
        for f, g in zip(FREQS, gains):
            x, y = fx(f), gy(g)
            cr.arc(x, y, 3.5, 0, 2 * math.pi)
            if self.byp:
                cr.set_source_rgba(0.65, 0.7, 0.75, 0.6)
            elif g > 0.1:
                cr.set_source_rgb(0.45, 0.80, 1.0)
            else:
                cr.set_source_rgb(0.30, 0.68, 1.0)
            cr.fill()

    def save_state(self):
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        data = {"slot": self.slot, "slots": self.slots, "byp": self.byp}
        with open(STATE_FILE, "w") as f:
            json.dump(data, f)

    def load_state(self):
        if os.path.exists(STATE_FILE):
            try:
                data = json.load(open(STATE_FILE))
                self.slot = data.get("slot", "A")
                self.slots = data.get("slots", {"A": [0.0]*10, "B": [0.0]*10})
                self.byp = bool(data.get("byp", False))
                self.ab_btn.set_label(f"Slot: {self.slot}")
                self.byp_btn.handler_block_by_func(self.on_bypass)
                self.byp_btn.set_active(self.byp)
                self.byp_btn.set_label("Bypass ON" if self.byp else "Bypass")
                self.byp_btn.handler_unblock_by_func(self.on_bypass)
                self.set_all(self.slots[self.slot], persist=False)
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
        self.set_all(last, persist=False)

    def on_quit(self, _):
        gains = self.current_gains()
        self.slots[self.slot] = gains
        save_config(gains)
        self.save_state()
        Gtk.main_quit()

if __name__ == "__main__":
    SystemEQ()
    Gtk.main()
