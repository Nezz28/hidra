"""Updates from the project's GitHub releases.

Hidra installed with install.sh lives in ~/.local/share/hidra. When a newer release is published
on GitHub, the app downloads its Hidra.tar.gz and runs the install.sh inside it, exactly like a
manual install. Hidra run from a source checkout never updates itself.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__

REPO = "Nezz28/hidra"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "Hidra.tar.gz"
UA = {"User-Agent": "Hidra-updater", "Accept": "application/vnd.github+json"}

DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
INSTALL_DIR = DATA / "hidra"
LAUNCHER = Path.home() / ".local/bin/hidra"


@dataclass
class Release:
    version: str
    url: str
    notes: str


def _parse(v: str) -> tuple[int, ...]:
    out = []
    for part in v.lstrip("vV").split("."):
        digits = "".join(c for c in part if c.isdigit())
        out.append(int(digits or 0))
    return tuple(out)


def is_installed_copy() -> bool:
    """True when this Hidra is the copy install.sh made (the only one that may update itself)."""
    here = Path(__file__).resolve().parent.parent
    return here == INSTALL_DIR.resolve()


def check() -> Release | None:
    """The latest release if it is newer than this Hidra, else None."""
    with urllib.request.urlopen(urllib.request.Request(API, headers=UA), timeout=10) as r:
        data = json.load(r)
    version = str(data.get("tag_name", "")).lstrip("vV")
    if not version or _parse(version) <= _parse(__version__):
        return None
    prefix = f"https://github.com/{REPO}/releases/download/"
    url = next((a["browser_download_url"] for a in data.get("assets", [])
                if a.get("name") == ASSET and str(a.get("browser_download_url", "")).startswith(prefix)), None)
    if url is None:
        return None
    return Release(version, url, (data.get("body") or "").strip())


def install(release: Release) -> str:
    """Download the release and run its installer. Returns the installer's output."""
    tmp = Path(tempfile.mkdtemp(prefix="hidra-update-"))
    try:
        archive = tmp / ASSET
        with urllib.request.urlopen(urllib.request.Request(release.url, headers={"User-Agent": UA["User-Agent"]}),
                                    timeout=60) as r, open(archive, "wb") as f:
            shutil.copyfileobj(r, f)
        out = tmp / "x"
        with tarfile.open(archive) as t:
            t.extractall(out, filter="data")
        script = out / "Hidra" / "install.sh"
        if not script.is_file():
            raise RuntimeError("archive de mise à jour invalide")
        p = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise RuntimeError((p.stdout + p.stderr).strip().splitlines()[-1] if (p.stdout + p.stderr).strip()
                               else f"installation échouée ({p.returncode})")
        return p.stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def restart():
    """Replace this process with the freshly installed Hidra."""
    if LAUNCHER.exists():
        os.execv(str(LAUNCHER), [str(LAUNCHER)])
    os.execv(sys.executable, [sys.executable, "-m", "hidra"])
