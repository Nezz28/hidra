"""Webcam screen: UVC image controls."""

from __future__ import annotations

from gi.repository import Gtk

from ..webcam import FLAG_INACTIVE, FLAG_READ_ONLY, T_BOOL, T_INT
from .art import visual
from .webcam_preview import WebcamPreview
from .widgets import button, card, label, scale, scrolled, section, setting_row

MENU_FR = {"Disabled": "Désactivé", "Manual Mode": "Manuel", "Aperture Priority Mode": "Automatique",
           "Auto Mode": "Automatique", "Shutter Priority Mode": "Priorité vitesse", "Off": "Éteint",
           "On": "Allumé", "Blink": "Clignotant", "Auto": "Automatique"}

EXPOSURE = {0x9A0901, 0x9A0902, 0x9A0903}


def group_of(cid: int) -> str:
    if cid in EXPOSURE:
        return "Exposition"
    if cid >> 16 == 0x9A:
        return "Cadrage et mise au point"
    return "Image"


class WebcamView(Gtk.Box):
    def __init__(self, window, cam, key: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.win = window
        self.key = key
        self.cam = cam
        self.rows = {}
        self.widgets = {}
        self.preview = WebcamPreview(cam.path)
        self.build()

    def build(self):
        while (c := self.get_first_child()) is not None:
            self.remove(c)
        self.rows, self.widgets = {}, {}
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        hero = Gtk.Box(spacing=24)
        hero.append(visual("webcam", 160, 120))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER, hexpand=True)
        t.append(label("WEBCAM", "hx-kind"))
        t.append(label(self.cam.name, "hx-title"))
        t.append(label("Réglages de l'image (UVC). La webcam les garde jusqu'à ce qu'elle soit débranchée.",
                       "hx-dim", wrap=True))
        hero.append(t)
        reset = button("Valeurs par défaut", icon="edit-undo-symbolic", on_click=self._reset)
        reset.set_valign(Gtk.Align.CENTER)
        hero.append(reset)
        page.append(card(hero))
        if self.preview.get_parent() is not None:
            self.preview.get_parent().remove(self.preview)
        page.append(card(self.preview))
        try:
            self.controls = self.cam.controls()
        except OSError as e:
            page.append(card(label(f"Webcam inaccessible : {e}", "hx-dim", wrap=True)))
            self.append(scrolled(page))
            return

        groups = {}
        for c in self.controls:
            try:
                value = self.cam.get(c.id)
            except OSError:
                continue
            if c.type == T_BOOL:
                w = Gtk.Switch(active=bool(value))
                w.connect("notify::active", lambda s, _p, c=c: self._set(c, int(s.get_active())))
            elif c.type == T_INT:
                w = scale(c.minimum, c.maximum, max(1, c.step), value, width=300)
                w.connect("value-changed", lambda s, c=c: self._set(c, int(s.get_value())))
            else:
                ids = [i for i, _ in c.menu]
                w = Gtk.DropDown.new_from_strings([MENU_FR.get(n, n) for _, n in c.menu])
                if value in ids:
                    w.set_selected(ids.index(value))
                w.connect("notify::selected", lambda d, _p, c=c, ids=ids: self._set(c, ids[d.get_selected()]))
            row = setting_row(c.label, None, w)
            self.rows[c.id] = row
            self.widgets[c.id] = w
            g = group_of(c.id)
            if g not in groups:
                groups[g] = card(section(g), spacing=4)
            groups[g].append(row)
        cols = Gtk.Box(spacing=18, homogeneous=True)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        if "Image" in groups:
            left.append(groups["Image"])
        for g in ("Exposition", "Cadrage et mise au point"):
            if g in groups:
                right.append(groups[g])
        cols.append(left)
        cols.append(right)
        page.append(cols)
        self.append(scrolled(page))
        self._update_sensitivity()

    def _set(self, c, value):
        try:
            self.cam.set(c.id, value)
        except OSError as e:
            self.win.toast(f"{c.label} : {e.strerror or e}")
        self._update_sensitivity()

    def _update_sensitivity(self):
        for cid, row in self.rows.items():
            try:
                f = self.cam.flags(cid)
            except OSError:
                continue
            row.set_sensitive(not f & (FLAG_INACTIVE | FLAG_READ_ONLY))

    def _reset(self):
        for c in self.controls:
            try:
                self.cam.set(c.id, c.default)
            except OSError:
                pass
        self.build()
        self.win.toast("Réglages d'usine rétablis")
