#!/usr/bin/env bash
# Installe Hidra pour l'utilisateur courant, sans sudo : menu des applications + commande « hidra ».
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID=io.github.hidra.Hidra
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="$DATA/hidra"
BIN="$HOME/.local/bin"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m  !\033[0m %s\n' "$*"; }

# --- dépendances -------------------------------------------------------------
missing=()
python3 -c 'import gi; gi.require_version("Gtk", "4.0"); from gi.repository import Gtk' 2>/dev/null \
    || missing+=(python3-gobject gtk4)
python3 -c 'import gi; gi.require_version("Adw", "1"); from gi.repository import Adw' 2>/dev/null \
    || missing+=(libadwaita)
python3 -c 'import cairo' 2>/dev/null || missing+=(python3-cairo)
if ((${#missing[@]})); then
    warn "Il manque des paquets. Installe-les puis relance ce script :"
    echo "    sudo dnf install ${missing[*]}"
    exit 1
fi

# --- copie -------------------------------------------------------------------
say "Installation dans $DEST"
rm -rf "$DEST"
mkdir -p "$DEST" "$BIN" "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"
cp -r "$SRC/hidra" "$DEST/"
cp "$SRC/uninstall.sh" "$SRC/data/70-hidra.rules" "$DEST/"
find "$DEST" -name __pycache__ -prune -exec rm -rf {} +

cat > "$BIN/hidra" <<LAUNCHER
#!/bin/sh
PYTHONPATH="$DEST\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m hidra "\$@"
LAUNCHER
chmod 755 "$BIN/hidra"

cp "$SRC/data/$APP_ID.svg" "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
cat > "$DATA/applications/$APP_ID.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Hidra
GenericName=Réglages des périphériques Logitech
Comment=DPI, boutons, éclairage, casque et webcam Logitech
Exec=$BIN/hidra
Icon=$APP_ID
Terminal=false
Categories=Settings;HardwareSettings;
Keywords=logitech;souris;mouse;dpi;casque;headset;webcam;g hub;
StartupWMClass=$APP_ID
DESKTOP

# Prévenir le bureau qu'il y a une nouvelle appli et une nouvelle icône (sinon il faut se reconnecter)
touch "$DATA/icons/hicolor" "$DATA/applications"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" || true
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
# KDE : recharger les icônes dans le panneau et le menu
command -v dbus-send >/dev/null && dbus-send --session --type=signal /KIconLoader org.kde.KIconLoader.iconChanged int32:0 2>/dev/null || true

# --- vérifications facultatives ---------------------------------------------
python3 -c 'import numpy' 2>/dev/null \
    || warn "Facultatif : « sudo dnf install python3-numpy » pour importer des égaliseurs de la communauté."
command -v headsetcontrol >/dev/null || [ -x "$BIN/headsetcontrol" ] \
    || warn "Facultatif : « sudo dnf install headsetcontrol » pour les casques."

logi=0; ok=0
for n in /sys/class/hidraw/hidraw*; do
    grep -qi '^HID_ID=.*:0000046D:' "$n/device/uevent" 2>/dev/null || continue
    logi=1
    [ -w "/dev/$(basename "$n")" ] && ok=1
done
if ((logi && !ok)); then
    warn "Ton compte n'a pas accès aux périphériques Logitech. Une seule fois, lance :"
    echo "    sudo install -m 644 \"$DEST/70-hidra.rules\" /etc/udev/rules.d/ && sudo udevadm control --reload-rules && sudo udevadm trigger"
    echo "    puis débranche et rebranche tes appareils."
fi

say "C'est prêt : cherche « Hidra » dans le menu des applications, ou lance « hidra » dans un terminal."
say "Si Hidra était déjà ouvert, ferme-le et rouvre-le pour qu'il prenne son icône."
