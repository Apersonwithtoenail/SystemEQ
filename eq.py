#!/usr/bin/env python3
import gi, subprocess, json, os, re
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

cache = {"id": None, "tries": 0}

def find_node():
    try:
        for o in json.loads(subprocess.run(["pw-dump"],capture_output=True,text=True).stdout):
            if o.get("info",{}).get("props",{}).get("node.name")=="sys_eq": return o["id"]
    except: pass
    return None

def node_id():
    if cache["id"] is None and cache["tries"] < 5:
        cache["id"] = find_node()
        cache["tries"] += 1
    return cache["id"]

def apply_batch(gains):
    """One pw-cli call for all 10 bands instead of one per band."""
    n = node_id()
    if n is None: return
    pairs = "".join(f' "{b}": {{"Gain": {g} }}' for b,g in zip([x[0] for x in BANDS],gains))
    subprocess.run(["pw-cli","s",str(n),"Props","{"+pairs+" }"],capture_output=True)

def save_config(g):
    os.makedirs(CONF_DIR, exist_ok=True)
    nodes="".join(f'{{ type = builtin, name = "{b}", label = {LBL[i]}, '
        f'control = {{ "Freq" = {FREQS[i]}, "Q" = {Q[i]}, "Gain" = {g[i]} }} }},\n'
        for i,b in enumerate([x[0] for x in BANDS]))
    open(CONF,"w").write('context.modules = [\n  { name = libpipewire-module-filter-chain\n'
        '    args = { node.description = "System EQ"\n      filter.graph = { nodes = [\n'
        + nodes +
        '      ] }\n      capture.props = { media.class = Audio/Sink, '
        'node.name = "sys_eq_input", audio.position = [ FL FR ] }\n    }\n  }\n]\n')

sliders=[]; labels=[]
presets={"Flat":[0]*10,
         "Bass Boost":[6,5,4,3,2,1,0,0,0,0],
         "Vocal":[-1,-1,0,2,3,2,1,2,3,1],
         "Bright":[0,0,0,0,0,1,2,3,4,5]}
byp={"on":False}
timer=None

def flush():
    global timer
    timer = None
    if not byp["on"]:
        apply_batch([s.get_value() for s in sliders])
    return False

def on_change(s,i):
    g=round(s.get_value(),1); labels[i].set_text(f"{BANDS[i][1]}Hz  {g:+.1f}dB")
    global timer
    if timer: GLib.source_remove(timer)
    timer = GLib.timeout_add(40, flush)   # debounce: fire once per drag, not per tick

def dbl(s,ev,i):
    if ev.type==Gdk.EventType.BUTTON_PRESS and ev.button==1 and ev.get_click_count()==2:
        s.set_value(0.0); return True
    return False

def set_all(v):
    for i,s in enumerate(sliders):
        s.handler_block_by_func(on_change); s.set_value(v[i]); s.handler_unblock_by_func(on_change)
        labels[i].set_text(f"{BANDS[i][1]}Hz  {v[i]:+.1f}dB")
    apply_batch(v); save_config(v)

def preset(btn,n): set_all(presets[n])
def reset(btn): set_all([0.0]*10)

def bypass(btn):
    byp["on"]=not byp["on"]; btn.set_label(f"Bypass {'ON' if byp['on'] else 'OFF'}")
    if byp["on"]: apply_batch([0.0]*10)
    else: set_all([s.get_value() for s in sliders])

win=Gtk.Window(title="System EQ"); win.set_default_size(540,420)
win.connect("destroy",Gtk.main_quit)
outer=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8); win.add(outer)
row=Gtk.Box(spacing=2); outer.pack_start(row,True,True,0)
for i,(b,f) in enumerate(BANDS):
    col=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
    s=Gtk.Scale.new(Gtk.Orientation.VERTICAL); s.set_range(-12,12)
    s.set_increments(0.5,1.0); s.set_size_request(44,-1)
    s.connect("value-changed",on_change,i); s.connect("event",dbl,i)
    l=Gtk.Label(label=f); col.pack_start(l,False,False,0); col.pack_start(s,True,True,0)
    labels.append(l); sliders.append(s); row.pack_start(col,True,True,0)
pr=Gtk.Box(spacing=6); outer.pack_start(pr,False,False,0)
for n in presets: b=Gtk.Button(label=n); b.connect("clicked",preset,n); pr.pack_start(b,False,False,0)
bb=Gtk.Button(label="Bypass OFF"); bb.connect("clicked",bypass); pr.pack_start(bb,False,False,0)
rb=Gtk.Button(label="Reset All"); rb.connect("clicked",reset); pr.pack_start(rb,False,False,0)

last=[0.0]*10
if os.path.exists(CONF):
    try:
        v=re.findall(r'"Gain" = (-?[\d.]+)',open(CONF).read())
        if len(v)>=10: last=[float(x) for x in v[:10]]
    except: pass
set_all(last); win.show_all(); Gtk.main()
