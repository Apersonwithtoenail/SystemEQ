#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
chmod +x "$DIR/eq.py"

if [ ! -f "$HOME/.config/pipewire/pipewire.conf.d/sys-eq.conf" ]; then
  python3 -c "import importlib.util; s=importlib.util.spec_from_file_location('eq','$DIR/eq.py'); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m.save_config([0.0]*10, 10)"
  systemctl --user restart pipewire pipewire-pulse wireplumber || true
fi

mkdir -p "$HOME/.local/share/applications"
cat << DESKTOP > "$HOME/.local/share/applications/system-eq.desktop"
[Desktop Entry]
Name=System EQ
Comment=10/15/31-Band PipeWire Audio Equalizer
Exec=/usr/bin/env python3 $DIR/eq.py
Icon=audio-card
Terminal=false
Type=Application
Categories=AudioVideo;Audio;Mixer;
DESKTOP

echo "SystemEQ installed! Launch it from your app menu or run: python3 $DIR/eq.py"
