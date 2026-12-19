"""Logitech keyboards over HID++ 2.0.

Only settings that are simple and safe to change are driven here, and only when the keyboard
declares the feature: battery (read only), backlight brightness, F1-F12 / media keys, keys turned
off (Windows key, Caps Lock…), and which onboard profile (M1, M2, M3…) is active.

Lighting effects, per-key colours and G-key programming are not driven yet: done wrong they can
leave the lighting in a strange state or keep the keyboard from going to sleep. The device report
(`report()`) lists everything the keyboard declares, so support can be added from a real one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .hidpp import HidppDevice, HidppError
from .report import device_report

F_FIRMWARE = 0x0003
F_BATTERY = 0x1000
F_UNIFIED_BATTERY = 0x1004
F_FN_INVERSION = 0x40A0
F_NEW_FN_INVERSION = 0x40A2
F_DISABLE_KEYS = 0x4521
F_BRIGHTNESS = 0x8040
F_ONBOARD = 0x8100

MODE_ONBOARD = 1


# keys that 0x4521 can turn off, bit -> label
DISABLE_KEYS = [(0x10, "Touche Windows", "La touche Windows (Super) ne fait plus rien : plus de menu qui "
                 "s'ouvre en pleine partie."),
                (0x01, "Verr. Maj", "Plus de majuscules bloquées par erreur."),
                (0x08, "Inser", "La touche Inser ne fait plus rien."),
                (0x02, "Verr. Num", "Le verrouillage du pavé numérique ne change plus."),
                (0x04, "Arrêt défil", "La touche Arrêt défil ne fait plus rien.")]

UNIFIED_STATUS = {0: "sur batterie", 1: "en charge", 2: "en charge lente", 3: "chargé", 4: "erreur de charge"}
BATTERY_STATUS = {0: "sur batterie", 1: "en charge", 2: "presque chargé", 3: "chargé", 4: "en charge lente",
                  5: "batterie invalide", 6: "trop chaud ou trop froid"}
UNIFIED_LEVELS = {8: 100, 4: 60, 2: 20, 1: 5}


@dataclass
class Battery:
    percent: int | None
    status: str


@dataclass
class Brightness:
    minimum: int
    maximum: int
    steps: int
    has_switch: bool


@dataclass
class Keyboard:
    dev: HidppDevice
    product_id: int
    name: str
    connection: str  # "câble USB" or "sans fil (récepteur)"
    device_type: int | None = None
    features: list[tuple[int, int, int]] = field(default_factory=list)
    brightness: Brightness | None = None
    disable_mask: int = 0
    profile_sectors: list[int] = field(default_factory=list)  # M1, M2… in order
    errors: list[str] = field(default_factory=list)

    def has(self, feature: int) -> bool:
        return any(f == feature for f, _i, _v in self.features)

    def probe(self):
        """Read what the keyboard can do. Reads only: nothing is changed on the keyboard."""
        try:
            self.features = self.dev.features()
        except HidppError as e:
            self.errors.append(f"liste des fonctions : {e}")
        self.device_type = self.dev.device_type()
        if self.has(F_BRIGHTNESS):
            try:
                r = self.dev.request(F_BRIGHTNESS, 0)
                maximum = int.from_bytes(r[0:2], "big")
                minimum = int.from_bytes(r[4:6], "big")
                if maximum > minimum:
                    self.brightness = Brightness(minimum, maximum, r[2] & 0x0F, bool(r[3] & 0x04))
            except HidppError as e:
                self.errors.append(f"luminosité : {e}")
        if self.has(F_DISABLE_KEYS):
            try:
                self.disable_mask = self.dev.request(F_DISABLE_KEYS, 0)[0]
            except HidppError as e:
                self.errors.append(f"touches désactivables : {e}")
        if self.has(F_ONBOARD):
            try:
                self.profile_sectors = self._read_profile_directory()
            except HidppError as e:
                self.errors.append(f"profils : {e}")

    def _chunk(self, sector: int, offset: int) -> bytes:
        return self.dev.request(F_ONBOARD, 5, bytes([sector >> 8, sector & 0xFF, offset >> 8, offset & 0xFF]))[:16]

    def _read_profile_directory(self) -> list[int]:
        info = self.dev.request(F_ONBOARD, 0)
        count, size = info[3], int.from_bytes(info[7:9], "big")
        if not count or size < 32:
            return []
        directory = self._chunk(0, 0) + self._chunk(0, 16)
        if directory[:4] in (b"\0\0\0\0", b"\xff\xff\xff\xff"):  # never written: factory profiles
            directory = self._chunk(0x0100, 0) + self._chunk(0x0100, 16)
        sectors = []
        for i in range(0, len(directory) - 3, 4):
            sector = (directory[i] << 8) | directory[i + 1]
            if sector in (0xFFFF, 0) or len(sectors) == count:
                break
            sectors.append(sector)
        return sectors

    @property
    def profile_count(self) -> int:
        return len(self.profile_sectors)

    # ---------------------------------------------------------------- battery
    def battery(self) -> Battery | None:
        if self.has(F_UNIFIED_BATTERY):
            r = self.dev.request(F_UNIFIED_BATTERY, 1)
            percent = r[0] or UNIFIED_LEVELS.get(r[1])
            return Battery(percent, UNIFIED_STATUS.get(r[2], ""))
        if self.has(F_BATTERY):
            r = self.dev.request(F_BATTERY, 0)
            return Battery(r[0] or None, BATTERY_STATUS.get(r[2], ""))
        return None

    # ------------------------------------------------------------- brightness
    def get_brightness(self) -> int:
        return int.from_bytes(self.dev.request(F_BRIGHTNESS, 1)[0:2], "big")

    def set_brightness(self, value: int):
        b = self.brightness
        value = max(b.minimum, min(b.maximum, int(value)))
        self.dev.request(F_BRIGHTNESS, 2, value.to_bytes(2, "big"))

    def get_light_on(self) -> bool:
        return bool(self.dev.request(F_BRIGHTNESS, 3)[0] & 1)

    def set_light_on(self, on: bool):
        self.dev.request(F_BRIGHTNESS, 4, bytes([1 if on else 0]))

    # ---------------------------------------------------------- F1-F12 keys
    @property
    def fn_feature(self) -> int | None:
        for f in (F_NEW_FN_INVERSION, F_FN_INVERSION):
            if self.has(f):
                return f
        return None

    def get_fn_inverted(self) -> bool:
        """True: F1-F12 do their media function, Fn + F1 gives F1."""
        return bool(self.dev.request(self.fn_feature, 0)[0] & 1)

    def set_fn_inverted(self, inverted: bool):
        self.dev.request(self.fn_feature, 1, bytes([1 if inverted else 0]))

    # ----------------------------------------------------------- game mode
    def get_disabled_keys(self) -> int:
        return self.dev.request(F_DISABLE_KEYS, 1)[0]

    def set_disabled_keys(self, mask: int):
        self.dev.request(F_DISABLE_KEYS, 2, bytes([mask & self.disable_mask]))

    # ------------------------------------------------------------- profiles
    def get_mode(self) -> int:
        return self.dev.request(F_ONBOARD, 2)[0]

    def set_onboard_mode(self):
        """Back to the keyboard's own profiles (its normal state when no software drives it)."""
        self.dev.request(F_ONBOARD, 1, bytes([MODE_ONBOARD]))

    def get_current_profile(self) -> int | None:
        """1 for M1, 2 for M2…, None if the active profile is not one of the listed ones."""
        r = self.dev.request(F_ONBOARD, 4)
        sector = (r[0] << 8) | r[1]
        return self.profile_sectors.index(sector) + 1 if sector in self.profile_sectors else None

    def set_current_profile(self, n: int):
        if not 1 <= n <= self.profile_count:
            raise HidppError(f"profil {n} inexistant")
        sector = self.profile_sectors[n - 1]
        self.dev.request(F_ONBOARD, 3, bytes([sector >> 8, sector & 0xFF]))

    # --------------------------------------------------------------- report
    def report(self, app_version: str = "") -> str:
        """Plain-text description of the keyboard, to send to the developer. Reads only."""
        extra = [f"Secteurs des profils : {[f'{x:04X}' for x in self.profile_sectors]}"]
        if self.errors:
            extra += ["Erreurs pendant la détection :"] + [f"  {e}" for e in self.errors]
        return device_report(self.dev, "clavier", self.name, self.product_id, self.connection, app_version, extra)
