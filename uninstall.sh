#!/usr/bin/env bash
# Désinstalle Hidra. Tes réglages (~/.config/hidra) sont gardés : supprime ce dossier toi-même si tu veux.
set -euo pipefail
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_ID=io.github.hidra.Hidra
rm -rf "$DATA/hidra"
rm -f "$HOME/.local/bin/hidra" "$DATA/applications/$APP_ID.desktop" "$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" || true
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
echo "Hidra est désinstallé."
if [ -f /etc/udev/rules.d/70-hidra.rules ]; then
    echo "La règle d'accès reste en place ; pour la retirer : sudo rm /etc/udev/rules.d/70-hidra.rules"
fi
