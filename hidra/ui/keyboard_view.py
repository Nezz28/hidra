"""Keyboard screen (experimental): only what the keyboard declares and Hidra knows how to drive safely."""

from __future__ import annotations

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from .. import __version__
from ..hidpp import HidppError
from ..keyboard import DISABLE_KEYS, MODE_ONBOARD, Keyboard
from ..lighting import EFFECTS, LightingController, ZoneEffect
from .art import visual
from .widgets import BatteryRing, Segmented, button, card, label, run_bg, scale, scrolled, section, setting_row


SWATCHES = ["1fb6ff", "2b5cff", "8a2bff", "ff2bd6", "ff2b2b", "ff8a1f", "ffd21f", "2bff6b", "ffffff"]


class KeyboardView(Gtk.Box):
    def __init__(self, window, kb: Keyboard, key: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.win = window
        self.kb = kb
        self.key = key
        self._bri_pending = None
        self._bri_busy = False
        self.app = window.get_application()
        self.ctrl: LightingController | None = self.app.lighting.attach(key, kb)
        self.rgb_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rgb_shape = None
        self._quiet = False
        self.app.lighting.listeners.append(self._ctrl_changed)
        self.reload()

    def _set(self, child):
        while (c := self.get_first_child()) is not None:
            self.remove(c)
        self.append(child)

    # ------------------------------------------------------------ loading
    def reload(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._hero("Lecture du clavier…"))
        self._set(scrolled(page))
        run_bg(self._read, self._loaded, lambda e: self._failed(e))

    def _read(self) -> dict:
        """Current values, read in the background. Reads only."""
        kb, st = self.kb, {}

        def get(name, fn):
            try:
                st[name] = fn()
            except (HidppError, OSError):
                st[name] = None

        get("battery", kb.battery)
        if kb.brightness:
            get("brightness", kb.get_brightness)
            if kb.brightness.has_switch:
                get("light_on", kb.get_light_on)
        if kb.fn_feature:
            get("fn", kb.get_fn_inverted)
        if kb.disable_mask:
            get("disabled", kb.get_disabled_keys)
        if kb.profile_count:
            get("mode", kb.get_mode)
            get("profile", kb.get_current_profile)
        return st

    def _failed(self, e):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._hero(f"Le clavier ne répond pas : {e}",
                               button("Réessayer", icon="view-refresh-symbolic", on_click=self.reload)))
        page.append(self._experimental())
        self._set(scrolled(page))

    def _hero(self, subtitle, extra=None, battery=None):
        hero = Gtk.Box(spacing=28)
        hero.append(visual("keyboard", 160, 120))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER, hexpand=True)
        t.append(label("CLAVIER", "hx-kind"))
        name = label(self.kb.name, "hx-title", wrap=True)
        name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        t.append(name)
        t.append(label(subtitle, "hx-dim", wrap=True))
        if extra:
            extra.set_halign(Gtk.Align.START)
            extra.set_margin_top(6)
            t.append(extra)
        hero.append(t)
        if battery is not None:
            ring = BatteryRing(150)
            ring.set_level(battery.percent, (battery.status or "batterie").upper())
            hero.append(ring)
        return card(hero)

    def _experimental(self):
        box = Gtk.Box(spacing=16)
        box.append(Gtk.Image(icon_name="dialog-information-symbolic", pixel_size=28, valign=Gtk.Align.START))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        t.append(label("Prise en charge expérimentale", "hx-row-title"))
        t.append(label("Les réglages ci-dessous ne s'affichent que si ton clavier dit savoir les faire, et "
                       "n'ont été vérifiés que sur peu de claviers. Les couleurs touche par touche et les "
                       "touches G viendront plus tard.\n"
                       "Si quelque chose ne marche pas : copie le rapport du clavier (il ne contient que des "
                       "informations sur le clavier) et envoie-le à la personne qui t'a donné Hidra.",
                       "hx-dim", wrap=True))
        box.append(t)
        rep = button("Voir le rapport du clavier", icon="edit-copy-symbolic", on_click=self._show_report)
        rep.set_valign(Gtk.Align.CENTER)
        box.append(rep)
        c = card(box)
        c.add_css_class("hx-callout")
        return c

    def _loaded(self, st):
        kb = self.kb
        self.state = st
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        how = "sans fil, par son récepteur" if "sans fil" in kb.connection else "par câble USB"
        page.append(self._hero(f"Connecté {how}. Les réglages changent tout de suite sur le clavier.",
                               battery=st.get("battery")))
        page.append(self._experimental())
        if self.ctrl is not None:
            if self.rgb_box.get_parent() is not None:
                self.rgb_box.get_parent().remove(self.rgb_box)
            page.append(self.rgb_box)
            self._rgb_shape = None
            self._rebuild_rgb()

        cards = []
        if kb.brightness and st.get("brightness") is not None:
            cards.append(self._lighting_card(st))
        if kb.fn_feature and st.get("fn") is not None:
            cards.append(self._fn_card(st["fn"]))
        if kb.disable_mask and st.get("disabled") is not None:
            cards.append(self._game_card(st["disabled"]))
        if kb.profile_count and st.get("mode") is not None:
            cards.append(self._profiles_card(st))

        if not cards:
            page.append(card(section("Réglages"),
                             label("Hidra ne sait encore régler aucune fonction de ce clavier. Le rapport du "
                                   "clavier permettra de les ajouter.", "hx-dim", wrap=True)))
        else:
            cols = Gtk.Box(spacing=18, homogeneous=True)
            left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            for i, c in enumerate(cards):
                (left if i % 2 == 0 else right).append(c)
            cols.append(left)
            cols.append(right)
            page.append(cols)
        self._set(scrolled(page))

    # ------------------------------------------------------------ writes
    def _write(self, what, fn, on_ok=None):
        def done(_r):
            if on_ok:
                on_ok()

        run_bg(fn, done, lambda e: self.win.toast(f"{what} : {e}"))

    # ------------------------------------------------------------ lighting
    def _lighting_card(self, st):
        b = self.kb.brightness
        c = card(section("Luminosité"), spacing=4)
        span = b.maximum - b.minimum
        step = max(1, span // b.steps) if b.steps else 1
        sc = scale(b.minimum, b.maximum, step, st["brightness"], width=260,
                   fmt=lambda v: f"{round(100 * (v - b.minimum) / span)} %")
        sc.connect("value-changed", lambda s: self._on_brightness(int(s.get_value())))
        c.append(setting_row("Luminosité", "Change tout de suite sur le clavier.", sc))
        if b.has_switch and st.get("light_on") is not None:
            sw = Gtk.Switch(active=st["light_on"])
            sw.connect("notify::active", lambda s, _p: self._write(
                "Éclairage", lambda: self.kb.set_light_on(s.get_active())))
            c.append(setting_row("Rétroéclairage allumé", None, sw))
        return c

    # ------------------------------------------------------------ colours and effects
    def _ctrl_changed(self, c):
        if c is self.ctrl and self.rgb_box.get_root() is not None:
            self._rebuild_rgb()

    def _status_text(self) -> str:
        c = self.ctrl
        if not c.config.managed:
            return "Le clavier utilise son propre éclairage."
        if not c.claimed:
            text = "Le clavier ne répond pas : l'éclairage sera appliqué dès qu'il se reconnecte."
            return text + (f" ({c.error})" if c.error else "")
        state = {c.ACTIVE: "actif", c.IDLE: "lumière baissée, le clavier n'est pas utilisé",
                 c.SLEEPING: "éteint jusqu'à la prochaine touche"}[c.state]
        text = f"Éclairage géré par Hidra : {state}."
        return text + (f" Dernière erreur : {c.error}" if c.error else "")

    def _rebuild_rgb(self):
        c = self.ctrl
        shape = (c.config.managed, len(c.zones))
        if shape == self._rgb_shape and hasattr(self, "rgb_status"):
            self.rgb_status.set_label(self._status_text())
            return
        self._rgb_shape = shape
        while (w := self.rgb_box.get_first_child()) is not None:
            self.rgb_box.remove(w)
        box = card(section("Couleurs et effets"), spacing=10)
        sw = Gtk.Switch(active=c.config.managed)
        sw.connect("notify::active", lambda s, _p: self._on_managed(s.get_active()))
        box.append(setting_row(
            "Hidra gère l'éclairage",
            "Hidra garde tes couleurs et baisse puis éteint l'éclairage quand tu n'utilises plus le clavier, "
            "comme G HUB. Pour ça, il reste ouvert en arrière-plan quand tu fermes la fenêtre et se lance tout "
            "seul à la connexion. Le bouton ⏻ de l'accueil le quitte complètement et rend au clavier son "
            "propre éclairage.", sw))
        self.rgb_status = label(self._status_text(), "hx-dim", wrap=True)
        box.append(self.rgb_status)
        if c.config.managed:
            if not c.zones:
                box.append(label("Lecture de l'éclairage du clavier…", "hx-dim"))
            for zone in c.zones:
                box.append(self._zone_editor(zone))
        self.rgb_box.append(box)

    def _on_managed(self, on):
        self.ctrl.set_managed(on)
        self._rebuild_rgb()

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
        custom = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False))
        rgba = Gdk.RGBA()
        rgba.parse("#" + eff.color)
        custom.set_rgba(rgba)
        for hexc in SWATCHES:
            b = Gtk.Button()
            b.add_css_class("hx-swatch")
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
        for w in (color_row, speed_row, dir_row):
            wrap.append(w)

        def visibility(eid):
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

    def _on_brightness(self, value):
        self._bri_pending = value
        if not self._bri_busy:
            self._bri_flush()

    def _bri_flush(self):
        value, self._bri_pending = self._bri_pending, None
        if value is None:
            self._bri_busy = False
            return
        self._bri_busy = True

        def after(_r=None):
            GLib.timeout_add(60, lambda: (self._bri_flush(), False)[1])

        def failed(e):
            self.win.toast(f"Luminosité : {e}")
            after()

        run_bg(lambda: self.kb.set_brightness(value), after, failed)

    # ------------------------------------------------------------ F keys
    def _fn_card(self, inverted):
        c = card(section("Touches F1 à F12"), spacing=10)
        seg = Segmented(["F1 à F12", "Multimédia"])
        seg.set_selected(1 if inverted else 0)
        hint = label("", "hx-dim", wrap=True)

        def describe(inv):
            hint.set_label("Les touches du haut font d'abord leur fonction multimédia (volume, lecture…). "
                           "Maintiens Fn pour avoir F1, F2…" if inv else
                           "Les touches du haut font F1, F2… Maintiens Fn pour leur fonction multimédia.")

        describe(inverted)

        def changed(_s, i):
            describe(bool(i))
            self._write("Touches F1 à F12", lambda: self.kb.set_fn_inverted(bool(i)))

        seg.connect("changed", changed)
        c.append(label("Ce que font les touches du haut quand tu appuies dessus sans Fn :", wrap=True))
        c.append(seg)
        c.append(hint)
        return c

    # ------------------------------------------------------------ game mode
    def _game_card(self, disabled):
        c = card(section("Touches désactivées"), spacing=4)
        c.append(label("Une touche activée ici ne fait plus rien, tout de suite et jusqu'à ce que tu la "
                       "réactives. Pratique en jeu.", "hx-dim", wrap=True))
        self._disabled = disabled
        for bit, title, sub in DISABLE_KEYS:
            if not self.kb.disable_mask & bit:
                continue
            sw = Gtk.Switch(active=bool(disabled & bit))
            sw.connect("notify::active", lambda s, _p, bit=bit: self._on_disable(bit, s.get_active()))
            c.append(setting_row(title, sub, sw))
        return c

    def _on_disable(self, bit, on):
        self._disabled = (self._disabled | bit) if on else (self._disabled & ~bit)
        mask = self._disabled
        self._write("Touches désactivées", lambda: self.kb.set_disabled_keys(mask))

    # ------------------------------------------------------------ profiles
    def _profiles_card(self, st):
        c = card(section("Profils du clavier"), spacing=10)
        if st["mode"] != MODE_ONBOARD:
            c.append(label("Le clavier est actuellement piloté par un logiciel (G HUB l'a peut-être laissé "
                           "comme ça) : ses profils M1, M2… sont mis de côté.", "hx-dim", wrap=True))
            b = button("Revenir aux profils du clavier", icon="edit-undo-symbolic",
                       on_click=lambda: self._write("Profils", self.kb.set_onboard_mode, self.reload))
            b.set_halign(Gtk.Align.START)
            c.append(b)
            return c
        seg = Segmented([f"M{i}" for i in range(1, self.kb.profile_count + 1)])
        seg.set_selected((st.get("profile") or 0) - 1)
        seg.connect("changed", lambda _s, i: self._write("Profil", lambda: self.kb.set_current_profile(i + 1)))
        c.append(label("Profil actif, comme avec les touches M du clavier :", wrap=True))
        c.append(seg)
        c.append(label("Le contenu des profils (macros, éclairage enregistré) n'est pas encore modifiable.",
                       "hx-dim", wrap=True))
        return c

    # ------------------------------------------------------------ report
    def _show_report(self):
        dialog = Adw.Dialog(title="Rapport du clavier", content_width=720, content_height=600)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_start=24, margin_end=24,
                       margin_top=8, margin_bottom=24)
        body.append(label("Ce rapport décrit le clavier (son nom, ce qu'il sait faire, ses réglages actuels). "
                          "Il ne contient rien de personnel. Copie-le et envoie-le par message.", "hx-dim",
                          wrap=True))
        text = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            top_margin=12, bottom_margin=12, left_margin=12, right_margin=12)
        text.add_css_class("hx-report")
        text.get_buffer().set_text("Lecture du clavier…")
        body.append(Gtk.ScrolledWindow(child=text, vexpand=True))
        actions = Gtk.Box(spacing=10, halign=Gtk.Align.END)
        copy = button("Copier le rapport", "hx-btn", "hx-primary")
        copy.set_sensitive(False)
        actions.append(copy)
        body.append(actions)
        view.set_content(body)
        dialog.set_child(view)

        def ready(report):
            text.get_buffer().set_text(report)
            copy.set_sensitive(True)

        def do_copy(_b):
            buf = text.get_buffer()
            data = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
            Gdk.Display.get_default().get_clipboard().set_content(
                Gdk.ContentProvider.new_for_bytes("text/plain;charset=utf-8", GLib.Bytes.new(data.encode())))
            self.win.toast("Rapport copié : colle-le dans un message")

        copy.connect("clicked", do_copy)
        run_bg(lambda: self.kb.report(__version__), ready,
               lambda e: text.get_buffer().set_text(f"Lecture impossible : {e}"))
        dialog.present(self.win)
