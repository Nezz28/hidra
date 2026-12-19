"""Headsets through the HeadsetControl command-line tool (github.com/Sapd/HeadsetControl)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

# A build in ~/.local/bin is preferred: distribution packages can lag behind on new headsets.
LOCAL_BINARY = Path.home() / ".local" / "bin" / "headsetcontrol"


def binary() -> str | None:
    if LOCAL_BINARY.is_file():
        return str(LOCAL_BINARY)
    return shutil.which("headsetcontrol")


def available() -> bool:
    return binary() is not None


def _run(*args: str) -> subprocess.CompletedProcess:
    # C locale: HeadsetControl reads decimals with a dot
    env = {**os.environ, "LC_ALL": "C"}
    return subprocess.run([binary(), *args], capture_output=True, text=True, timeout=10, env=env)


def query() -> list[dict]:
    """Return HeadsetControl's JSON description of every connected headset."""
    p = _run("-o", "json")
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise RuntimeError((p.stderr or p.stdout).strip() or "réponse illisible de headsetcontrol")
    return [d for d in data.get("devices", []) if d.get("status", "success") in ("success", "partial")]


def capabilities(dev: dict) -> set[str]:
    caps = set()
    for c in dev.get("capabilities_str", []) + dev.get("capabilities", []):
        caps.add(str(c).lower().removeprefix("cap_").replace("_", " "))
    return caps


def battery(dev: dict) -> tuple[str, int | None]:
    b = dev.get("battery") or {}
    status = str(b.get("status", "")).upper()
    level = b.get("level")
    if "CHARGING" in status:
        return "en charge", level if isinstance(level, int) and level >= 0 else None
    if "UNAVAILABLE" in status:
        return "casque éteint ou hors de portée", None
    return "", level if isinstance(level, int) and level >= 0 else None


def sidetone_level(dev: dict) -> int | None:
    st = dev.get("sidetone")
    if isinstance(st, dict) and isinstance(st.get("level"), int):
        return st["level"]
    return None


PRESET_FR = {"default": "Par défaut", "bass boost": "Basses renforcées", "gaming": "Jeu",
             "gaming - fps": "Jeu FPS", "media": "Multimédia", "flat": "Plat"}

# Centre frequencies of the 10-band equalizer (Logitech Centurion headsets)
EQ_FREQS_10 = ["20", "50", "125", "250", "500", "1k", "2,5k", "5k", "10k", "20k"]


def setting(flag: str, value) -> str:
    """Apply one setting; return an error message, or '' on success."""
    p = _run(flag, str(value))
    if p.returncode != 0:
        return (p.stderr or p.stdout).strip() or f"headsetcontrol a échoué ({p.returncode})"
    return ""


# capability name -> (flag, label, kind, extra)
CONTROLS = [
    ("sidetone", "-s", "Retour micro (sidetone)", "range", (0, 128)),
    ("lights", "-l", "Éclairage", "switch", None),
    ("inactive time", "-i", "Mise en veille après (minutes, 0 = jamais)", "range", (0, 90)),
    ("voice prompts", "-v", "Annonces vocales", "switch", None),
    ("microphone mute led brightness", "--microphone-mute-led-brightness", "Voyant de micro coupé", "switch", None),
]
