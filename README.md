# SystemEQ

A lightweight, studio-style **system-wide PipeWire equalizer** for Linux built with Python 3, GTK3, and Cairo—zero external `pip` dependencies.

[assets/screenshot.png]

## Features

- **10 / 15 / 31-Band ISO Modes:** Switch seamlessly between 1-octave (10-band), 2/3-octave (15-band), and 1/3-octave studio graphic EQ (31-band, `20 Hz – 20 kHz`) with automatic curve resampling and PipeWire reload.
- **Interactive Cairo Frequency Curve:** Real-time biquad response graph (`bq_lowshelf`, `bq_peaking`, `bq_highshelf`) with click-and-drag nodes, scroll-wheel fine-tuning, and frequency zone markers (`SUB` through `AIR`).
- **Live Zero-Restart DSP Updates:** Batched `pw-cli` `Props` updates with 35 ms debounce—drag sliders or curve nodes and hear changes instantaneously.
- **Per-Device Auto-Profiles:** Detects active output sinks (Speakers, Bluetooth, USB Audio, HDMI) and automatically saves & restores separate EQ curves per device.
- **Equalizer APO / AutoEQ `.txt` Import & Export:** Load headphone correction profiles (Parametric `PK`/`LSC`/`HSC` or `GraphicEQ`) directly from AutoEQ or Oratory1990, or export your own curves.
- **Unlimited Custom Presets:** Built-in presets (`Flat`, `Bass Boost`, `Vocal`, `Bright`, `V-Shape`, `Late Night`) plus unlimited custom `.json` presets saved in `~/.config/pipewire/eq-presets/`.
- **A/B Compare & Clone:** Flip between Slot A and Slot B with one click (`A`), or right-click `Slot: A` to clone your current curve into the other slot.
- **Anti-Clipping Normalize & Peak Monitor:** Live peak headroom indicator with one-click normalization to pull the highest boost down to `0.0 dB`.
- **Intensity Slider (`0%–150%`) & Undo/Redo:** Scale your entire curve without losing band ratios, with a 50-step Undo/Redo history.
- **Compact Mini-Mode (`M`) & Route Audio Guard:** Shrink to a floating curve-only window, and snap audio routing back to `sys_eq_input` in one click if another device takes over.

## Requirements

- Linux with **PipeWire** (`pipewire`, `pipewire-pulse`, `wireplumber`)
- `pactl` (`pulseaudio-utils`)
- Python 3 with GTK3 & Cairo bindings:

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 pulseaudio-utils
```

## Quick Install

```bash
git clone https://github.com/Apersonwithtoenail/SystemEQ.git
cd SystemEQ
chmod +x install.sh
./install.sh
```

Or run directly without installing:

```bash
python3 eq.py
```

## Shortcuts & Controls

| Action | Shortcut / Gesture |
| :--- | :--- |
| Toggle Bypass | `B` |
| Switch Slot A / B | `A` |
| Clone Slot A → B | Right-click `Slot: A` |
| Toggle Mini-Mode | `M` |
| Undo / Redo | `Ctrl+Z` / `Ctrl+Y` |
| Save Custom Preset | `Ctrl+S` |
| Reset All Bands to `0 dB` | `Ctrl+R` |
| Fine-tune Band (`0.1 dB`) | `Shift` + drag or scroll on graph dot |
| Reset Single Band to `0 dB` | Double-click slider or graph dot |
| Reset Intensity to `100%` | Double-click Intensity slider |
| Quit | `Ctrl+Q` |

## Config & Data Paths

- `~/.config/pipewire/pipewire.conf.d/sys-eq.conf` — Auto-generated stereo PipeWire `filter-chain` config
- `~/.config/pipewire/eq-presets/*.json` — Saved custom user presets
- `~/.config/pipewire/eq-state.json` — Persisted UI state, A/B slots, and per-device profiles
