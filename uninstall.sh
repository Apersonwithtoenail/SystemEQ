#!/usr/bin/env bash
set -e

echo "Removing SystemEQ..."

rm -f "$HOME/.config/pipewire/pipewire.conf.d/sys-eq.conf"
rm -f "$HOME/.local/share/applications/system-eq.desktop"

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$HOME/.config/pipewire/eq-presets" "$HOME/.config/pipewire/eq-state.json"
  echo "Removed saved presets and UI state (--purge)."
fi

# Restart PipeWire so the virtual sys_eq_input sink is unloaded
systemctl --user restart pipewire pipewire-pulse wireplumber || true
sleep 1.5

# Reset default sink back to a real hardware output device
if command -v pactl >/dev/null 2>&1; then
  REAL_SINK="$(pactl list sinks short 2>/dev/null | awk '$2 != "sys_eq_input" && $2 != "auto_null" {print $2; exit}')"
  if [ -n "$REAL_SINK" ]; then
    pactl set-default-sink "$REAL_SINK" 2>/dev/null || true
    pactl list sink-inputs short 2>/dev/null | awk '{print $1}' | while read -r sid; do
      [ -n "$sid" ] && pactl move-sink-input "$sid" "$REAL_SINK" 2>/dev/null || true
    done
    echo "Default audio output restored to: $REAL_SINK"
  fi
fi

echo "SystemEQ uninstalled! Audio controls have been restored."
