"""Logitech gaming mice over HID++ 2.0: DPI, report rate, onboard profiles.

Onboard profile sectors are edited in place: only the bytes for the fields we
change are touched, everything else (macros, unknown fields) is preserved, and
the CRC is recomputed before writing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .hidpp import HidppDevice, HidppError, crc16

F_COLOR_LED = 0x8070
F_DPI = 0x2201
F_REPORT_RATE = 0x8060
F_ONBOARD = 0x8100

MODE_ONBOARD = 1
MODE_HOST = 2

# ---------------------------------------------------------------- actions

FUNCTIONS = {
    0x00: "Aucune action",
    0x01: "Défilement vers la gauche",
    0x02: "Défilement vers la droite",
    0x03: "Augmenter les DPI",
    0x04: "Diminuer les DPI",
    0x05: "Niveau de DPI suivant (en boucle)",
    0x06: "Revenir au DPI de démarrage",
    0x07: "Mode sniper (tant que maintenu)",
    0x08: "Profil suivant",
    0x09: "Profil précédent",
    0x0A: "Profil suivant (en boucle)",
    0x0B: "G-Shift (fonctions secondaires)",
    0x0C: "Afficher la batterie",
}

MOUSE_BUTTONS = {
    0x0001: "Clic gauche",
    0x0002: "Clic droit",
    0x0004: "Clic molette",
    0x0008: "Page précédente",
    0x0010: "Page suivante",
}

CONSUMER = {
    0x00E9: "Volume +",
    0x00EA: "Volume −",
    0x00E2: "Muet",
    0x00CD: "Lecture / Pause",
    0x00B5: "Piste suivante",
    0x00B6: "Piste précédente",
    0x00B7: "Stop",
    0x0192: "Calculatrice",
    0x0223: "Navigateur : accueil",
    0x0224: "Navigateur : précédent",
    0x0225: "Navigateur : suivant",
}

MODIFIERS = [(0x01, "Ctrl"), (0x02, "Maj"), (0x04, "Alt"), (0x08, "Super"),
             (0x10, "Ctrl D"), (0x20, "Maj D"), (0x40, "AltGr"), (0x80, "Super D")]


@dataclass(frozen=True)
class Action:
    """One 4-byte button slot of an onboard profile."""

    raw: bytes

    @property
    def kind(self) -> str:
        b0 = self.raw[0]
        if self.raw == b"\xff\xff\xff\xff":
            return "unused"
        if b0 == 0x80:
            return {0x00: "none", 0x01: "mouse", 0x02: "key", 0x03: "consumer"}.get(self.raw[1], "other")
        if b0 == 0x90:
            return "function"
        if b0 >> 4 in (0, 1, 2):
            return "macro"
        return "other"

    @property
    def value(self) -> int:
        k = self.kind
        if k in ("mouse", "consumer"):
            return (self.raw[2] << 8) | self.raw[3]
        if k == "key":
            return self.raw[3]
        if k == "function":
            return self.raw[1]
        return 0

    @property
    def modifiers(self) -> int:
        return self.raw[2] if self.kind == "key" else 0

    @staticmethod
    def mouse(mask: int) -> Action:
        return Action(bytes([0x80, 0x01, mask >> 8, mask & 0xFF]))

    @staticmethod
    def function(code: int) -> Action:
        return Action(bytes([0x90, code, 0xFF, 0x00]))

    @staticmethod
    def consumer(code: int) -> Action:
        return Action(bytes([0x80, 0x03, code >> 8, code & 0xFF]))

    @staticmethod
    def key(hid_usage: int, modifiers: int = 0) -> Action:
        return Action(bytes([0x80, 0x02, modifiers, hid_usage]))

    @staticmethod
    def disabled() -> Action:
        return Action(b"\x80\x00\xff\xff")


# The choices offered in the button menus, in display order.
PRESET_ACTIONS: list[tuple[str, Action]] = (
    [(label, Action.mouse(mask)) for mask, label in MOUSE_BUTTONS.items()]
    + [(FUNCTIONS[c], Action.function(c)) for c in (1, 2, 3, 4, 5, 6, 7, 8, 9, 0x0A, 0x0B)]
    + [(label, Action.consumer(code)) for code, label in CONSUMER.items()]
    + [("Bouton désactivé", Action.disabled())]
)


def same_action(a: Action, b: Action) -> bool:
    if a.kind != b.kind:
        return False
    if a.kind == "function":
        return a.value == b.value  # bytes 2-3 vary (0xff00 / 0xffff)
    if a.kind == "none":
        return True
    return a.raw == b.raw


def describe(action: Action, key_label=None) -> str:
    k = action.kind
    if k == "mouse":
        return MOUSE_BUTTONS.get(action.value, f"Bouton souris 0x{action.value:04X}")
    if k == "function":
        return FUNCTIONS.get(action.value, f"Fonction 0x{action.value:02X}")
    if k == "consumer":
        return CONSUMER.get(action.value, f"Multimédia 0x{action.value:04X}")
    if k == "key":
        mods = [n for bit, n in MODIFIERS if action.modifiers & bit]
        key = key_label(action.value) if key_label else f"0x{action.value:02X}"
        return "+".join(mods + [key])
    if k == "none":
        return "Bouton désactivé"
    if k == "macro":
        return "Macro (conservée)"
    if k == "unused":
        return "Non utilisé"
    return f"Autre ({action.raw.hex()})"


# ---------------------------------------------------------------- lighting

EFFECT_OFF = 0x00
EFFECT_STATIC = 0x01
EFFECT_CYCLE = 0x03
EFFECT_BREATHE = 0x0A

EFFECTS = [(EFFECT_OFF, "Éteint"), (EFFECT_STATIC, "Couleur fixe"),
           (EFFECT_BREATHE, "Respiration"), (EFFECT_CYCLE, "Cycle de couleurs")]


@dataclass
class LedEffect:
    """11-byte LED slot of an onboard profile."""

    raw: bytearray

    @property
    def effect(self) -> int:
        return self.raw[0]

    @property
    def known(self) -> bool:
        return self.effect in (EFFECT_OFF, EFFECT_STATIC, EFFECT_CYCLE, EFFECT_BREATHE)

    @property
    def color(self) -> tuple[int, int, int]:
        if self.effect in (EFFECT_STATIC, EFFECT_BREATHE):
            return self.raw[1], self.raw[2], self.raw[3]
        return 0, 0xDC, 0xFF

    @property
    def period(self) -> int:  # milliseconds
        if self.effect == EFFECT_CYCLE:
            return (self.raw[6] << 8) | self.raw[7]
        if self.effect == EFFECT_BREATHE:
            return (self.raw[4] << 8) | self.raw[5]
        return 5000

    @property
    def intensity(self) -> int:  # 1..100, 0 on the wire means 100
        v = {EFFECT_CYCLE: self.raw[8], EFFECT_BREATHE: self.raw[7]}.get(self.effect, 100)
        return v or 100

    @staticmethod
    def build(effect: int, color=(255, 255, 255), period=5000, intensity=100) -> LedEffect:
        b = bytearray(11)
        b[0] = effect
        r, g, bl = color
        period = max(100, min(0xFFFF, int(period)))
        intensity = max(1, min(100, int(intensity)))
        if effect == EFFECT_STATIC:
            b[1:4] = bytes([r, g, bl])
        elif effect == EFFECT_BREATHE:
            b[1:4] = bytes([r, g, bl])
            b[4:6] = period.to_bytes(2, "big")
            b[7] = intensity
        elif effect == EFFECT_CYCLE:
            b[6:8] = period.to_bytes(2, "big")
            b[8] = intensity
        return LedEffect(b)


# ---------------------------------------------------------------- profiles

RATE_MS_TO_HZ = {1: 1000, 2: 500, 4: 250, 8: 125}

OFF_NAME = 160
OFF_LEDS = 208


class Profile:
    """One onboard profile, backed by its raw sector bytes."""

    def __init__(self, sector: int, enabled: bool, data: bytes, buttons: int):
        self.sector = sector
        self.enabled = enabled
        self.raw = bytearray(data)
        self.button_count = buttons
        self.original = bytes(data)

    @property
    def crc_ok(self) -> bool:
        n = len(self.raw)
        return crc16(self.raw[: n - 2]) == int.from_bytes(self.raw[n - 2 :], "big")

    @property
    def dirty(self) -> bool:
        return bytes(self.raw[:-2]) != self.original[:-2]

    def revert(self):
        self.raw = bytearray(self.original)

    # report rate (ms)
    @property
    def report_rate(self) -> int:
        return self.raw[0]

    @report_rate.setter
    def report_rate(self, ms: int):
        self.raw[0] = ms

    # DPI levels: up to 5, 0 = unused
    @property
    def dpis(self) -> list[int]:
        return [int.from_bytes(self.raw[3 + 2 * i : 5 + 2 * i], "little") for i in range(5)]

    def set_dpi(self, i: int, value: int):
        self.raw[3 + 2 * i : 5 + 2 * i] = int(value).to_bytes(2, "little")

    @property
    def default_dpi_index(self) -> int:
        return self.raw[1]

    @default_dpi_index.setter
    def default_dpi_index(self, i: int):
        self.raw[1] = i

    @property
    def shift_dpi_index(self) -> int:
        return self.raw[2]

    @shift_dpi_index.setter
    def shift_dpi_index(self, i: int):
        self.raw[2] = i

    @property
    def name(self) -> str:
        b = bytes(self.raw[OFF_NAME : OFF_NAME + 48])
        if b == b"\xff" * 48:
            return ""
        return b.decode("utf-16le", "replace").split("\x00")[0].rstrip("￿")

    @name.setter
    def name(self, s: str):
        if not s:
            b = b"\xff" * 48
        else:
            b = s[:23].encode("utf-16le").ljust(48, b"\0")[:48]
        self.raw[OFF_NAME : OFF_NAME + 48] = b

    def button(self, i: int) -> Action:
        return Action(bytes(self.raw[32 + 4 * i : 36 + 4 * i]))

    def set_button(self, i: int, action: Action):
        self.raw[32 + 4 * i : 36 + 4 * i] = action.raw

    def led(self, zone: int) -> LedEffect:
        o = OFF_LEDS + 11 * zone
        return LedEffect(bytearray(self.raw[o : o + 11]))

    def set_led(self, zone: int, led: LedEffect):
        o = OFF_LEDS + 11 * zone
        self.raw[o : o + 11] = led.raw

    def to_bytes(self) -> bytes:
        n = len(self.raw)
        self.raw[n - 2 :] = crc16(self.raw[: n - 2]).to_bytes(2, "big")
        return bytes(self.raw)


@dataclass
class OnboardInfo:
    profile_count: int
    button_count: int
    sector_count: int
    sector_size: int


# ---------------------------------------------------------------- device

class Mouse:
    def __init__(self, path: str, product_id: int, index: int = 0xFF):
        self.dev = HidppDevice(path, index)
        self.product_id = product_id
        self.name = ""
        self.dpi_values: list[int] = []
        self.dpi_min = 100
        self.dpi_max = 25600
        self.dpi_step = 50
        self.rates_ms: list[int] = []
        self.onboard: OnboardInfo | None = None
        self.led_zones: list[str] = []
        self._led_fx: dict[int, dict[int, int]] = {}  # zone -> {effect id: effect index}

    def probe(self) -> bool:
        try:
            major, _ = self.dev.protocol_version()
        except HidppError:
            return False
        if major < 2:
            return False
        self.name = self.dev.name()
        if self.dev.has(F_DPI):
            self._read_dpi_list()
        if self.dev.has(F_REPORT_RATE):
            mask = self.dev.request(F_REPORT_RATE, 0)[0]
            self.rates_ms = [i + 1 for i in range(8) if mask & (1 << i) and (i + 1) in RATE_MS_TO_HZ]
        if self.dev.has(F_ONBOARD):
            r = self.dev.request(F_ONBOARD, 0)
            if r[0] == 0x01 and r[1] <= 0x05:  # memory model / profile format we understand
                self.onboard = OnboardInfo(r[3], r[5], r[6], int.from_bytes(r[7:9], "big"))
        if self.dev.has(F_COLOR_LED):
            names = {1: "Principale", 2: "Logo"}
            count = self.dev.request(F_COLOR_LED, 0)[0]
            for z in range(min(count, 4)):
                try:
                    loc = int.from_bytes(self.dev.request(F_COLOR_LED, 1, bytes([z]))[1:3], "big")
                except HidppError:
                    loc = 0
                self.led_zones.append(names.get(loc, f"Zone {z + 1}"))
        return True

    # ------------------------------------------------------------ live lighting
    # COLOR_LED_EFFECTS shows an effect right away, without touching the onboard profiles.
    # It only works while "software control" of the LEDs is on (Solaar calls it "LED Control").
    def _led_effects(self, zone: int) -> dict[int, int]:
        if zone not in self._led_fx:
            count = self.dev.request(F_COLOR_LED, 1, bytes([zone, 0xFF, 0]))[3]
            fx = {}
            for e in range(count):
                r = self.dev.request(F_COLOR_LED, 2, bytes([zone, e, 0]))
                fx[int.from_bytes(r[2:4], "big")] = e
            self._led_fx[zone] = fx
        return self._led_fx[zone]

    def get_led_control(self) -> bool:
        """True when the LEDs follow software commands, False when they follow the onboard profile."""
        return bool(self.dev.request(F_COLOR_LED, 7)[0] & 1)

    def set_led_control(self, software: bool):
        self.dev.request(F_COLOR_LED, 8, bytes([1 if software else 0]))

    def read_live_led(self, zone: int) -> LedEffect | None:
        r = self.dev.request(F_COLOR_LED, 0x0E, bytes([zone]))
        ids = {i: eid for eid, i in self._led_effects(zone).items()}
        if r[0] != zone or r[1] not in ids:
            return None
        return LedEffect(bytearray([ids[r[1]]]) + bytearray(r[2:12]))

    def set_live_led(self, zone: int, led: LedEffect):
        index = self._led_effects(zone).get(led.effect)
        if index is None:
            raise HidppError("effet non pris en charge par cette zone")
        self.dev.request(F_COLOR_LED, 3, bytes([zone, index]) + bytes(led.raw[1:11]))

    def _read_dpi_list(self):
        r = self.dev.request(F_DPI, 1, b"\0")[1:]
        values, i = [], 0
        while i + 1 < len(r):
            v = (r[i] << 8) | r[i + 1]
            if v == 0:
                break
            if v >> 13 == 0b111:  # range step marker
                self.dpi_step = v & 0x1FFF
            else:
                values.append(v)
            i += 2
        if values:
            self.dpi_min, self.dpi_max = min(values), max(values)
        self.dpi_values = values

    # live settings
    def get_dpi(self) -> int:
        r = self.dev.request(F_DPI, 2, b"\0")
        return (r[1] << 8) | r[2]

    def set_dpi(self, dpi: int):
        self.dev.request(F_DPI, 3, bytes([0, dpi >> 8, dpi & 0xFF]))

    def get_rate(self) -> int:
        return self.dev.request(F_REPORT_RATE, 1)[0]

    def set_rate(self, ms: int):
        self.dev.request(F_REPORT_RATE, 2, bytes([ms]))

    # onboard profiles
    def get_mode(self) -> int:
        return self.dev.request(F_ONBOARD, 2)[0]

    def set_mode(self, mode: int):
        self.dev.request(F_ONBOARD, 1, bytes([mode]))

    def get_current_profile(self) -> int:
        r = self.dev.request(F_ONBOARD, 4)
        return (r[0] << 8) | r[1]

    def set_current_profile(self, sector: int):
        self.dev.request(F_ONBOARD, 3, bytes([sector >> 8, sector & 0xFF]))

    def read_sector(self, sector: int) -> bytes:
        size = self.onboard.sector_size
        out = b""
        off = 0
        while off + 16 <= size:
            out += self.dev.request(F_ONBOARD, 5, bytes([sector >> 8, sector & 0xFF, off >> 8, off & 0xFF]))[:16]
            off += 16
        if off < size:  # last partial chunk must be read ending at the sector boundary
            last = size - 16
            chunk = self.dev.request(F_ONBOARD, 5, bytes([sector >> 8, sector & 0xFF, last >> 8, last & 0xFF]))[:16]
            out += chunk[off - last :]
        return out

    def write_sector(self, sector: int, data: bytes):
        if sector == 0 or sector >= self.onboard.sector_count:
            raise HidppError(f"secteur {sector} non inscriptible")
        if len(data) != self.onboard.sector_size or crc16(data[:-2]) != int.from_bytes(data[-2:], "big"):
            raise HidppError("données de profil invalides")
        n = len(data)
        self.dev.request(F_ONBOARD, 6, bytes([sector >> 8, sector & 0xFF, 0, 0, n >> 8, n & 0xFF]))
        for off in range(0, n, 16):
            self.dev.request(F_ONBOARD, 7, data[off : off + 16].ljust(16, b"\xff"))
        self.dev.request(F_ONBOARD, 8)
        if self.read_sector(sector) != data:
            raise HidppError("la vérification après écriture a échoué")

    def read_profiles(self) -> list[Profile]:
        directory = self.read_sector(0x0000)
        rom = directory[:4] in (b"\0\0\0\0", b"\xff\xff\xff\xff")
        if rom:  # never written: the mouse runs its factory profiles
            directory = self.read_sector(0x0100)
        profiles = []
        for i in range(0, len(directory) - 4, 4):
            sector = (directory[i] << 8) | directory[i + 1]
            if sector == 0xFFFF:
                break
            data = self.read_sector(sector)
            profiles.append(Profile(sector, bool(directory[i + 2]), data, self.onboard.button_count))
        return profiles

    def read_rom_profile(self, n: int = 1) -> Profile | None:
        try:
            return Profile(0x0100 + n, True, self.read_sector(0x0100 + n), self.onboard.button_count)
        except HidppError:
            return None

    def save_profile(self, profile: Profile):
        if profile.sector >= 0x0100:
            raise HidppError("les profils d'usine sont en lecture seule")
        data = profile.to_bytes()
        self.write_sector(profile.sector, data)
        profile.original = data
        if self.get_mode() == MODE_ONBOARD and self.get_current_profile() == profile.sector:
            self.set_current_profile(profile.sector)  # reload it
