"""UVC webcam controls through the V4L2 ioctl interface (no external tools)."""

from __future__ import annotations

import ctypes
import fcntl
import os
from dataclasses import dataclass, field
from pathlib import Path

VIDIOC_G_CTRL = 0xC008561B
VIDIOC_S_CTRL = 0xC008561C
VIDIOC_QUERYCTRL = 0xC0445624
VIDIOC_QUERYMENU = 0xC02C5625

FLAG_NEXT = 0x80000000
FLAG_DISABLED = 0x0001
FLAG_READ_ONLY = 0x0004
FLAG_INACTIVE = 0x0010

T_INT, T_BOOL, T_MENU, T_BUTTON, T_CLASS, T_INTMENU = 1, 2, 3, 4, 6, 9

NAMES_FR = {
    "Brightness": "Luminosité",
    "Contrast": "Contraste",
    "Saturation": "Saturation",
    "Sharpness": "Netteté",
    "Gain": "Gain",
    "Backlight Compensation": "Compensation du contre-jour",
    "Power Line Frequency": "Fréquence du secteur (anti-scintillement)",
    "White Balance, Automatic": "Balance des blancs automatique",
    "White Balance Temperature": "Température de la balance des blancs",
    "White Balance Temperature, Auto": "Balance des blancs automatique",
    "Auto Exposure": "Exposition automatique",
    "Exposure Time, Absolute": "Temps d'exposition",
    "Exposure (Absolute)": "Temps d'exposition",
    "Exposure, Dynamic Framerate": "Exposition : cadence dynamique",
    "Focus, Absolute": "Mise au point",
    "Focus (absolute)": "Mise au point",
    "Focus, Automatic Continuous": "Mise au point automatique",
    "Focus, Auto": "Mise au point automatique",
    "Zoom, Absolute": "Zoom",
    "Pan, Absolute": "Panoramique",
    "Tilt, Absolute": "Inclinaison",
    "Hue": "Teinte",
    "Gamma": "Gamma",
    "LED1 Mode": "Mode du voyant",
    "LED1 Frequency": "Fréquence du voyant",
}


class QueryCtrl(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("type", ctypes.c_uint32), ("name", ctypes.c_char * 32),
                ("minimum", ctypes.c_int32), ("maximum", ctypes.c_int32), ("step", ctypes.c_int32),
                ("default", ctypes.c_int32), ("flags", ctypes.c_uint32), ("reserved", ctypes.c_uint32 * 2)]


class Control(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("value", ctypes.c_int32)]


class QueryMenu(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("id", ctypes.c_uint32), ("index", ctypes.c_uint32), ("name", ctypes.c_char * 32),
                ("reserved", ctypes.c_uint32)]


@dataclass
class V4l2Control:
    id: int
    type: int
    name: str
    minimum: int
    maximum: int
    step: int
    default: int
    flags: int
    menu: list[tuple[int, str]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return NAMES_FR.get(self.name, self.name)


class Webcam:
    def __init__(self, path: str, name: str):
        self.path = path
        self.name = name

    def _ioctl(self, req, arg):
        fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, req, arg)
        finally:
            os.close(fd)

    def controls(self) -> list[V4l2Control]:
        out = []
        fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        try:
            q = QueryCtrl(id=FLAG_NEXT)
            while True:
                try:
                    fcntl.ioctl(fd, VIDIOC_QUERYCTRL, q)
                except OSError:
                    break
                if q.type != T_CLASS and not q.flags & FLAG_DISABLED:
                    c = V4l2Control(q.id, q.type, q.name.decode(errors="replace"), q.minimum, q.maximum,
                                    q.step, q.default, q.flags)
                    if q.type in (T_MENU, T_INTMENU):
                        for i in range(q.minimum, q.maximum + 1):
                            m = QueryMenu(id=q.id, index=i)
                            try:
                                fcntl.ioctl(fd, VIDIOC_QUERYMENU, m)
                            except OSError:
                                continue
                            label = m.name.decode(errors="replace") if q.type == T_MENU else str(
                                int.from_bytes(bytes(m)[8:16], "little", signed=True))
                            c.menu.append((i, label))
                    if q.type in (T_INT, T_BOOL, T_MENU, T_INTMENU):
                        out.append(c)
                q = QueryCtrl(id=q.id | FLAG_NEXT)
        finally:
            os.close(fd)
        return out

    def get(self, cid: int) -> int:
        c = Control(id=cid)
        self._ioctl(VIDIOC_G_CTRL, c)
        return c.value

    def set(self, cid: int, value: int):
        self._ioctl(VIDIOC_S_CTRL, Control(id=cid, value=int(value)))

    def flags(self, cid: int) -> int:
        q = QueryCtrl(id=cid)
        self._ioctl(VIDIOC_QUERYCTRL, q)
        return q.flags


def logitech_webcams() -> list[Webcam]:
    cams = []
    for v in sorted(Path("/sys/class/video4linux").glob("video*")):
        try:
            usb = (v / "device").resolve().parent
            if (usb / "idVendor").read_text().strip() != "046d":
                continue
            if (v / "index").read_text().strip() != "0":
                continue
            cams.append(Webcam(f"/dev/{v.name}", (v / "name").read_text().strip()))
        except OSError:
            continue
    return cams
