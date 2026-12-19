"""Device icons shown on the home cards and at the top of each device screen."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

ICONS = {"mouse": "hidra-mouse-symbolic", "headset": "hidra-headset-symbolic",
         "webcam": "hidra-webcam-symbolic", "keyboard": "hidra-keyboard-symbolic"}


def visual(kind: str, width: int, height: int) -> Gtk.Widget:
    """The device icon on a soft glowing halo."""
    box = Gtk.Box(width_request=width, height_request=height, valign=Gtk.Align.CENTER,
                  halign=Gtk.Align.CENTER, hexpand=False)
    box.add_css_class("hx-halo-small")
    box.append(Gtk.Image(icon_name=ICONS.get(kind, "hidra-mouse-symbolic"), pixel_size=int(min(width, height) * 0.55),
                         hexpand=True, halign=Gtk.Align.CENTER))
    return box
