#!/usr/bin/env bash
# Construit dist/Hidra.tar.gz et publie la version de hidra/__init__.py sur GitHub (gh doit être connecté).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
VER=$(python3 -c 'import re;print(re.search(r"__version__ = \"(.+?)\"", open("hidra/__init__.py").read())[1])')
if gh release view "v$VER" >/dev/null 2>&1; then
    echo "La version v$VER existe déjà : augmente __version__ dans hidra/__init__.py." >&2
    exit 1
fi
if [ -n "$(git status --porcelain)" ]; then
    echo "Il reste des modifications non enregistrées dans git : fais un commit d'abord." >&2
    exit 1
fi
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/Hidra" dist
cp -r hidra data README.md LICENSE install.sh uninstall.sh "$TMP/Hidra/"
find "$TMP" -name __pycache__ -prune -exec rm -rf {} +
tar -C "$TMP" -czf dist/Hidra.tar.gz Hidra
git push origin HEAD
gh release create "v$VER" dist/Hidra.tar.gz --title "Hidra $VER" --notes "${1:-Hidra $VER}"
echo "Version v$VER publiée."
