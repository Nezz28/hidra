"""« Couleurs et effets » card: lighting kept by Hidra (RGB_EFFECTS 0x8071), for keyboards and mice."""

from __future__ import annotations

from gi.repository import Gdk, GLib, Gtk

from ..lighting import EFFECTS, HOST_RIPPLE, LightingController, ZoneEffect
from .color_picker import ColorButton
from .widgets import Segmented, card, label, scale, section, setting_row

SWATCHES = ["1fb6ff", "2b5cff", "8a2bff", "ff2bd6", "ff2b2b", "ff8a1f", "ffd21f", "2bff6b", "ffffff"]


class RgbCard(Gtk.Box):
    def __init__(self, app, ctrl: LightingController, the: str):
        """the: how to name the device in sentences, e.g. "le clavier", "la souris"."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app = app
        self.ctrl = ctrl
        self.the = the
        self._rgb_shape = None
        app.lighting.listeners.append(self._ctrl_changed)
        self.connect("destroy", lambda _w: self._forget())
        self.rebuild(force=True)

    def _to_the(self) -> str:
        return "au " + self.the[3:] if self.the.startswith("le ") else "à " + self.the

    def _of_the(self) -> str:
        return "du " + self.the[3:] if self.the.startswith("le ") else "de " + self.the

    def _forget(self):
        if self._ctrl_changed in self.app.lighting.listeners:
            self.app.lighting.listeners.remove(self._ctrl_changed)

    def _ctrl_changed(self, c):
        if c is self.ctrl and self.get_root() is not None:
            self.rebuild()

    def _status_text(self) -> str:
        c = self.ctrl
        if not c.config.managed:
            return f"{self.the.capitalize()} utilise son propre éclairage."
        if not c.claimed:
            text = f"{self.the.capitalize()} ne répond pas : l'éclairage sera appliqué dès qu'il se reconnecte."
            return text + (f" ({c.error})" if c.error else "")
        state = {c.ACTIVE: "actif", c.IDLE: f"lumière baissée, {self.the} n'est pas utilisé",
                 c.SLEEPING: "éteint jusqu'à la prochaine touche"}[c.state]
        text = f"Éclairage géré par Hidra : {state}."
        return text + (f" Dernière erreur : {c.error}" if c.error else "")

    def rebuild(self, force=False):
        c = self.ctrl
        shape = (c.config.managed, len(c.zones))
        if not force and shape == self._rgb_shape and hasattr(self, "rgb_status"):
            self.rgb_status.set_label(self._status_text())
            return
        self._rgb_shape = shape
        while (w := self.get_first_child()) is not None:
            self.remove(w)
        box = card(section("Couleurs et effets"), spacing=10)
        sw = Gtk.Switch(active=c.config.managed)
        sw.connect("notify::active", lambda s, _p: self._on_managed(s.get_active()))
        box.append(setting_row(
            "Hidra gère l'éclairage",
            f"Hidra garde tes couleurs et baisse puis éteint l'éclairage quand tu n'utilises plus {self.the}, "
            "comme G HUB. Pour ça, il reste ouvert en arrière-plan quand tu fermes la fenêtre et se lance tout "
            f"seul à la connexion. Le bouton ⏻ de l'accueil le quitte complètement et rend {self._to_the()} son "
            "propre éclairage.", sw))
        self.rgb_status = label(self._status_text(), "hx-dim", wrap=True)
        box.append(self.rgb_status)
        if c.config.managed:
            if not c.zones:
                box.append(label(f"Lecture de l'éclairage {self._of_the()}…", "hx-dim"))
            for zone in c.zones:
                box.append(self._zone_editor(zone))
        self.append(box)

    def _on_managed(self, on):
        self.ctrl.set_managed(on)
        self.rebuild()

    def _zone_editor(self, zone):
        c = self.ctrl
        eff = c.zone_effect(zone)
        choices = zone.choices()
        wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin_top=10)
        wrap.append(label(zone.name, "hx-h2"))
        seg = Segmented([EFFECTS[e][0] for e in choices])
        seg.set_selected(choices.index(eff.effect) if eff.effect in choices else -1)
        wrap.append(seg)

        colors = Gtk.Box(spacing=8)
        custom = ColorButton()
        rgba = Gdk.RGBA()
        rgba.parse("#" + eff.color)
        custom.set_rgba(rgba)
        for hexc in SWATCHES:
            b = Gtk.Button()
            b.add_css_class("hx-swatch")
            b.set_valign(Gtk.Align.CENTER)
            prov = Gtk.CssProvider()
            prov.load_from_string(f"button {{ background: #{hexc}; }}")
            b.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_USER + 200)

            def pick(_b, h=hexc):
                v = Gdk.RGBA()
                v.parse("#" + h)
                custom.set_rgba(v)

            b.connect("clicked", pick)
            colors.append(b)
        colors.append(custom)
        color_row = setting_row("Couleur", None, colors)
        speed = scale(1, 20, 0.5, eff.period / 1000, width=240, digits=1, fmt=lambda v: f"{v:.1f} s")
        speed_row = setting_row("Durée d'un cycle", None, speed)
        dirs = [(1, "→"), (6, "←"), (2, "↓"), (7, "↑"), (3, "Centre")]
        dseg = Segmented([t for _, t in dirs])
        dseg.set_selected(next((i for i, (v, _t) in enumerate(dirs) if v == eff.direction), 0))
        dir_row = setting_row("Sens de la vague", None, dseg)
        ripple_note = label("", "hx-dim", wrap=True)
        for w in (color_row, speed_row, dir_row, ripple_note):
            wrap.append(w)

        def ripple_text():
            seen = c.keypresses
            ripple_note.set_label(
                f"{zone.name} n'a pas d'ondulation à lui : Hidra l'imite, comme G HUB. Il s'allume de cette "
                "couleur à chaque touche, puis s'éteint. Ça ne marche que tant que Hidra tourne, et Hidra "
                "ne regarde jamais quelles touches tu tapes. "
                + (f"Frappes vues par Hidra : {seen}." if seen else
                   "Hidra n'a encore vu aucune frappe : tape quelque chose pour vérifier."))
            return ripple_note.get_mapped()  # keeps counting once a second while on screen

        ripple_note.connect("map", lambda _w: GLib.timeout_add_seconds(1, ripple_text))

        def visibility(eid):
            ripple_note.set_visible(eid == HOST_RIPPLE)
            if eid == HOST_RIPPLE:
                ripple_text()
            layout = EFFECTS.get(eid, ("", {}))[1]
            color_row.set_visible("color" in layout)
            speed_row.set_visible("period" in layout)
            dir_row.set_visible("direction" in layout)

        def changed(*_a):
            i = seg.get_selected()
            if i < 0:
                return
            eid = choices[i]
            visibility(eid)
            rgba = custom.get_rgba()
            hexc = "".join(f"{round(v * 255):02x}" for v in (rgba.red, rgba.green, rgba.blue))
            c.set_zone(zone.index, ZoneEffect(effect=eid, color=hexc, period=int(speed.get_value() * 1000),
                                              direction=dirs[max(dseg.get_selected(), 0)][0]))

        visibility(eff.effect)
        seg.connect("changed", changed)
        custom.connect("notify::rgba", changed)
        speed.connect("value-changed", changed)
        dseg.connect("changed", changed)
        return wrap

