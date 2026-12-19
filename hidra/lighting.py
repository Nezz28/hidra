"""Lighting kept by Hidra on keyboards and mice (HID++ RGB_EFFECTS, 0x8071), with its idle dimming and sleep.

To show an effect of its own choosing, the host takes "software control" of the lighting. The
keyboard then stops managing its lighting power by itself: it only tells the host when the user
stops typing (idle) and starts again (activity). The host must dim and switch off the lighting,
or the battery drains. This is what G HUB does while it runs, and what Solaar does (Hidra follows
Solaar's sequence: lib/logitech_receiver/rgb_power.py).

One LightingController per device. All device I/O happens on its own worker thread, in order;
the UI only posts jobs. Releasing control gives the keyboard back its own lighting.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from gi.repository import GLib

from .hidpp import HidppError
F_ONBOARD = 0x8100

F_RGB = 0x8071
F_PROFILE_MGMT = 0x8101
F_WIRELESS_STATUS = 0x1D4B

SW_ACTIVE = bytes([0x01, 0x03, 0x04])  # host drives the LEDs, firmware reports idle
SW_IDLE = bytes([0x01, 0x03, 0x02])  # host drives the LEDs, firmware reports activity
SW_RELEASE = bytes([0x01, 0x00, 0x00])  # firmware drives its own lighting again

# effect id -> (label, parameter layout) ; offsets inside the 10 parameter bytes
EFFECTS = {
    0x00: ("Éteint", {}),
    0x01: ("Couleur fixe", {"color": 0}),
    0x0A: ("Respiration", {"color": 0, "period": 3, "intensity": 6}),
    0x03: ("Cycle de couleurs", {"period": 5, "intensity": 7}),
    0x15: ("Cycle de couleurs", {"saturation": 1, "period": 6, "intensity": 8}),
    0x04: ("Vague", {"period": 6, "direction": 9}),
    0x16: ("Vague", {"saturation": 1, "period": 6, "intensity": 8, "direction": 9}),
    0x0B: ("Ondulation", {"color": 0, "period": 4}),
    # newer keyboards (G915 X): ripple with saturation; layout from Solaar's captures
    0x17: ("Ondulation", {"color": 0, "saturation": 3, "period": 6}),
}
RIPPLES = (0x0B, 0x17)  # their period is a speed step (2-200), not milliseconds
# order shown in the UI; for the same label the first supported id wins
ORDER = [0x00, 0x01, 0x0A, 0x15, 0x03, 0x16, 0x04, 0x0B, 0x17]
ZONE_NAMES = {"keyboard": {1: "Touches", 2: "Logo", 3: "Côté gauche", 4: "Côté droit", 5: "Tout le clavier"},
              "mouse": {1: "Principale", 2: "Logo", 3: "Côté gauche", 4: "Côté droit", 5: "Toute la souris"}}

DIM_PERCENT = 25  # brightness of a fixed colour while the keyboard is idle

CONFIG_DIR = Path(GLib.get_user_config_dir()) / "hidra"


@dataclass
class ZoneEffect:
    effect: int = 0x01
    color: str = "1fb6ff"
    period: int = 5000  # ms, for animated effects
    direction: int = 1  # waves: 1 right, 6 left, 2 down, 7 up, 3 from the centre

    def params(self, effect_id: int, dim: int = 100) -> bytes:
        layout = EFFECTS.get(effect_id, ("", {}))[1]
        p = bytearray(10)
        if "color" in layout:
            o = layout["color"]
            rgb = bytes.fromhex(self.color)
            p[o:o + 3] = bytes(c * dim // 100 for c in rgb)
        if "period" in layout:
            o = layout["period"]
            period = self.period if effect_id not in RIPPLES else max(20, min(200, self.period // 50))
            p[o:o + 2] = int(period).to_bytes(2, "big")
        if "intensity" in layout:
            p[layout["intensity"]] = 100
        if "saturation" in layout:
            p[layout["saturation"]] = 255
        if "direction" in layout:
            p[layout["direction"]] = self.direction
        return bytes(p)


@dataclass
class LightingConfig:
    managed: bool = False
    zones: dict[str, ZoneEffect] = field(default_factory=dict)

    @staticmethod
    def path(product_id: int) -> Path:
        return CONFIG_DIR / f"lighting-{product_id:04x}.json"

    @classmethod
    def load(cls, product_id: int) -> LightingConfig:
        path = cls.path(product_id)
        if not path.exists():  # 0.4.0 named it after keyboards
            path = CONFIG_DIR / f"keyboard-{product_id:04x}.json"
        try:
            raw = json.loads(path.read_text())
            return cls(bool(raw.get("managed")),
                       {k: ZoneEffect(**v) for k, v in (raw.get("zones") or {}).items()})
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self, product_id: int):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = {"managed": self.managed, "zones": {k: asdict(v) for k, v in self.zones.items()}}
        self.path(product_id).write_text(json.dumps(data, indent=1))


@dataclass
class Zone:
    index: int
    location: int
    effects: dict[int, int]  # effect id -> effect index on the device
    kind: str = "keyboard"

    @property
    def name(self) -> str:
        return ZONE_NAMES.get(self.kind, {}).get(self.location, f"Zone {self.index + 1}")

    def choices(self) -> list[int]:
        """Effect ids to offer, one per label, in display order."""
        out, labels = [], set()
        for eid in ORDER:
            if eid in self.effects and EFFECTS[eid][0] not in labels:
                out.append(eid)
                labels.add(EFFECTS[eid][0])
        return out


def read_zones(dev, kind: str = "keyboard") -> list[Zone]:
    """What the device's lighting can do (reads only)."""
    r = dev.request(F_RGB, 0, b"\xff\xff\x00")
    zones = []
    for z in range(min(r[2], 8)):
        info = dev.request(F_RGB, 0, bytes([z, 0xFF, 0]))
        location, count = int.from_bytes(info[2:4], "big"), info[4]  # [zone, ?, location u16, count]
        effects = {}
        for e in range(min(count, 32)):
            ei = dev.request(F_RGB, 0, bytes([z, e, 0]))
            effects.setdefault(int.from_bytes(ei[2:4], "big"), e)
        zones.append(Zone(z, location, effects, kind))
    return zones


class LightingController:
    ACTIVE, IDLE, SLEEPING = 0, 1, 2

    def __init__(self, device, kind: str = "keyboard", on_change=None):
        """device: a Keyboard or a Mouse (anything with .dev and .product_id)."""
        self.kb = device
        self.kind = kind
        self.dev = device.dev
        self.on_change = on_change  # called on the GLib main loop: on_change(controller)
        self.config = LightingConfig.load(device.product_id)
        self.zones: list[Zone] = []
        self.state = self.ACTIVE
        self.claimed = False
        self.error = ""
        self.idle_s, self.sleep_s = 60, 300
        self._sleep_at = None
        self._jobs: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- public (any thread)
    @property
    def supported(self) -> bool:
        return self.dev.has(F_RGB)

    def start(self):
        """Read the zones, and take control if the saved configuration says so."""
        self._jobs.put(("start",))

    def set_managed(self, managed: bool):
        self.config.managed = managed
        self.config.save(self.kb.product_id)
        self._jobs.put(("claim",) if managed else ("release",))

    def set_zone(self, zone: int, effect: ZoneEffect):
        self.config.zones[str(zone)] = effect
        self.config.save(self.kb.product_id)
        self._jobs.put(("paint",))

    def zone_effect(self, zone: Zone) -> ZoneEffect:
        e = self.config.zones.get(str(zone.index))
        if e is None:
            choices = zone.choices()
            e = ZoneEffect(effect=0x01 if 0x01 in choices else (choices[0] if choices else 0))
        return e

    def release_and_wait(self, timeout: float = 3.0):
        """Give the keyboard its own lighting back (on quit). Blocks until done or timeout."""
        done = threading.Event()
        self._jobs.put(("release", done))
        done.wait(timeout)

    def shutdown(self):
        self._jobs.put(("stop",))

    # ---------------------------------------------------------------- worker
    def _notify(self):
        if self.on_change:
            GLib.idle_add(lambda: (self.on_change(self), False)[1])

    def _event(self, feature, function, data):
        self._jobs.put(("event", feature, function, data))

    def _run(self):
        while True:
            timeout = None if self._sleep_at is None else max(0.0, self._sleep_at - time.monotonic())
            try:
                job = self._jobs.get(timeout=timeout)
            except queue.Empty:
                job = ("sleep",)
            if job[0] == "paint":  # a slider being dragged: only the latest colours matter
                with self._jobs.mutex:
                    while self._jobs.queue and self._jobs.queue[0][0] == "paint":
                        self._jobs.queue.popleft()
            try:
                if job[0] == "stop":
                    self.dev.stop_listening()
                    return
                getattr(self, f"_do_{job[0]}")(*job[1:])
                self.error = ""
            except (HidppError, OSError) as e:
                self.error = str(e)
            except Exception as e:  # noqa: BLE001 - the worker must survive anything
                self.error = f"erreur interne : {e}"
            finally:
                if job[0] == "release" and len(job) > 1:
                    job[1].set()
            self._notify()

    def _do_tick(self):
        """Nothing to do: wakes the worker so it looks at its sleep timer again."""

    def _do_start(self):
        if not self.supported:
            return
        if not self.zones:
            self.zones = read_zones(self.dev, self.kind)
        # learn the feature indexes events arrive on, then listen
        self.dev.feature_index(F_RGB)
        self.dev.feature_index(F_WIRELESS_STATUS)
        self.dev.listen(self._event)
        if self.config.managed:
            self._do_claim()

    def _do_claim(self):
        if not self.zones:
            self.zones = read_zones(self.dev, self.kind)
        if self.dev.has(F_PROFILE_MGMT):
            self.dev.request(F_PROFILE_MGMT, 6, b"\x05")
        elif self.dev.has(F_ONBOARD):
            self.dev.request(F_ONBOARD, 1, b"\x02")
        # the LEDs may still be powered down by an earlier sleep (ours, before a reconnection or a restart)
        self._power_on(strict=False)
        self.dev.request(F_RGB, 5, SW_ACTIVE)
        self.claimed = True
        self.state = self.ACTIVE
        self._sleep_at = None
        try:
            t = self.dev.request(F_RGB, 7, b"\x00")
            idle, sleep = int.from_bytes(t[3:5], "big"), int.from_bytes(t[5:7], "big")
            self.idle_s = idle or self.idle_s
            self.sleep_s = sleep or self.sleep_s
        except HidppError:
            pass
        self._do_paint()

    def _do_release(self, _done=None):
        self._sleep_at = None
        if not self.claimed:
            return
        self.claimed = False
        if self.state == self.SLEEPING:
            self._power_on(strict=False)  # hand the lighting back switched on, never left powered down
        self.state = self.ACTIVE
        self.dev.request(F_RGB, 5, SW_RELEASE)
        if self.dev.has(F_PROFILE_MGMT):
            self.dev.request(F_PROFILE_MGMT, 6, b"\x03")
        elif self.dev.has(F_ONBOARD):
            self.dev.request(F_ONBOARD, 1, b"\x01")

    def _do_paint(self, dim: int = 100):
        if not self.claimed or self.state == self.SLEEPING:
            return
        for zone in self.zones:
            e = self.zone_effect(zone)
            eid = e.effect if e.effect in zone.effects else (0x01 if 0x01 in zone.effects else None)
            if eid is None:
                continue
            if dim < 100 and eid != 0x01:
                continue  # animations keep running while idle; only fixed colours are dimmed
            payload = bytes([zone.index, zone.effects[eid]]) + e.params(eid, dim) + b"\x01"
            self.dev.request(F_RGB, 1, payload)

    def _do_event(self, feature, function, data):
        if feature == F_WIRELESS_STATUS and function == 0 and len(data) > 1 and data[1] == 1:
            # the keyboard was switched on or reconnected and asks to be configured again
            if self.config.managed:
                self.claimed = False
                self._do_claim()
            return
        if feature != F_RGB or function != 1 or not self.claimed:
            return
        activity = data[0] if data else 0xFF
        if activity == 0:  # the user stopped typing
            if self.state != self.ACTIVE:
                return
            self.dev.request(F_RGB, 5, SW_IDLE)
            self._do_paint(dim=DIM_PERCENT)
            self.state = self.IDLE
            self._sleep_at = time.monotonic() + max(self.sleep_s - self.idle_s, 0)
        else:  # typing again
            if self.state == self.ACTIVE:
                return
            self._wake()

    def _do_sleep(self):
        self._sleep_at = None
        if self.claimed and self.state == self.IDLE:
            self.dev.request(F_RGB, 8, b"\x01\x03\x00")  # lighting off, the firmware fades it out
            self.state = self.SLEEPING

    def _wake(self):
        was_sleeping = self.state == self.SLEEPING
        self._sleep_at = None
        self.state = self.ACTIVE
        if was_sleeping:
            self._power_on()
        self.dev.request(F_RGB, 5, SW_ACTIVE)
        self._do_paint()

    def _power_on(self, strict=True):
        """Switch the LEDs back on after F_RGB fn8 sleep; the first command after waking up may be lost."""
        for attempt in range(3):
            try:
                self.dev.request(F_RGB, 8, b"\x01\x01\x00")
                return
            except HidppError:
                if attempt == 2:
                    if strict:
                        raise
                    return
                time.sleep(0.1)


class LightingService:
    """All the lighting controllers of the running Hidra, by device key."""

    def __init__(self):
        self.controllers: dict[str, LightingController] = {}
        self.listeners = []

    def attach(self, key: str, device, kind: str = "keyboard") -> LightingController | None:
        try:
            if not device.dev.has(F_RGB):
                return None
        except (HidppError, OSError):
            return None
        c = self.controllers.get(key)
        if c is not None and c.dev._fd is not None:
            return c
        if c is not None:
            c.shutdown()
        c = LightingController(device, kind, self._changed)
        self.controllers[key] = c
        c.start()
        return c

    def _changed(self, c):
        for cb in list(self.listeners):
            cb(c)

    @property
    def managing(self) -> bool:
        return any(c.config.managed for c in self.controllers.values())

    def release_all(self):
        for c in self.controllers.values():
            if c.claimed:
                c.release_and_wait()
