# SystemEQ
10-band system-wide PipeWire equalizer (Python + GTK3)

## Features
- 10-band EQ (31 Hz - 16 kHz) with live updates
- Presets: Flat, Bass Boost, Vocal, Bright
- Bypass, Reset All, double-click a band to zero it
- Batched updates (one pw-cli call per drag) + 40 ms debounce
- Saves config to ~/.config/pipewire/pipewire.conf.d/sys-eq.conf

## Usage
    python3 eq.py
