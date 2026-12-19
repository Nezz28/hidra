"""Mouse screen: sensitivity, buttons, lighting and onboard profiles."""

from __future__ import annotations

import subprocess

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from ..hidpp import HidppError
from ..keys import EVDEV_TO_HID, HID_TO_EVDEV, MODIFIER_EVDEV
from ..mouse import (
    CONSUMER, EFFECT_BREATHE, EFFECT_CYCLE, EFFECT_OFF, EFFECT_STATIC, EFFECTS, F_COLOR_LED, F_DPI,
    MODE_HOST, MODE_ONBOARD, MOUSE_BUTTONS, RATE_MS_TO_HZ, Action, LedEffect, Mouse, describe, same_action,
)
from .art import visual
from .. import __version__
from ..report import device_report
from .report_dialog import show_report
from .rgb_card import RgbCard
from .color_picker import ColorButton
from .widgets import (
    DpiSlider, LedPreview, Segmented, button, card, columns, label, run_bg, scale, scrolled, section,
    setting_row, wrap_row,
)

SWATCHES = ["1fb6ff", "2b5cff", "8a2bff", "ff2bd6", "ff2b2b", "ff8a1f", "ffd21f", "2bff6b", "ffffff"]

# Actions offered for a button, in plain groups. (action, short explanation)
ACTION_GROUPS = [
    ("Clics", [(Action.mouse(m), None) for m in MOUSE_BUTTONS]),
    ("Sensibilité (DPI)", [
        (Action.function(3), "monte d'un niveau"),
        (Action.function(4), "descend d'un niveau"),
        (Action.function(5), "passe au niveau suivant, en boucle"),
        (Action.function(6), "revient au niveau de démarrage"),
        (Action.function(7), "DPI bas tant que tu restes appuyé"),
    ]),
    ("Multimédia", [(Action.consumer(c), None) for c in CONSUMER]),
    ("Profils", [
        (Action.function(8), None), (Action.function(9), None),
        (Action.function(0x0A), "1 → 2 → … → 1"),
    ]),
    ("Défilement horizontal", [(Action.function(1), None), (Action.function(2), None)]),
    ("Autre", [
        (Action.function(0x0B), "donne une 2ᵉ fonction aux autres boutons tant que maintenu"),
        (Action.disabled(), "le bouton ne fait plus rien"),
    ]),
]

# The name of a physical button, guessed from what it does out of the box.
BUTTON_NAMES = {
    ("mouse", 0x0001): "Clic gauche",
    ("mouse", 0x0002): "Clic droit",
    ("mouse", 0x0004): "Molette (appui)",
    ("mouse", 0x0008): "Bouton latéral arrière",
    ("mouse", 0x0010): "Bouton latéral avant",
    ("function", 0x01): "Molette inclinée à gauche",
    ("function", 0x02): "Molette inclinée à droite",
    ("function", 0x03): "Bouton DPI +",
    ("function", 0x04): "Bouton DPI −",
    ("function", 0x05): "Bouton DPI",
    ("function", 0x07): "Bouton sniper",
    ("function", 0x08): "Bouton de profil",
    ("function", 0x09): "Bouton de profil",
    ("function", 0x0A): "Bouton de profil",
    ("function", 0x0B): "Bouton G-Shift",
}
# Where to find them on a G502
G502_IDS = {0xC08B, 0xC08D, 0xC332, 0xC07D, 0xC08E, 0xC09D, 0xC098}
G502_WHERE = {
    ("mouse", 0x0008): "sous le pouce, vers l'arrière",
    ("mouse", 0x0010): "sous le pouce, vers l'avant",
    ("function", 0x07): "sous le pouce, tout à l'avant",
    ("function", 0x03): "à gauche du clic gauche, celui du haut",
    ("function", 0x04): "à gauche du clic gauche, celui du bas",
    ("function", 0x0A): "derrière la molette",
    ("function", 0x01): "pousse la molette vers la gauche",
    ("function", 0x02): "pousse la molette vers la droite",
}


def key_label(hid_usage: int) -> str:
    """Name of the key at this physical position in the current keyboard layout."""
    evdev = HID_TO_EVDEV.get(hid_usage)
    display = Gdk.Display.get_default()
    if evdev is not None and display is not None:
        ok, _keys, keyvals = display.map_keycode(evdev + 8)
        if ok and keyvals:
            kv = keyvals[0]
            ch = Gdk.keyval_to_unicode(kv)
            if ch and chr(ch).isprintable() and not chr(ch).isspace():
                return chr(ch).upper()
            return Gdk.keyval_name(kv) or f"0x{hid_usage:02X}"
    return f"0x{hid_usage:02X}"


def solaar_running() -> bool:
    return subprocess.run(["pgrep", "-f", "bin/solaar"], capture_output=True).returncode == 0


def fmt_dpi(v: int) -> str:
    return f"{v:,}".replace(",", " ")


class MouseView(Gtk.Box):
    def __init__(self, window, mouse: Mouse, key: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = window
        self.key = key
        self.m = mouse
        self.profiles = []
        self.profile = None
        self.rom = None
        self.mode = None
        self.current = None
        self.sel = 0
        self._quiet = True
        self._live_timer = 0
        # live lighting preview: (software control before, {zone: effect before}) while previewing
        self._led_orig = None
        self._led_pending = {}
        self._led_busy = False
        self._led_restore_after = False
        self.connect("unrealize", lambda _w: self._led_restore(sync=True))

        self.append(self._build_top())
        if mouse.onboard:
            self.append(self._build_profile_bar())
        body = Gtk.Box(vexpand=True)
        self.append(body)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True)
        tabs = [("sens", "Sensibilité", "hidra-mouse-symbolic", self._build_sensitivity())]
        if mouse.onboard:
            tabs += [("buttons", "Boutons", "hidra-buttons-symbolic", self._build_buttons())]
        if mouse.onboard and mouse.led_zones:
            tabs += [("light", "Éclairage", "hidra-light-symbolic", self._build_lighting())]
        elif not mouse.led_zones:
            # newer mice (G502 X PLUS…) light up through RGB_EFFECTS instead of the onboard profiles
            app = window.get_application()
            ctrl = app.lighting.attach(key, mouse, "mouse")
            if ctrl is not None:
                tabs += [("light", "Éclairage", "hidra-light-symbolic", self._build_rgb(app, ctrl))]
        if mouse.onboard:
            tabs += [("settings", "Réglages", "hidra-settings-symbolic", self._build_settings())]
        body.append(self._build_rail(tabs))
        body.append(self.stack)
        self.append(self._build_savebar())
        run_bg(self._load, self._loaded, lambda e: self.win.toast(f"Lecture de la souris impossible : {e}"))

    # ================================================================ newer mice
    def _build_rgb(self, app, ctrl):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(label("Cette souris gère son éclairage avec une fonction plus récente que les profils "
                          "embarqués : prise en charge expérimentale.", "hx-dim", wrap=True))
        page.append(RgbCard(app, ctrl, "la souris"))
        return scrolled(page)

    def _show_report(self):
        m = self.m
        extra = [f"Profils embarqués compris par Hidra : {'oui' if m.onboard else 'non'}",
                 f"Zones d'éclairage (8070) : {m.led_zones or 'aucune'}"]
        show_report(self.win, lambda: device_report(m.dev, "souris", m.name, m.product_id,
                                                    getattr(m, "connection", "?"), __version__, extra),
                    "la souris")

    # ================================================================ layout
    def _build_top(self):
        top = Gtk.Box(spacing=20, margin_start=32, margin_end=32, margin_bottom=10)
        top.append(visual("mouse", 96, 72))
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
        names.append(label("SOURIS", "hx-kind"))
        names.append(label(self.m.name, "hx-title", ellipsize=Pango.EllipsizeMode.END))
        top.append(names)
        chips = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        if solaar_running():
            warn = label("⚠ Solaar est lancé", "hx-status-chip", "hx-warn")
            warn.set_tooltip_text("Solaar peut réappliquer ses propres réglages à la souris (mode des profils, DPI…).")
            chips.append(warn)
        report = button("Rapport", icon="edit-copy-symbolic", on_click=self._show_report)
        report.set_tooltip_text("Ce que la souris sait faire, à envoyer pour aider à ajouter ce qui manque")
        chips.append(report)
        self.mode_chip = label("…", "hx-status-chip")
        self.mode_chip.set_tooltip_text("Mode de fonctionnement — à changer dans l'onglet Réglages")
        chips.append(self.mode_chip)
        top.append(chips)
        return top

    def _build_profile_bar(self):
        bar = Gtk.Box(spacing=10, margin_start=32, margin_end=32, margin_bottom=16)
        bar.add_css_class("hx-profilebar")
        bar.append(label("PROFILS", "hx-section", valign=Gtk.Align.CENTER, margin_end=8))
        self.pills_box = wrap_row(spacing=8)
        self.pills_box.set_hexpand(True)
        bar.append(self.pills_box)
        self.pills_hint = label("", "hx-dim", valign=Gtk.Align.CENTER, wrap=True, xalign=1, max_width_chars=30)
        bar.append(self.pills_hint)
        self.pills = []
        return bar

    def _refresh_pills(self):
        while (c := self.pills_box.get_first_child()) is not None:
            self.pills_box.remove(c)
        self.pills = []
        group = None
        for i, p in enumerate(self.profiles):
            b = Gtk.ToggleButton()
            b.add_css_class("hx-pill")
            inner = Gtk.Box(spacing=8)
            active = self.mode == MODE_ONBOARD and p.sector == self.current
            dot = label("●", "hx-accent" if active else "hx-dim")
            dot.set_tooltip_text("Profil actif dans la souris" if active else None)
            inner.append(dot)
            inner.append(label(f"{i + 1}", "hx-pill-num"))
            if p.name:
                inner.append(label(p.name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=14))
            b.set_child(inner)
            if group:
                b.set_group(group)
            else:
                group = b
            b.set_active(p is self.profile)
            b.connect("toggled", lambda b, i=i: b.get_active() and self._select_profile(i))
            self.pills_box.append(b)
            self.pills.append(b)
        self.pills_hint.set_label("Cliquer un profil l'active et l'ouvre" if self.mode == MODE_ONBOARD else
                                  "Profils ignorés en contrôle logiciel : édition seulement")

    def _build_rail(self, tabs):
        rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        rail.add_css_class("hx-rail")
        first = None
        self.rail_buttons = {}
        for name, title, icon, page in tabs:
            self.stack.add_named(page, name)
            b = Gtk.ToggleButton()
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            img = Gtk.Image(icon_name=icon, pixel_size=26)
            inner.append(img)
            inner.append(label(title.upper(), xalign=0.5))
            b.set_child(inner)
            if first:
                b.set_group(first)
            else:
                first = b
                b.set_active(True)
            b.connect("toggled", lambda b, n=name: b.get_active() and self.stack.set_visible_child_name(n))
            rail.append(b)
            self.rail_buttons[name] = b
        self.stack.connect("notify::visible-child-name",
                           lambda s, _p: self.rail_buttons[s.get_visible_child_name()].set_active(True))
        return rail

    def _build_savebar(self):
        self.savebar = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        bar = Gtk.Box(spacing=12)
        bar.add_css_class("hx-savebar")
        self.save_label = label("Modifications non enregistrées", hexpand=True)
        bar.append(self.save_label)
        bar.append(button("Annuler", on_click=self._revert))
        self.save_btn = button("Enregistrer dans la souris", "hx-primary", on_click=self._save)
        bar.append(self.save_btn)
        self.savebar.set_child(bar)
        return self.savebar

    # ----------------------------------------------------------- sensitivity
    def _build_sensitivity(self):
        m = self.m
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        head = Gtk.Box(spacing=12)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.END)
        left.append(section("Sensibilité (DPI)"))
        left.append(label("Fais glisser les paliers, ou clique sur un palier pour l'essayer tout de suite.",
                          "hx-dim", wrap=True))
        head.append(left)
        readout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.END)
        big = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.big_value = label("—", "hx-big", xalign=1)
        big.append(self.big_value)
        unit = label("DPI", "hx-unit")
        unit.set_valign(Gtk.Align.BASELINE)
        big.append(unit)
        readout.append(big)
        self.big_caption = label("", "hx-dim", xalign=1)
        readout.append(self.big_caption)
        head.append(readout)

        self.slider = DpiSlider(m.dpi_min, m.dpi_max, m.dpi_step)
        self.slider.connect("level-selected", self._on_slider_select)
        self.slider.connect("level-changed", self._on_slider_change)
        self.slider.connect("level-released", self._on_slider_release)

        self.chips_box = wrap_row()
        tools = wrap_row()
        tools.append(label("Niveau sélectionné", "hx-dim", valign=Gtk.Align.CENTER, margin_end=4))
        self.value_spin = Gtk.SpinButton.new_with_range(m.dpi_min, m.dpi_max, m.dpi_step)
        self.value_spin.set_size_request(130, -1)
        self.value_spin.connect("value-changed", self._on_spin)
        tools.append(self.value_spin)
        self.btn_default = button("Définir au démarrage", on_click=self._make_default)
        self.btn_shift = button("Définir comme sniper", on_click=self._make_shift)
        self.btn_remove = button("Supprimer", icon="user-trash-symbolic", on_click=self._remove_level)
        tools.append(self.btn_default)
        tools.append(self.btn_shift)
        tools.append(self.btn_remove)
        self.btn_default.set_tooltip_text("La souris démarre sur ce niveau")
        self.btn_shift.set_tooltip_text("Niveau utilisé tant que le bouton sniper est maintenu")
        legend = label("", "hx-dim", wrap=True)
        legend.set_markup('<span color="#1fb6ff">●</span> niveau normal     '
                          '<span color="#ff8a1f">●</span> niveau sniper (maintenir le bouton)     '
                          '<span color="#1fb6ff">•</span> sous un palier : niveau au démarrage')
        page.append(card(head, self.slider, legend, self.chips_box, tools, spacing=16))

        self.rate_seg = Segmented([f"{RATE_MS_TO_HZ[ms]} Hz" for ms in m.rates_ms])
        self.rate_seg.connect("changed", self._on_rate)
        rate = card(section("Fréquence d'interrogation"),
                    label("Nombre de fois par seconde où la souris envoie sa position. 1000 Hz est le plus réactif.",
                          "hx-dim", wrap=True),
                    self.rate_seg)
        page.append(rate)
        if not m.rates_ms:
            rate.set_sensitive(False)
        return scrolled(page)

    # --------------------------------------------------------------- buttons
    def _build_buttons(self):
        """Buttons on the left, what the selected one does on the right."""
        self.btn_sel = 0
        self.btn_rows = []
        page = columns(spacing=18, min_column=300, first_natural=True)
        page.set_margin_top(2)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, width_request=300)
        left.append(section("Boutons de la souris"))
        left.append(label("Choisis un bouton, puis ce qu'il doit faire.", "hx-dim", wrap=True))
        self.btn_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.btn_list.add_css_class("hx-btnlist")
        for i in range(self.m.onboard.button_count):
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
            box.append(label(f"{i + 1}", "hx-num", xalign=0.5, valign=Gtk.Align.CENTER))
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
            name = label(f"Bouton {i + 1}", "hx-strong", ellipsize=Pango.EllipsizeMode.END)
            action = label("—", "hx-dim", ellipsize=Pango.EllipsizeMode.END)
            texts.append(name)
            texts.append(action)
            box.append(texts)
            dot = label("modifié", "hx-badge-mod", valign=Gtk.Align.CENTER, visible=False)
            box.append(dot)
            row.set_child(box)
            self.btn_list.append(row)
            self.btn_rows.append(dict(name=name, action=action, dot=dot))
        self.btn_list.connect("row-selected", self._on_button_row)
        left.append(self.btn_list)
        page.append(left)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, hexpand=True)
        right.add_css_class("hx-card")
        head = Gtk.Box(spacing=12)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        self.btn_title = label("", "hx-title-sm", wrap=True)
        self.btn_where = label("", "hx-dim", wrap=True)
        self.btn_now = label("", wrap=True, use_markup=True)
        titles.append(self.btn_title)
        titles.append(self.btn_where)
        titles.append(self.btn_now)
        head.append(titles)
        self.btn_reset = button("Remettre l'action d'origine", icon="edit-undo-symbolic",
                                on_click=lambda: self.rom and self._set_button(self.btn_sel, self.rom.button(self.btn_sel)))
        self.btn_reset.set_valign(Gtk.Align.START)
        head.append(self.btn_reset)
        right.append(head)
        right.append(label("QUE DOIT FAIRE CE BOUTON ?", "hx-section", margin_top=4))

        self.action_tiles = []
        key_tile = Gtk.Button(focus_on_click=False)
        key_tile.add_css_class("hx-tile")
        key_tile.add_css_class("hx-tile-wide")
        kb = Gtk.Box(spacing=12)
        kb.append(Gtk.Image(icon_name="input-keyboard-symbolic", pixel_size=20))
        kt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.key_tile_title = label("Touche ou raccourci clavier…", "hx-strong", wrap=True)
        kt.append(self.key_tile_title)
        kt.append(label("Appuie sur la touche voulue, par exemple Ctrl + C ou F5", "hx-dim", wrap=True))
        kb.append(kt)
        key_tile.set_child(kb)
        key_tile.connect("clicked", lambda _b: self._capture_key(self.btn_sel))
        self.key_tile = key_tile
        right.append(self._tile_group("Clavier", [key_tile]))

        for title, actions in ACTION_GROUPS:
            tiles = []
            for action, hint in actions:
                t = Gtk.Button(focus_on_click=False)
                t.add_css_class("hx-tile")
                inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                inner.append(label(describe(action), "hx-strong", wrap=True))
                if hint:
                    inner.append(label(hint, "hx-dim", wrap=True))
                t.set_child(inner)
                t.connect("clicked", lambda _b, a=action: self._set_button(self.btn_sel, a))
                tiles.append(t)
                self.action_tiles.append((action, t))
            right.append(self._tile_group(title, tiles))
        page.append(right)
        GLib.idle_add(lambda: (self.btn_list.select_row(self.btn_list.get_row_at_index(0)), False)[1])
        return scrolled(page)

    @staticmethod
    def _tile_group(title, tiles):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(label(title, "hx-group-title"))
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=8, row_spacing=8,
                           min_children_per_line=1, max_children_per_line=3, homogeneous=True)
        for t in tiles:
            flow.append(Gtk.FlowBoxChild(child=t, focusable=False))
        box.append(flow)
        return box

    def _button_name(self, i):
        rom = self.rom.button(i) if self.rom else None
        if rom is None:
            return f"Bouton {i + 1}", ""
        key = (rom.kind, rom.value)
        where = G502_WHERE.get(key, "") if self.m.product_id in G502_IDS else ""
        return BUTTON_NAMES.get(key, f"Bouton {i + 1}"), where

    def _on_button_row(self, _list, row):
        if row is None:
            return
        self.btn_sel = row.get_index()
        self._update_action_panel()

    def _build_lighting(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.led_ui = []
        if self.m.dev.has(F_COLOR_LED):
            page.append(label("Aperçu en direct sur la souris. Rien n'est écrit dans sa mémoire avant "
                              "« Enregistrer dans la souris » ; « Annuler » remet l'éclairage d'avant.",
                              "hx-dim", wrap=True))
        for z, zone in enumerate(self.m.led_zones):
            preview = LedPreview(170)
            controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True)
            head = Gtk.Box()
            head.append(label(f"Zone « {zone} »", "hx-h2", hexpand=True))
            if z == 0 and len(self.m.led_zones) > 1:
                head.append(button("Copier sur toutes les zones", on_click=self._copy_leds))
            controls.append(head)
            seg = Segmented([lbl for _, lbl in EFFECTS])
            seg.connect("changed", lambda _s, _i, z=z: self._on_led(z))
            controls.append(seg)

            colors = Gtk.Box(spacing=8)
            swatches = []
            for hexc in SWATCHES:
                b = Gtk.Button()
                b.add_css_class("hx-swatch")
                b.set_valign(Gtk.Align.CENTER)
                prov = Gtk.CssProvider()
                prov.load_from_string(f"button {{ background: #{hexc}; }}")
                b.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_USER + 200)
                b.connect("clicked", lambda _b, h=hexc, z=z: self._pick_color(z, h))
                b.hexc = hexc
                colors.append(b)
                swatches.append(b)
            custom = ColorButton()
            custom.connect("notify::rgba", lambda *_a, z=z: self._on_led(z))
            colors.append(custom)
            color_row = setting_row("Couleur", None, colors)

            speed = scale(1, 20, 0.5, 5, digits=1, fmt=lambda v: f"{v:.1f} s")
            speed.connect("value-changed", lambda *_a, z=z: self._on_led(z))
            speed_row = setting_row("Durée d'un cycle", None, speed)
            bright = scale(1, 100, 1, 100, fmt=lambda v: f"{int(v)} %")
            bright.connect("value-changed", lambda *_a, z=z: self._on_led(z))
            bright_row = setting_row("Luminosité", None, bright)
            for w in (color_row, speed_row, bright_row):
                controls.append(w)
            preview.set_halign(Gtk.Align.CENTER)
            c = card(columns(preview, controls, spacing=28, min_column=420, first_natural=True))
            page.append(c)
            self.led_ui.append(dict(preview=preview, seg=seg, swatches=swatches, custom=custom, speed=speed,
                                    bright=bright, color_row=color_row, speed_row=speed_row, bright_row=bright_row))
        return scrolled(page)

    # -------------------------------------------------------------- profiles
    def _build_settings(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.name_entry = Gtk.Entry(placeholder_text="Sans nom", max_length=23, width_chars=24)
        self.name_entry.connect("changed", self._on_name)
        self.settings_title = label("Profil", "hx-h2")
        page.append(card(section("Profil sélectionné"),
                         setting_row("Nom du profil", "Affiché dans la barre des profils", self.name_entry),
                         setting_row("Réglages d'usine", "Remet ce profil comme à la sortie de la boîte "
                                     "(à enregistrer ensuite)",
                                     button("Restaurer", icon="edit-undo-symbolic", on_click=self._factory_reset)),
                         spacing=4))
        choices = columns(spacing=14, min_column=280)
        self.choice_onboard = self._choice("hidra-memory-symbolic", "Mémoire embarquée (recommandé)",
                                           "Les profils sont stockés dans la souris : ils marchent sur n'importe "
                                           "quel PC, même sans Hidra.", MODE_ONBOARD)
        self.choice_host = self._choice("hidra-computer-symbolic", "Contrôle logiciel",
                                        "La souris applique seulement les réglages envoyés en direct par "
                                        "l'ordinateur. Les profils sont ignorés.", MODE_HOST)
        choices.append(self.choice_onboard)
        choices.append(self.choice_host)
        page.append(card(section("Mode de fonctionnement"), choices))
        return scrolled(page)

    def _factory_reset(self):
        p = self.profile
        if p is None or p.sector >= 0x100:
            return
        n = self.profiles.index(p) + 1

        def done(rom):
            if rom is None:
                self.win.toast("Profil d'usine introuvable")
                return
            p.raw[:-2] = rom.raw[:-2]
            self._show(p)
            for z in range(len(self.m.led_zones)):
                self._led_live(z, p.led(z))
            self.win.toast("Réglages d'usine chargés : clique sur « Enregistrer » pour les écrire")

        run_bg(lambda: self.m.read_rom_profile(n), done, lambda e: self.win.toast(f"Erreur : {e}"))

    def _choice(self, icon, title, desc, mode):
        b = Gtk.Button()
        b.add_css_class("hx-choice")
        box = Gtk.Box(spacing=14)
        box.append(Gtk.Image(icon_name=icon, pixel_size=32, valign=Gtk.Align.START))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        t.append(label(title, "hx-h2", wrap=True))
        t.append(label(desc, "hx-dim", wrap=True))
        box.append(t)
        b.set_child(box)
        b.connect("clicked", lambda _b: self._set_mode(mode))
        return b

    # ================================================================= data
    def _load(self):
        m = self.m
        s = {"dpi": m.get_dpi() if m.dev.has(F_DPI) else None, "rate": m.get_rate() if m.rates_ms else None}
        if m.onboard:
            s["mode"] = m.get_mode()
            s["current"] = m.get_current_profile()
            s["profiles"] = m.read_profiles()
            s["rom"] = m.read_rom_profile()
        return s

    def _loaded(self, s):
        self._quiet = True
        self.live_dpi = s["dpi"]
        if not self.m.onboard:
            # no profiles: a single live level
            self.slider.set_levels([s["dpi"] or self.m.dpi_min, 0, 0, 0, 0], 0, 0, -1)
            self._update_level_ui()
            if s["rate"] in self.m.rates_ms:
                self.rate_seg.set_selected(self.m.rates_ms.index(s["rate"]))
            self.mode_chip.set_label("Contrôle en direct")
            self._quiet = False
            return
        self.profiles, self.rom = s["profiles"], s["rom"]
        self.mode, self.current = s["mode"], s["current"]
        sectors = [p.sector for p in self.profiles]
        start = sectors.index(self.current) if self.current in sectors else 0
        self.profile = self.profiles[start] if self.profiles else None
        self._show(self.profile)
        self._update_mode_ui()
        self._quiet = False

    def _refresh_profile_names(self):
        self._refresh_pills()

    @staticmethod
    def _profile_label(i, p):
        text = f"Profil {i + 1}"
        if p.name:
            text += f" · {p.name}"
        if p.sector >= 0x100:
            text += " (usine)"
        return text

    def _update_mode_ui(self):
        onboard = self.mode == MODE_ONBOARD
        self.mode_chip.set_label("Mémoire embarquée" if onboard else "Contrôle logiciel")
        for b, on in ((self.choice_onboard, onboard), (self.choice_host, not onboard)):
            (b.add_css_class if on else b.remove_css_class)("hx-current")
        self._refresh_pills()

    def _show(self, p):
        self.profile = p
        if p is None:
            return
        was = self._quiet
        self._quiet = True
        dpis = p.dpis
        self.sel = p.default_dpi_index if dpis[min(p.default_dpi_index, 4)] else next(
            (i for i, v in enumerate(dpis) if v), 0)
        self.slider.set_levels(dpis, self.sel, p.default_dpi_index, p.shift_dpi_index)
        self._update_level_ui()
        if p.report_rate in self.m.rates_ms:
            self.rate_seg.set_selected(self.m.rates_ms.index(p.report_rate))
        self.name_entry.set_text(p.name)
        self._update_buttons()
        for z in range(len(getattr(self, "led_ui", []))):
            self._show_led(z)
        self.name_entry.set_sensitive(p.sector < 0x100)
        self._quiet = was
        self._refresh_pills()
        self._dirty()

    def _dirty(self):
        dirty = bool(self.profile and self.profile.dirty)
        if self.profile:
            i = self.profiles.index(self.profile)
            self.save_label.set_label(f"Modifications non enregistrées sur « {self._profile_label(i, self.profile)} »")
        self.savebar.set_reveal_child(dirty)

    # ========================================================== sensitivity
    def _levels(self):
        return self.slider.levels

    def _update_level_ui(self):
        levels = self._levels()
        v = levels[self.sel] if self.sel < len(levels) else 0
        self.big_value.set_label(fmt_dpi(v) if v else "—")
        tags = [f"Niveau {self.sel + 1}"]
        if self.sel == self.slider.default:
            tags.append("au démarrage")
        if self.sel == self.slider.shift:
            tags.append("sniper")
        self.big_caption.set_label(" · ".join(tags))
        was = self._quiet
        self._quiet = True
        self.value_spin.set_value(v or self.m.dpi_min)
        self._quiet = was
        # chips (rebuilt quietly: set_active must not re-enter _select_level)
        self._quiet = True
        while (c := self.chips_box.get_first_child()) is not None:
            self.chips_box.remove(c)
        group = None
        for i, val in enumerate(levels):
            if not val:
                continue
            b = Gtk.ToggleButton()
            b.add_css_class("hx-chip")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            inner.append(label(f"NIVEAU {i + 1}", "hx-section", xalign=0))
            inner.append(label(fmt_dpi(val), "hx-chip-value", xalign=0))
            badges = Gtk.Box(spacing=4)
            if i == self.slider.default:
                badges.append(label("DÉMARRAGE", "hx-badge"))
            if i == self.slider.shift:
                badges.append(label("SNIPER", "hx-badge", "hx-badge-warn"))
            inner.append(badges)
            b.set_child(inner)
            if group:
                b.set_group(group)
            else:
                group = b
            b.set_active(i == self.sel)
            b.connect("toggled", lambda b, i=i: b.get_active() and self._select_level(i))
            self.chips_box.append(b)
        count = sum(1 for v in levels if v)
        if count < 5 and self.m.onboard:
            add = Gtk.Button()
            add.add_css_class("hx-chip")
            add.set_child(label("+  Ajouter\nun niveau", "hx-dim", xalign=0.5))
            add.connect("clicked", lambda _b: self._add_level())
            self.chips_box.append(add)
        self._quiet = was
        has_profile = self.profile is not None and self.profile.sector < 0x100
        self.btn_default.set_sensitive(has_profile and self.sel != self.slider.default)
        self.btn_shift.set_sensitive(has_profile and self.sel != self.slider.shift)
        self.btn_remove.set_sensitive(has_profile and count > 1)

    def _select_level(self, i):
        if self._quiet:
            return
        self.sel = i
        self.slider.selected = i
        self.slider.queue_draw()
        self._update_level_ui()
        self._live_dpi(self._levels()[i])

    def _on_slider_select(self, _s, i):
        self.sel = i
        self._update_level_ui()
        self._live_dpi(self._levels()[i])

    def _on_slider_change(self, _s, i, v):
        self.sel = i
        self.big_value.set_label(fmt_dpi(v))
        if self.profile:
            self.profile.set_dpi(i, v)
            self._dirty()
        self._quiet = True
        self.value_spin.set_value(v)
        self._quiet = False

    def _on_slider_release(self, _s, i):
        if self.profile:
            self._sort_levels()
        self._update_level_ui()
        self._live_dpi(self._levels()[self.sel], now=True)

    def _on_spin(self, spin):
        if self._quiet:
            return
        v = int(spin.get_value())
        self.slider.levels[self.sel] = v
        self.slider.queue_draw()
        if self.profile:
            self.profile.set_dpi(self.sel, v)
            self._dirty()
        self.big_value.set_label(fmt_dpi(v))
        self._live_dpi(v)

    def _live_dpi(self, v, now=False):
        if not v or not self.m.dev.has(F_DPI):
            return
        if self._live_timer:
            GLib.source_remove(self._live_timer)
            self._live_timer = 0

        def fire():
            self._live_timer = 0
            run_bg(lambda: self.m.set_dpi(int(v)), None, lambda e: self.win.toast(f"DPI : {e}"))
            return False

        if now:
            fire()
        else:
            self._live_timer = GLib.timeout_add(150, fire)

    def _sort_levels(self):
        """Keep levels ascending and packed to the left, like the factory profiles."""
        p = self.profile
        levels = p.dpis
        order = sorted((i for i, v in enumerate(levels) if v), key=lambda i: levels[i])
        order += [i for i, v in enumerate(levels) if not v]
        remap = {old: new for new, old in enumerate(order)}
        for new, old in enumerate(order):
            p.set_dpi(new, levels[old])
        p.default_dpi_index = remap.get(p.default_dpi_index, 0)
        p.shift_dpi_index = remap.get(p.shift_dpi_index, 0)
        self.sel = remap.get(self.sel, 0)
        self.slider.set_levels(p.dpis, self.sel, p.default_dpi_index, p.shift_dpi_index)
        self._dirty()

    def _make_default(self):
        self.profile.default_dpi_index = self.sel
        self.slider.default = self.sel
        self.slider.queue_draw()
        self._update_level_ui()
        self._dirty()

    def _make_shift(self):
        self.profile.shift_dpi_index = self.sel
        self.slider.shift = self.sel
        self.slider.queue_draw()
        self._update_level_ui()
        self._dirty()

    def _add_level(self):
        p = self.profile
        if p is None:
            return
        levels = p.dpis
        free = next((i for i, v in enumerate(levels) if not v), None)
        if free is None:
            return
        top = max(levels) or 800
        v = min(self.m.dpi_max, top * 2 if top * 2 <= self.m.dpi_max else top + self.m.dpi_step)
        if v in levels:
            v = max(self.m.dpi_min, min(levels[i] for i in range(5) if levels[i]) // 2)
        p.set_dpi(free, v)
        self.sel = free
        self._sort_levels()
        self._update_level_ui()
        self._live_dpi(p.dpis[self.sel], now=True)

    def _remove_level(self):
        p = self.profile
        if p is None or sum(1 for v in p.dpis if v) <= 1:
            return
        removed = self.sel
        p.set_dpi(removed, 0)
        if p.default_dpi_index == removed:
            p.default_dpi_index = next(i for i, v in enumerate(p.dpis) if v)
        if p.shift_dpi_index == removed:
            p.shift_dpi_index = next(i for i, v in enumerate(p.dpis) if v)
        self.sel = p.default_dpi_index
        self._sort_levels()
        self._update_level_ui()

    def _on_rate(self, _seg, i):
        if self._quiet:
            return
        ms = self.m.rates_ms[i]
        if self.profile:
            self.profile.report_rate = ms
            self._dirty()
        run_bg(lambda: self.m.set_rate(ms), None, lambda e: self.win.toast(f"Fréquence : {e}"))

    # ============================================================== buttons
    def _update_buttons(self):
        if not self.profile or not hasattr(self, "btn_rows"):
            return
        for i, row in enumerate(self.btn_rows):
            name, _where = self._button_name(i)
            row["name"].set_label(name)
            current = self.profile.button(i)
            modified = self.rom is not None and not same_action(current, self.rom.button(i))
            row["action"].set_label(describe(current, key_label) if modified else "action d'origine")
            row["dot"].set_visible(modified)
        self._update_action_panel()

    def _update_action_panel(self):
        if not self.profile or not hasattr(self, "btn_title"):
            return
        i = self.btn_sel
        name, where = self._button_name(i)
        current = self.profile.button(i)
        rom = self.rom.button(i) if self.rom else None
        self.btn_title.set_label(f"{name}  ·  bouton {i + 1}")
        self.btn_where.set_label(where)
        self.btn_where.set_visible(bool(where))
        now = GLib.markup_escape_text(describe(current, key_label))
        if rom is not None and same_action(current, rom):
            self.btn_now.set_markup(f"Fait actuellement : <b>{now}</b>  <span alpha='60%'>(action d'origine)</span>")
        else:
            orig = GLib.markup_escape_text(describe(rom, key_label)) if rom is not None else "?"
            self.btn_now.set_markup(f"Fait actuellement : <b>{now}</b>  <span alpha='60%'>(à l'origine : {orig})</span>")
        self.btn_reset.set_visible(rom is not None and not same_action(current, rom))
        for action, tile in self.action_tiles:
            (tile.add_css_class if same_action(action, current) else tile.remove_css_class)("hx-current")
        if current.kind == "key":
            self.key_tile.add_css_class("hx-current")
            self.key_tile_title.set_label(f"Raccourci : {describe(current, key_label)}  (changer…)")
        else:
            self.key_tile.remove_css_class("hx-current")
            self.key_tile_title.set_label("Touche ou raccourci clavier…")

    def _set_button(self, i, action):
        if not self.profile or self.profile.sector >= 0x100:
            self.win.toast("Les profils d'usine ne sont pas modifiables")
            return
        self.profile.set_button(i, action)
        self._update_buttons()
        self._dirty()

    def _capture_key(self, i):
        dialog = Adw.AlertDialog(heading="Raccourci clavier",
                                 body="Appuie sur la touche ou la combinaison que ce bouton doit envoyer "
                                      "(par exemple Ctrl + C).")
        dialog.add_response("cancel", "Annuler")
        result = {}
        ctrl = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def on_key(_c, _keyval, keycode, state):
            evdev = keycode - 8
            if evdev in MODIFIER_EVDEV:
                return False
            hid = EVDEV_TO_HID.get(evdev)
            if hid is None:
                dialog.set_body("Cette touche n'est pas prise en charge, essaie une autre.")
                return True
            mods = 0
            for mask, bit in ((Gdk.ModifierType.CONTROL_MASK, 0x01), (Gdk.ModifierType.SHIFT_MASK, 0x02),
                              (Gdk.ModifierType.ALT_MASK, 0x04), (Gdk.ModifierType.SUPER_MASK, 0x08)):
                if state & mask:
                    mods |= bit
            result["action"] = Action.key(hid, mods)
            dialog.close()
            return True

        ctrl.connect("key-pressed", on_key)
        dialog.add_controller(ctrl)
        dialog.connect("closed", lambda _d: "action" in result and self._set_button(i, result["action"]))
        dialog.present(self.win)

    # ============================================================= lighting
    def _show_led(self, z):
        ui = self.led_ui[z]
        led = self.profile.led(z)
        ids = [e for e, _ in EFFECTS]
        ui["seg"].set_selected(ids.index(led.effect) if led.known else -1)
        rgba = Gdk.RGBA()
        r, g, b = led.color
        rgba.red, rgba.green, rgba.blue, rgba.alpha = r / 255, g / 255, b / 255, 1
        ui["custom"].set_rgba(rgba)
        ui["speed"].set_value(led.period / 1000)
        ui["bright"].set_value(led.intensity)
        self._led_visibility(z, led)

    def _led_visibility(self, z, led):
        ui = self.led_ui[z]
        ui["color_row"].set_visible(led.effect in (EFFECT_STATIC, EFFECT_BREATHE))
        ui["speed_row"].set_visible(led.effect in (EFFECT_BREATHE, EFFECT_CYCLE))
        ui["bright_row"].set_visible(led.effect in (EFFECT_BREATHE, EFFECT_CYCLE))
        hexc = "%02x%02x%02x" % led.color
        for b in ui["swatches"]:
            (b.add_css_class if b.hexc == hexc else b.remove_css_class)("hx-current")
        ui["preview"].set_effect(led.effect, led.color, led.period, led.intensity)

    def _pick_color(self, z, hexc):
        rgba = Gdk.RGBA()
        rgba.parse("#" + hexc)
        self.led_ui[z]["custom"].set_rgba(rgba)  # triggers _on_led

    def _on_led(self, z):
        if self._quiet or not self.profile:
            return
        ui = self.led_ui[z]
        i = ui["seg"].get_selected()
        if i < 0:
            return
        rgba = ui["custom"].get_rgba()
        color = (round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255))
        led = LedEffect.build(EFFECTS[i][0], color, ui["speed"].get_value() * 1000, ui["bright"].get_value())
        self.profile.set_led(z, led)
        self._led_visibility(z, led)
        self._dirty()
        self._led_live(z, led)

    # ------------------------------------------------------------ live lighting
    def _led_live(self, z, led):
        """Show an effect on the mouse right away; the profile is only written by « Enregistrer »."""
        if not self.m.dev.has(F_COLOR_LED) or not led.known:
            return
        self._led_pending[z] = LedEffect(bytearray(led.raw))
        self._led_flush()

    def _led_flush(self):
        if self._led_busy or not self._led_pending:
            return
        self._led_busy = True

        def work():
            if self._led_orig is None:
                software = self.m.get_led_control()
                before = {}
                for zone in range(len(self.m.led_zones)):
                    try:
                        before[zone] = self.m.read_live_led(zone)
                    except HidppError:
                        before[zone] = None
                self._led_orig = (software, before)
                if not software:
                    self.m.set_led_control(True)
            while self._led_pending:  # only the latest effect of each zone is sent
                zone, led = self._led_pending.popitem()
                self.m.set_live_led(zone, led)

        def done(_):
            self._led_busy = False
            if self._led_restore_after:
                self._led_restore_after = False
                self._led_restore()
            else:
                self._led_flush()

        def failed(e):
            self._led_busy = False
            self._led_pending.clear()
            self.win.toast(f"Éclairage : {e}")

        run_bg(work, done, failed)

    def _led_restore(self, sync=False):
        """Put back the lighting shown before the preview."""
        self._led_pending.clear()
        if self._led_busy and not sync:
            self._led_restore_after = True
            return
        orig, self._led_orig = self._led_orig, None
        if orig is None:
            return
        software, before = orig

        def work():
            if software:
                for zone, led in before.items():
                    if led is not None:
                        self.m.set_live_led(zone, led)
            else:
                self.m.set_led_control(False)  # back to the profile's own lighting

        if sync:
            try:
                work()
            except (HidppError, OSError):
                pass
        else:
            run_bg(work, None, lambda e: self.win.toast(f"Éclairage : {e}"))

    def _led_commit(self):
        """After saving: keep what was previewed, and give the LEDs back to the profile if they were."""
        orig, self._led_orig = self._led_orig, None
        if orig is not None and not orig[0]:
            run_bg(lambda: self.m.set_led_control(False), None, lambda e: self.win.toast(f"Éclairage : {e}"))

    def _copy_leds(self):
        if not self.profile:
            return
        led = self.profile.led(0)
        self._quiet = True
        for z in range(1, len(self.led_ui)):
            self.profile.set_led(z, LedEffect(bytearray(led.raw)))
            self._show_led(z)
            self._led_live(z, led)
        self._quiet = False
        self._dirty()

    # ============================================================= profiles
    def _select_profile(self, i):
        if self._quiet or not self.profiles:
            return
        p = self.profiles[i]
        if p is self.profile:
            return
        if self.profile and self.profile.dirty:
            self.win.toast("Enregistre ou annule d'abord tes modifications")
            GLib.idle_add(lambda: (self._refresh_pills(), False)[1])
            return
        self._show(p)
        if self.mode == MODE_ONBOARD:
            def done(_):
                self.current = p.sector
                self._refresh_pills()
                self._live_dpi(p.dpis[p.default_dpi_index], now=False)

            run_bg(lambda: self.m.set_current_profile(p.sector), done, lambda e: self.win.toast(f"Profil : {e}"))

    def _on_name(self, entry):
        if self._quiet or not self.profile:
            return
        self.profile.name = entry.get_text()
        self._dirty()

    def _set_mode(self, mode):
        if mode == self.mode:
            return
        p = self.profile

        def work():
            self.m.set_mode(mode)
            if mode == MODE_ONBOARD and p is not None:
                self.m.set_current_profile(p.sector)
            return self.m.get_current_profile()

        def done(current):
            self.mode, self.current = mode, current
            self._update_mode_ui()
            self.win.toast("Mémoire embarquée activée" if mode == MODE_ONBOARD else "Contrôle logiciel activé")

        run_bg(work, done, lambda e: self.win.toast(f"Mode : {e}"))

    # ================================================================= save
    def _revert(self):
        self._led_restore()
        if self.profile:
            self.profile.revert()
            self._show(self.profile)

    def _save(self):
        p, m = self.profile, self.m
        if p is None:
            return
        for i, v in enumerate(p.dpis):
            if v:
                p.set_dpi(i, max(m.dpi_min, min(m.dpi_max, round(v / m.dpi_step) * m.dpi_step)))
        dpis = p.dpis
        if not any(dpis):
            self.win.toast("Il faut au moins un niveau de DPI")
            return
        if not dpis[p.default_dpi_index] or not dpis[p.shift_dpi_index]:
            self.win.toast("Le niveau au démarrage et le niveau sniper doivent avoir une valeur")
            return
        self.save_btn.set_sensitive(False)

        def done(_):
            self.save_btn.set_sensitive(True)
            self.win.toast("Profil enregistré dans la souris ✓")
            self._led_commit()
            self._refresh_profile_names()
            self._show(p)

        def failed(e):
            self.save_btn.set_sensitive(True)
            self.win.toast(f"Échec de l'enregistrement : {e}")

        run_bg(lambda: m.save_profile(p), done, failed)
