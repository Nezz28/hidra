"""Plain-text device report, to send to the developer when a device is not (fully) supported. Reads only."""

from __future__ import annotations

import platform

from .feature_names import FEATURE_NAMES
from .hidpp import HidppDevice, HidppError

DEVICE_TYPES = {0: "clavier", 1: "télécommande", 2: "pavé numérique", 3: "souris", 4: "pavé tactile",
                5: "trackball", 6: "présentateur", 7: "récepteur", 8: "casque", 9: "webcam"}

# (title, feature, function, parameters): every one is a "get" function, never a "set"
PROBES = [
    ("Batterie (1000)", 0x1000, 0, b""),
    ("Batterie unifiée (1004) infos", 0x1004, 0, b""),
    ("Batterie unifiée (1004) état", 0x1004, 1, b""),
    ("Luminosité (8040) infos", 0x8040, 0, b""),
    ("Luminosité (8040) valeur", 0x8040, 1, b""),
    ("Luminosité (8040) allumé", 0x8040, 3, b""),
    ("Touches Fn (40A0)", 0x40A0, 0, b""),
    ("Touches Fn (40A2)", 0x40A2, 0, b""),
    ("Touches désactivables (4521) possibles", 0x4521, 0, b""),
    ("Touches désactivables (4521) actuelles", 0x4521, 1, b""),
    ("Profils (8100) infos", 0x8100, 0, b""),
    ("Profils (8100) mode", 0x8100, 2, b""),
    ("Profils (8100) actif", 0x8100, 4, b""),
    ("Profils (8100) répertoire", 0x8100, 5, b"\0\0\0\0"),
    ("Effets RGB (8071) infos", 0x8071, 0, b"\xff\xff\x00"),
    ("Effets RGB (8071) zone 0", 0x8071, 0, b"\x00\xff\x00"),
    ("Effets RGB (8071) zone 1", 0x8071, 0, b"\x01\xff\x00"),
    ("Effets RGB (8071) contrôle", 0x8071, 5, b"\x00"),
    ("Gestion des profils (8101) infos", 0x8101, 0, b""),
    ("Désactivation de touches (4523) infos", 0x4523, 0, b""),
    ("Touches G (8010) nombre", 0x8010, 0, b""),
    ("Touches M (8020) nombre", 0x8020, 0, b""),
    ("Fréquence étendue (8061) infos", 0x8061, 0, b""),
    ("Fréquence (8060) infos", 0x8060, 0, b""),
    ("Touches par usage (4522) infos", 0x4522, 0, b""),
    ("DPI (2201) capteurs", 0x2201, 0, b""),
    ("DPI (2201) liste", 0x2201, 1, b"\0"),
    ("DPI (2201) actuel", 0x2201, 2, b"\0"),
    ("DPI étendu (2202) capteurs", 0x2202, 0, b""),
    ("DPI étendu (2202) capteur 0", 0x2202, 1, b"\0"),
    ("Éclairage (8070) infos", 0x8070, 0, b""),
    ("Fréquence étendue (8061) actuelle", 0x8061, 1, b""),
    ("Fréquence (8060) actuelle", 0x8060, 1, b""),
    ("Boutons (1B04) nombre", 0x1B04, 0, b""),
]


def _rgb_summary(dev) -> list[str]:
    """Every effect of every lighting zone, raw and by name (reads only)."""
    from .lighting import EFFECTS  # imported here: lighting needs GLib
    out = ["Effets d'éclairage par zone :"]
    try:
        zones = dev.request(0x8071, 0, b"\xff\xff\x00")[2]
    except HidppError as e:
        return out + [f"  {e}"]
    for z in range(min(zones, 8)):
        try:
            info = dev.request(0x8071, 0, bytes([z, 0xFF, 0]))
        except HidppError as e:
            out.append(f"  zone {z} : {e}")
            continue
        location, count = int.from_bytes(info[2:4], "big"), info[4]
        out.append(f"  zone {z} (emplacement {location}, {count} effets) :")
        for e in range(min(count, 32)):
            try:
                r = dev.request(0x8071, 0, bytes([z, e, 0]))
            except HidppError as err:
                out.append(f"    effet {e} : {err}")
                continue
            eid = int.from_bytes(r[2:4], "big")
            name = EFFECTS.get(eid, ("inconnu de Hidra",))[0]
            out.append(f"    effet {e} : {eid:#04x} {name} · {r[:10].hex(' ')}")
    return out


def device_report(dev: HidppDevice, kind: str, name: str, product_id: int, connection: str,
                  app_version: str = "", extra: list[str] | None = None) -> str:
    lines = [f"Rapport Hidra — {kind}", ""]
    lines.append(f"Nom : {name}")
    lines.append(f"Identifiant produit : {product_id:04X}")
    lines.append(f"Connexion : {connection} (emplacement {dev.index:02X})")
    dt = dev.device_type()
    lines.append(f"Type déclaré : {DEVICE_TYPES.get(dt, '?')} ({dt})")
    try:
        major, minor = dev.protocol_version(timeout=3.0)
        lines.append(f"Protocole HID++ : {major}.{minor}")
    except HidppError as e:
        lines.append(f"Protocole HID++ : {e}")
    try:
        features = dev.features()
    except HidppError as e:
        features = []
        lines.append(f"Liste des fonctions : {e}")
    declared = {f for f, _i, _v in features}
    if 0x0003 in declared:
        try:
            count = dev.request(0x0003, 0)[0]
            for i in range(min(count, 6)):
                r = dev.request(0x0003, 1, bytes([i]))
                lines.append(f"Micrologiciel {i} : {r[:12].hex(' ')}")
        except HidppError as e:
            lines.append(f"Micrologiciel : {e}")
    lines.append("")
    lines.append(f"Fonctions déclarées ({len(features)}) :")
    for fid, idx, ver in features:
        lines.append(f"  {fid:04X}  v{ver}  #{idx:<3d} {FEATURE_NAMES.get(fid, '?')}")
    lines.append("")
    lines.append("Lectures (aucune écriture) :")
    for title, feature, func, params in PROBES:
        if feature not in declared:
            continue
        try:
            lines.append(f"  {title} : {dev.request(feature, func, params).hex(' ')}")
        except HidppError as e:
            lines.append(f"  {title} : {e}")
    if 0x8071 in declared:
        lines += [""] + _rgb_summary(dev)
    ids = sorted(getattr(dev, "input_report_ids", ()))
    lines += ["", "Types de messages de frappe reçus (numéros seulement, jamais les touches) : "
              + (" ".join(f"{i:02x}" for i in ids) if ids else "aucun pour l'instant")]
    if extra:
        lines.append("")
        lines += extra
    lines.append("")
    lines.append(f"Système : {platform.system()} {platform.release()}, Python {platform.python_version()}"
                 + (f", Hidra {app_version}" if app_version else ""))
    return "\n".join(lines)
