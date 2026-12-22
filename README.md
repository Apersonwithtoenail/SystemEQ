# SystemEQ

A lightweight, studio-style **system-wide PipeWire equalizer** for Linux built with Python 3, GTK3, and Cairo—zero external `pip` dependencies.

[assets/screenshot.png]

## Features

- **10 / 15 / 31-Band ISO Modes:** Switch seamlessly between 1-octave (10-band), 2/3-octave (15-band), and 1/3-octave studio graphic EQ (31-band, `20 Hz – 20 kHz`) with automatic curve resampling and PipeWire reload.
- **Smart Clean (`C`) Mastering Chain:** Anti-distortion protection combining a 30 Hz high-pass rumble filter, automatic headroom compensation, and a stereo-linked `-0.5 dB` brickwall lookahead limiter (`fastLookaheadLimiter` from `swh-plugins`).
- **Clean Boost (`0–12 dB`):** Clean loudness boost driven through the stereo lookahead limiter without harsh clipping.
- **Interactive Cairo Frequency Curve:** Real-time biquad response graph (`bq_lowshelf`, `bq_peaking`, `bq_highshelf`) with click-and-drag nodes, scroll-wheel fine-tuning (`Shift` for `0.1 dB`), double-click reset, and frequency zone markers (`SUB` through `AIR`).
- **Live FFT Spectrum Analyzer (`S`) & VU Meter:** Smooth 4096-pt cubic-Bezier FFT spectrum overlay with floating peak-hold ghost line (optional `numpy` with pure-Python FFT fallback), paired with a live right-edge VU & peak-hold meter.
- **Live Zero-Restart DSP Updates:** Batched `pw-cli` `Props` updates with 35 ms debounce—drag sliders or curve nodes and hear changes instantaneously.
- **Per-Device Auto-Profiles:** Detects active output sinks (Speakers, Bluetooth, USB Audio, HDMI) and automatically saves & restores separate EQ curves per device.
- **Equalizer APO / AutoEQ `.txt` Import & Export:** Load headphone correction profiles (Parametric `PK`/`LSC`/`HSC` or `GraphicEQ`) directly from AutoEQ or Oratory1990, or export your own curves.
- **Unlimited Custom Presets:** Built-in presets (`Flat`, `Bass Boost`, `Vocal`, `Bright`, `V-Shape`, `Late Night`) plus unlimited custom `.json` presets saved in `~/.config/pipewire/eq-presets/`.
- **A/B Compare & Clone:** Flip between Slot A and Slot B with one click (`A`), or right-click `Slot: A` to clone your current curve into the other slot.
- **Anti-Clipping Normalize & Peak Monitor:** Live peak headroom indicator with one-click normalization to pull the highest boost down to `0.0 dB`.
- **Intensity Slider (`0%–150%`) & Undo/Redo:** Scale your entire curve without losing band ratios, with a 50-step Undo/Redo history.
- **Compact Mini-Mode (`M`) & Route Audio Guard:** Shrink to a floating curve-only window, resize graph vs. faders freely with the splitter, and snap audio routing back to `sys_eq_input` in one click if another device takes over.

## Requirements

- Linux with **PipeWire** (`pipewire`, `pipewire-pulse`, `wireplumber`)
- `pactl` (`pulseaudio-utils`) and `parec` (fallback: `pw-cat`)
- `swh-plugins` (for the stereo-linked `fastLookaheadLimiter` used by Smart Clean & Clean Boost)
- Python 3 with GTK3 & Cairo bindings (optional: `python3-numpy` for 4096-pt FFT; falls back to pure-Python FFT)

**Debian / Ubuntu / Kali:**
```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 pulseaudio-utils swh-plugins ladspa-sdk
```

**Arch Linux:**
```bash
sudo pacman -S python-gobject gtk3 python-cairo libpulse swh-plugins ladspa
```

**Fedora:**
```bash
sudo dnf install python3-gobject gtk3 python3-cairo pulseaudio-utils ladspa-swh-plugins ladspa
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
| Toggle Smart Clean | `C` |
| Toggle Spectrum Analyzer | `S` |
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
| Reset Clean Boost to `0.0 dB` | Double-click Clean Boost slider |
| Quit | `Ctrl+Q` |

## Config & Data Paths

- `~/.config/pipewire/pipewire.conf.d/sys-eq.conf` — Auto-generated stereo PipeWire `filter-chain` config
- `~/.config/pipewire/eq-presets/*.json` — Saved custom user presets
- `~/.config/pipewire/eq-state.json` — Persisted UI state, A/B slots, and per-device profiles

## Uninstall

To cleanly remove SystemEQ and restore your default audio output & volume controls:

```bash
chmod +x uninstall.sh
./uninstall.sh
```

To also delete your saved presets and UI state:

```bash
./uninstall.sh --purge
```

Or manually (without the repo folder):

```bash
rm -f ~/.config/pipewire/pipewire.conf.d/sys-eq.conf ~/.local/share/applications/system-eq.desktop
systemctl --user restart pipewire pipewire-pulse wireplumber
```
