"""Minimal HID++ 2.0 transport over Linux hidraw.

Only what Hidra needs: feature discovery and request/response matching.
Reference: Solaar and libratbag, which reverse-engineered the protocol.
"""

from __future__ import annotations

import os
import select
import threading
import time
from dataclasses import dataclass
from pathlib import Path

LOGITECH_VID = 0x046D

REPORT_SHORT = 0x10  # 7 bytes
REPORT_LONG = 0x11  # 20 bytes

SW_ID = 0x0B  # our software id, echoed back in replies

ERRORS = {
    1: "inconnue",
    2: "argument invalide",
    3: "hors limites",
    4: "erreur matérielle",
    5: "erreur interne Logitech",
    6: "index de fonctionnalité invalide",
    7: "fonction invalide",
    8: "appareil occupé",
    9: "non supporté",
}


class HidppError(Exception):
    pass


class HidppDevice:
    """A HID++ 2.0 device reached through one hidraw node."""

    def __init__(self, path: str, index: int = 0xFF):
        self.path = path
        self.index = index
        self._fd: int | None = None
        self._lock = threading.Lock()
        self._features: dict[int, int] = {}
        # notifications (events the device sends on its own): callback(feature_id, function, data)
        self.on_event = None
        self._listening = False
        # key presses, for lighting that reacts to typing: on_keypress() with no argument.
        # Only the number of keys held is kept, never which keys.
        self.on_keypress = None
        self._keys_down = 0
        self.input_report_ids: set[int] = set()  # kinds of non-HID++ reports seen, for the device report

    # -- low level -------------------------------------------------------
    def open(self):
        if self._fd is None:
            self._fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)

    def close(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _input(self, d: bytes):
        """A non-HID++ report: the keyboard's own key report. Notice a key going down, nothing else."""
        self.input_report_ids.add(d[0])
        if d[0] != 0x01 or len(d) < 8:  # standard keyboard report: id, modifiers, 0, six key slots
            return
        held = bin(d[1]).count("1") + sum(1 for b in d[3:9] if b)
        pressed = held > self._keys_down
        self._keys_down = held
        if pressed and self.on_keypress is not None:
            try:
                self.on_keypress()
            except Exception:  # noqa: BLE001
                pass

    def _dispatch(self, d: bytes):
        """Hand an unsolicited report (software id 0) to on_event, if anyone listens."""
        if d and d[0] not in (REPORT_SHORT, REPORT_LONG):
            self._input(d)
            return
        cb = self.on_event
        if cb is None or len(d) < 7 or d[0] not in (REPORT_SHORT, REPORT_LONG) or d[3] & 0x0F:
            return
        if self.index != 0xFF and d[1] != self.index:
            return
        feature = next((f for f, i in self._features.items() if i == d[2]), None)
        if feature is None:
            return
        try:
            cb(feature, d[3] >> 4, bytes(d[4:]))
        except Exception:  # noqa: BLE001 - a listener bug must not break requests
            pass

    def _drain(self):
        while select.select([self._fd], [], [], 0)[0]:
            try:
                self._dispatch(os.read(self._fd, 64))
            except BlockingIOError:
                break

    def listen(self, callback):
        """Deliver the device's notifications to callback(feature_id, function, data), from a thread."""
        self.on_event = callback
        if self._listening:
            return
        self._listening = True
        self.open()
        threading.Thread(target=self._listen_loop, daemon=True).start()

    def stop_listening(self):
        self._listening = False
        self.on_event = None

    def _listen_loop(self):
        while self._listening:
            fd = self._fd
            if fd is None:
                break
            try:
                ready = select.select([fd], [], [], 0.5)[0]
            except (OSError, ValueError):
                break
            if not ready:
                continue
            with self._lock:  # requests in flight dispatch what they read themselves
                try:
                    while select.select([fd], [], [], 0)[0]:
                        self._dispatch(os.read(fd, 64))
                except (BlockingIOError, OSError):
                    pass

    def _xfer(self, feat_idx: int, func: int, params: bytes, timeout: float = 1.0) -> bytes:
        self.open()
        long = len(params) > 3
        size = 20 if long else 7
        msg = bytes([REPORT_LONG if long else REPORT_SHORT, self.index, feat_idx, (func << 4) | SW_ID])
        msg = (msg + params).ljust(size, b"\0")
        with self._lock:
            self._drain()
            os.write(self._fd, msg)
            deadline = time.monotonic() + timeout
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise HidppError("pas de réponse de l'appareil")
                if not select.select([self._fd], [], [], left)[0]:
                    continue
                try:
                    d = os.read(self._fd, 64)
                except BlockingIOError:
                    continue
                if d and d[0] not in (REPORT_SHORT, REPORT_LONG):
                    self._input(d)
                    continue
                if len(d) < 7:
                    continue
                # A device behind a wireless receiver that the kernel exposes as its own node
                # (hid-logitech-dj) answers with its real slot number (1-6), not 0xFF.
                if self.index != 0xFF and d[1] != self.index:
                    continue
                if d[3] & 0x0F == 0 and d[2] not in (0xFF, 0x8F):
                    self._dispatch(d)
                    continue
                if d[2] == 0xFF and d[3] == feat_idx and d[4] == ((func << 4) | SW_ID):
                    raise HidppError(f"erreur HID++ : {ERRORS.get(d[5], d[5])}")
                if d[2] == 0x8F and d[3] == feat_idx:
                    raise HidppError(f"erreur HID++ 1.0 : {d[5]}")
                if d[2] == feat_idx and d[3] == ((func << 4) | SW_ID):
                    return bytes(d[4:])

    # -- features --------------------------------------------------------
    def protocol_version(self, timeout: float = 1.0) -> tuple[int, int]:
        # wireless devices can take a moment to answer, especially right after waking up
        r = self._xfer(0, 1, b"\0\0\x5a", timeout=timeout)
        return r[0], r[1]

    def feature_index(self, feature_id: int) -> int | None:
        if feature_id not in self._features:
            r = self._xfer(0, 0, bytes([feature_id >> 8, feature_id & 0xFF]))
            self._features[feature_id] = r[0] if r[0] else None
        return self._features[feature_id]

    def has(self, feature_id: int) -> bool:
        return self.feature_index(feature_id) is not None

    def request(self, feature_id: int, func: int, params: bytes = b"") -> bytes:
        idx = self.feature_index(feature_id)
        if idx is None:
            raise HidppError(f"fonctionnalité {feature_id:04X} absente")
        return self._xfer(idx, func, params)

    def features(self) -> list[tuple[int, int, int]]:
        """Every feature the device declares: (feature id, index, version)."""
        out = []
        count = self.request(0x0001, 0)[0]
        for i in range(1, count + 1):
            r = self.request(0x0001, 1, bytes([i]))
            out.append(((r[0] << 8) | r[1], i, r[3]))
        return out

    def device_type(self) -> int | None:
        """0 keyboard, 3 mouse, 8 headset… (DEVICE_NAME getDeviceType), None if not declared."""
        try:
            return self.request(0x0005, 2)[0]
        except HidppError:
            return None

    def name(self) -> str:
        n = self.request(0x0005, 0)[0]
        s = b""
        while len(s) < n:
            s += self.request(0x0005, 1, bytes([len(s)]))[: n - len(s)]
        return s.decode("utf-8", "replace")


# Logitech wireless receivers (Unifying, Lightspeed, Bolt). Devices paired to them answer on slots 1-6.
RECEIVERS = {0xC52B, 0xC532, 0xC534, 0xC539, 0xC53A, 0xC53D, 0xC53F, 0xC541, 0xC545, 0xC547, 0xC548,
             0xC54D, 0xC54E}


@dataclass
class HidrawNode:
    path: str
    product_id: int
    name: str
    descriptor: bytes
    sys_dir: str = ""

    @property
    def is_receiver(self) -> bool:
        return self.product_id in RECEIVERS or "receiver" in self.name.lower()

    @property
    def has_kernel_children(self) -> bool:
        """True when the kernel already gives each paired device its own hidraw node."""
        if not self.sys_dir:
            return False
        return any(c.is_dir() and c.name.count(":") == 2 for c in Path(self.sys_dir).iterdir())

    @property
    def is_hidpp(self) -> bool:
        # vendor usage page 0xFF00 with report id 0x11 (long HID++ report)
        d = self.descriptor
        return b"\x06\x00\xff" in d and b"\x85\x11" in d


def logitech_hidraw_nodes() -> list[HidrawNode]:
    nodes = []
    for sys in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        try:
            uevent = (sys / "device" / "uevent").read_text()
            props = dict(line.split("=", 1) for line in uevent.splitlines() if "=" in line)
            _bus, vid, pid = props["HID_ID"].split(":")
            if int(vid, 16) != LOGITECH_VID:
                continue
            desc = (sys / "device" / "report_descriptor").read_bytes()
            nodes.append(HidrawNode(f"/dev/{sys.name}", int(pid, 16), props.get("HID_NAME", sys.name), desc,
                                    str((sys / "device").resolve())))
        except (OSError, KeyError, ValueError):
            continue
    return nodes


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE, used by onboard profile sectors."""
    c = 0xFFFF
    for b in data:
        c ^= b << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x1021) if c & 0x8000 else (c << 1)
            c &= 0xFFFF
    return c
