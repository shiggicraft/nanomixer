#!/usr/bin/env bash
# Installer for nanomixer (runtime service + GUI configurator).
# Idempotent, makes backups, does not irreversibly delete anything existing.
# Run ON THE HOST (not inside a VS Code / Flatpak sandbox):  bash install.sh
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=/usr/bin/python3
BIN="$HOME/.local/bin"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="nanokontrol-mixer.service"
CONFIG_DIR="$HOME/.config/nanokontrol-mixer"
STAMP="$(date +%Y%m%d-%H%M%S)"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }

say "Repo directory: $REPO (inserted into unit/launcher)"

say "Preflight: checking dependencies in $PY"
missing=0
for mod in mido PyQt6.QtCore tomllib tomli_w; do
  if "$PY" -c "import $mod" 2>/dev/null; then
    echo "    ok  $mod"
  else
    echo "    MISSING  $mod"; missing=1
  fi
done
if [ "$missing" -ne 0 ]; then
  warn "Missing modules. On CachyOS/Arch for example:"
  warn "   sudo pacman -S --needed python-pyqt6 python-mido python-rtmidi"
  warn "   (tomli_w: sudo pacman -S python-tomli-w  OR  $PY -m pip install --user --break-system-packages tomli-w)"
  warn "Install continues, but runtime/GUI will only start after the missing deps are installed."
fi

say "GUI launcher -> $BIN/nanomixer-config"
mkdir -p "$BIN"
sed "s|@REPO@|$REPO|g" "$REPO/resources/nanomixer-config" > "$BIN/nanomixer-config"
chmod 0755 "$BIN/nanomixer-config"

say "App icon -> hicolor theme (nanomixer.svg/.png)"
install -Dm0644 "$REPO/resources/nanomixer.svg" "$ICONS/scalable/apps/nanomixer.svg"
install -Dm0644 "$REPO/resources/nanomixer.png" "$ICONS/256x256/apps/nanomixer.png"
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -qtf "$ICONS" 2>/dev/null || true

say "Desktop entry -> $APPS/nanomixer-config.desktop"
mkdir -p "$APPS"
install -m 0644 "$REPO/resources/nanomixer-config.desktop" "$APPS/nanomixer-config.desktop"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" 2>/dev/null || true

say "systemd unit -> $UNIT_DIR/$UNIT"
mkdir -p "$UNIT_DIR"
if [ -f "$UNIT_DIR/$UNIT" ]; then
  cp -a "$UNIT_DIR/$UNIT" "$UNIT_DIR/$UNIT.bak.$STAMP"
  say "  old unit backed up: $UNIT.bak.$STAMP"
fi
sed "s|@REPO@|$REPO|g" "$REPO/resources/$UNIT" > "$UNIT_DIR/$UNIT"
chmod 0644 "$UNIT_DIR/$UNIT"

if [ ! -f "$CONFIG_DIR/config.toml" ]; then
  say "Creating starter config -> $CONFIG_DIR/config.toml"
  if PYTHONPATH="$REPO" "$PY" - <<'PYEOF' 2>/dev/null
from nanomixer.config import build_default_config, save_config
save_config(build_default_config())
print("ok")
PYEOF
  then :; else warn "  Could not write config (tomli_w missing?) — the GUI creates it on first save."; fi
else
  say "Config already exists — left untouched."
fi

if command -v systemctl >/dev/null 2>&1; then
  say "Reloading systemd + (re)starting service"
  systemctl --user daemon-reload
  systemctl --user enable --now "$UNIT" 2>/dev/null || true
  systemctl --user restart "$UNIT" || warn "Service start failed — see: journalctl --user -u $UNIT -e"
  sleep 1
  systemctl --user --no-pager --lines=0 status "$UNIT" || true
fi

say "Done. Start the GUI:  nanomixer-config   (or from the app launcher)"
say "Undo (old unit):  cp \"$UNIT_DIR/$UNIT.bak.<stamp>\" \"$UNIT_DIR/$UNIT\" && systemctl --user daemon-reload && systemctl --user restart $UNIT"
