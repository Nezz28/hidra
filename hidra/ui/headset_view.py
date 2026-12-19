"""Headset screen, backed by HeadsetControl."""

from __future__ import annotations

import json
from pathlib import Path

from gi.repository import Adw, Gdk, GLib, Gtk

from .. import eq, headset
from . import eq_import
from .eq_import import EqCurve
from .art import visual
from .widgets import BatteryRing, Segmented, button, card, label, run_bg, scale, scrolled, section, setting_row

CONFIG_DIR = Path(GLib.get_user_config_dir()) / "hidra"
STATE = CONFIG_DIR / "headset.json"
INSTALL_CMD = "sudo dnf install headsetcontrol"
SAVER_SLEEP_MIN = 5
LOW_BATTERY = 20


def _saved() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


class HeadsetView(Gtk.Box):
    def __init__(self, window, name: str, key: str):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.win = window
        self.key = key
        self.name = name
        self.reload()

    def _set(self, child):
        while (c := self.get_first_child()) is not None:
            self.remove(c)
        self.append(child)

    def _hero(self, subtitle, extra=None):
        hero = Gtk.Box(spacing=28)
        self.ring = BatteryRing(150)
        hero.append(visual("headset", 160, 120))
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER, hexpand=True)
        t.append(label("CASQUE", "hx-kind"))
        t.append(label(self.name, "hx-title"))
        t.append(label(subtitle, "hx-dim", wrap=True))
        if extra:
            extra.set_halign(Gtk.Align.START)
            extra.set_margin_top(6)
            t.append(extra)
        hero.append(t)
        hero.append(self.ring)
        return card(hero)

    def reload(self):
        if not headset.available():
            self._missing()
            return
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._hero("Lecture du casque…"))
        self._set(scrolled(page))
        run_bg(headset.query, self._loaded, lambda e: self._message(f"HeadsetControl a renvoyé une erreur : {e}"))

    def _message(self, text):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._hero(text, button("Réessayer", icon="view-refresh-symbolic", on_click=self.reload)))
        self.ring.set_level(None, "BATTERIE")
        self._set(scrolled(page))

    def _missing(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._hero("Hidra règle les casques avec l'outil libre HeadsetControl, qui gère ton modèle "
                               "(batterie, retour micro, éclairage, mise en veille, égaliseur)."))
        self.ring.set_level(None, "BATTERIE")
        code = Gtk.Box(spacing=12)
        code.add_css_class("hx-codebox")
        code.append(label(INSTALL_CMD, "hx-mono", hexpand=True))
        code.append(button("Copier", icon="edit-copy-symbolic", on_click=self._copy))
        steps = card(section("Installation"),
                     label("1. Ouvre un terminal et lance :", wrap=True),
                     code,
                     label("2. Débranche puis rebranche le récepteur du casque.", wrap=True),
                     button("J'ai installé HeadsetControl", "hx-primary", on_click=self.reload))
        page.append(steps)
        self._set(scrolled(page))

    def _copy(self):
        clip = Gdk.Display.get_default().get_clipboard()
        clip.set_content(Gdk.ContentProvider.new_for_bytes("text/plain;charset=utf-8",
                                                          GLib.Bytes.new(INSTALL_CMD.encode())))
        self.win.toast("Commande copiée")

    def _loaded(self, devices):
        if not devices:
            self._message("HeadsetControl est installé mais ne reconnaît pas ce casque. Sa prise en charge est "
                          "peut-être plus récente que la version installée.")
            return
        dev = devices[0]
        self.name = (dev.get("device") or self.name).removeprefix("Logitech ")
        caps = headset.capabilities(dev)
        saved = _saved()
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        page.append(self._hero("Réglages appliqués via HeadsetControl. Le casque ne relit pas tous ses réglages : "
                               "pour ceux-là, Hidra affiche les derniers que tu as choisis.",
                               button("Actualiser", icon="view-refresh-symbolic", on_click=self.reload)))
        status, level = headset.battery(dev)
        self.ring.set_level(level if "battery" in caps else None, (status or "batterie").upper())

        audio = card(section("Micro"), spacing=4)
        other = card(section("Casque"), spacing=4)
        self.ctl_widgets = {}
        live_sidetone = headset.sidetone_level(dev)
        for cap, flag, title, kind, rng in headset.CONTROLS:
            if cap not in caps:
                continue
            sub = None
            if kind == "switch":
                w = Gtk.Switch(active=bool(saved.get(cap, 1)))
                w.connect("notify::active", lambda s, _p, c=cap, f=flag: self._apply(c, f, int(s.get_active())))
            elif cap == "sidetone":
                value = live_sidetone if live_sidetone is not None else saved.get(cap, 0)
                w = scale(rng[0], rng[1], 1, value, width=260, fmt=lambda v: f"{round(v * 100 / 128)} %")
                title, sub = "Retour micro", "Entendre ta propre voix dans le casque"
                w.connect("value-changed", self._debounced, cap, flag)
            else:
                w = scale(rng[0], rng[1], 1, saved.get(cap, 0), width=260,
                          fmt=lambda v: "jamais" if v < 1 else f"{int(v)} min")
                title, sub = "Mise en veille", "Extinction automatique après inactivité"
                w.connect("value-changed", self._debounced, cap, flag)
            target = audio if cap in ("sidetone", "microphone mute led brightness") else other
            target.append(setting_row(title, sub, w))
            self.ctl_widgets[cap] = w

        row = Gtk.Box(spacing=18, homogeneous=True)
        for c in (audio, other):
            if c.get_first_child() is not c.get_last_child():  # has more than the section title
                row.append(c)
        if row.get_first_child() is not None:
            page.append(row)
        if "battery" in caps:
            page.append(self._battery_card(caps, saved))
        if "equalizer preset" in caps or "equalizer" in caps:
            page.append(self._equalizer(dev, caps, saved))
        self._set(scrolled(page))

    # ------------------------------------------------------------ battery
    def _battery_card(self, caps, saved):
        c = card(section("Batterie"), spacing=4)
        saver_caps = [x for x in ("lights", "inactive time") if x in caps]
        if saver_caps:
            sw = Gtk.Switch(active=bool(saved.get("battery_saver")))
            sw.connect("notify::active", lambda s, _p: self._on_saver(s.get_active(), saver_caps))
            parts = []
            if "lights" in caps:
                parts.append("coupe l'éclairage")
            if "inactive time" in caps:
                parts.append(f"met le casque en veille après {SAVER_SLEEP_MIN} min sans son")
            c.append(setting_row("Économie de batterie",
                                 f"Le casque dure plus longtemps : Hidra {' et '.join(parts)}. "
                                 "En désactivant, tes réglages d'avant reviennent.", sw))
        alert = Gtk.Switch(active=bool(saved.get("battery_alert")))
        alert.connect("notify::active", lambda s, _p: self._on_alert(s.get_active()))
        c.append(setting_row("Alerte batterie faible",
                             f"Une notification quand le casque passe sous {LOW_BATTERY} % : Hidra reste alors "
                             "ouvert en arrière-plan et se lance à la connexion.", alert))
        c.append(label("Ce casque ne permet pas de limiter sa charge (pas de seuil à 80 % comme sur certains "
                       "ordinateurs portables) : ni G HUB ni HeadsetControl ne le proposent pour lui.",
                       "hx-dim", wrap=True, margin_top=6))
        return c

    def _on_saver(self, on, saver_caps):
        saved = _saved()
        if on:
            prev = {cap: saved.get(cap, 1 if cap == "lights" else 0) for cap in saver_caps}
            self._store({"battery_saver": True, "battery_saver_prev": prev})
            target = {"lights": 0, "inactive time": SAVER_SLEEP_MIN}
        else:
            self._store({"battery_saver": False})
            target = saved.get("battery_saver_prev") or {}
        for cap in saver_caps:
            if cap not in target:
                continue
            value = int(target[cap])
            flag = next(f for c, f, *_r in headset.CONTROLS if c == cap)
            w = self.ctl_widgets.get(cap)
            # moving the control applies the value through its own handler
            if isinstance(w, Gtk.Switch) and w.get_active() != bool(value):
                w.set_active(bool(value))
                continue
            if isinstance(w, Gtk.Scale) and int(w.get_value()) != value:
                w.set_value(value)
                continue
            self._apply(cap, flag, value)
        self.win.toast("Économie de batterie activée" if on else "Réglages d'avant rétablis")

    def _on_alert(self, on):
        self._store({"battery_alert": on})
        self.win.get_application().refresh_background()

    # ------------------------------------------------------------ equalizer
    def _equalizer(self, dev, caps, saved):
        eqcard = card(spacing=16)
        eqcard.append(section("Égaliseur"))
        eqcard.append(label("Choisis un préréglage, règle chaque bande toi-même (±6 dB) ou importe un égaliseur "
                            "de la communauté.", "hx-dim", wrap=True))

        self.presets = dev.get("equalizer_presets") if isinstance(dev.get("equalizer_presets"), dict) else {}
        names = list(self.presets.keys()) or [f"Préréglage {i + 1}"
                                              for i in range(int(dev.get("equalizer_presets_count") or 0))]
        self.preset_names = names
        info = dev.get("equalizer") if isinstance(dev.get("equalizer"), dict) else {}
        bands = int(info.get("bands") or 0) if "equalizer" in caps else 0
        lo, hi = float(info.get("min", -6)), float(info.get("max", 6))
        self.eq_scales = []
        self._eq_quiet = False
        self.preset_seg = None
        mode = saved.get("eq_mode")

        if names and "equalizer preset" in caps:
            self.preset_seg = Segmented([headset.PRESET_FR.get(n.lower(), n) for n in names])
            self.preset_seg.set_selected(saved.get("equalizer preset", -1) if mode == "preset" else -1)
            self.preset_seg.connect("changed", self._on_preset)
            eqcard.append(self.preset_seg)

        self.eq_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=False)
        if bands:
            freqs = headset.EQ_FREQS_10 if bands == 10 else [f"{i + 1}" for i in range(bands)]
            values = saved.get("equalizer") or [0.0] * bands
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            grid = Gtk.Box(spacing=0, homogeneous=True)
            grid.add_css_class("hx-eq")
            for b in range(bands):
                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                adj = Gtk.Adjustment(lower=lo, upper=hi, step_increment=0.5, page_increment=1,
                                     value=values[b] if b < len(values) else 0)
                sc = Gtk.Scale(orientation=Gtk.Orientation.VERTICAL, adjustment=adj, inverted=True, digits=1,
                               draw_value=True, value_pos=Gtk.PositionType.TOP, height_request=190,
                               halign=Gtk.Align.CENTER)
                sc.set_format_value_func(lambda _s, v: f"{v:+.1f}".replace("+0.0", "0"))
                sc.add_mark(0, Gtk.PositionType.RIGHT, None)
                sc.connect("value-changed", self._on_eq)
                col.append(sc)
                col.append(label(freqs[b], "hx-dim", xalign=0.5))
                grid.append(col)
                self.eq_scales.append(sc)
            page.append(grid)
            foot = Gtk.Box()
            foot.append(label("Fréquences en Hz", "hx-dim", hexpand=True))
            foot.append(button("Tout à zéro", icon="edit-undo-symbolic", on_click=self._eq_flat))
            page.append(foot)
            self.eq_stack.add_named(page, "bands")

        if "parametric equalizer" in caps and not eq.AVAILABLE:
            eqcard.append(label("Pour importer des égaliseurs de la communauté, installe numpy : "
                                "sudo dnf install python3-numpy", "hx-dim", wrap=True, selectable=True))
        if "parametric equalizer" in caps and eq.AVAILABLE:
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            top = Gtk.Box(spacing=12)
            self.community_title = label("", "hx-h2", hexpand=True, wrap=True)
            top.append(self.community_title)
            if bands:
                top.append(button("Revenir aux curseurs", icon="edit-undo-symbolic", on_click=self._back_to_bands))
            page.append(top)
            self.community_source = label("", "hx-dim", wrap=True)
            page.append(self.community_source)
            self.community_curve = EqCurve(200)
            page.append(self.community_curve)
            self.eq_stack.add_named(page, "community")
            eqcard.append(self._community_section())
        eqcard.append(self.eq_stack)

        self.profiles = {p["slug"]: p for p in eq.load_profiles()}
        if mode == "community" and saved.get("eq_profile") in self.profiles:
            self._show_community(self.profiles[saved["eq_profile"]])
        elif bands:
            self.eq_stack.set_visible_child_name("bands")
        self._refresh_mine(saved.get("eq_profile") if mode == "community" else None)
        return eqcard

    def _community_section(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class("hx-community")
        head = Gtk.Box(spacing=8)
        head.append(label("MES ÉGALISEURS", "hx-section", hexpand=True, valign=Gtk.Align.CENTER))
        head.append(button("Chercher dans AutoEq", icon="system-search-symbolic", on_click=self._open_autoeq))
        head.append(button("Importer un fichier", icon="document-open-symbolic",
                           on_click=lambda: eq_import.import_file(self.win, self._saved_profile)))
        head.append(button("Coller", icon="edit-paste-symbolic",
                           on_click=lambda: eq_import.paste(self.win, self._saved_profile)))
        box.append(head)
        self.mine = Adw.WrapBox(child_spacing=8, line_spacing=8)
        box.append(self.mine)
        self.mine_empty = label("Aucun pour l'instant. Importe un profil EqualizerAPO / AutoEq (fichier .txt ou "
                                "texte copié) : Hidra l'adapte aux 10 filtres du casque.", "hx-dim", wrap=True)
        box.append(self.mine_empty)
        return box

    def _refresh_mine(self, active=None):
        if not hasattr(self, "mine"):
            return
        self.profiles = {p["slug"]: p for p in eq.load_profiles()}
        while (c := self.mine.get_first_child()) is not None:
            self.mine.remove(c)
        self.mine_empty.set_visible(not self.profiles)
        self.pills = {}
        for slug, prof in self.profiles.items():
            pill = Gtk.Box(spacing=0, halign=Gtk.Align.START)
            pill.add_css_class("hx-eqpill")
            b = Gtk.ToggleButton(label=prof["name"], active=slug == active)
            b.add_css_class("hx-pill")
            b.connect("clicked", lambda btn, s=slug: self._pill_clicked(btn, s))
            pill.append(b)
            rm = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Supprimer", valign=Gtk.Align.CENTER)
            rm.add_css_class("hx-pill-x")
            rm.connect("clicked", lambda _b, s=slug: self._delete_profile(s))
            pill.append(rm)
            self.pills[slug] = b
            self.mine.append(pill)

    def _set_active_pill(self, slug):
        self._pill_quiet = True
        for s, btn in getattr(self, "pills", {}).items():
            btn.set_active(s == slug)
        self._pill_quiet = False

    def _pill_clicked(self, _btn, slug):
        if getattr(self, "_pill_quiet", False):
            return
        # clicking the active one again keeps it active (and re-sends it)
        self._apply_community(slug)

    def _apply_community(self, slug):
        prof = self.profiles.get(slug)
        if not prof:
            return
        if self.preset_seg:
            self.preset_seg.set_selected(-1)
        self._show_community(prof)
        self._set_active_pill(slug)
        self._apply("parametric equalizer", "--parametric-equalizer", eq.device_arg(prof["bands"]),
                    extra={"eq_mode": "community", "eq_profile": slug}, store=False)

    def _show_community(self, prof):
        if not hasattr(self, "community_curve"):
            return
        self.community_title.set_label(prof["name"])
        self.community_source.set_label(f"Source : {prof.get('source') or 'importé'} · "
                                        f"{len(prof['bands'])} filtres paramétriques appliqués par le casque")
        self.community_curve.set_curves(None, eq.response(prof["bands"]))
        self.eq_stack.set_visible_child_name("community")

    def _back_to_bands(self):
        self._set_active_pill(None)
        self.eq_stack.set_visible_child_name("bands")
        self._on_eq(None)

    def _saved_profile(self, slug, _bands, apply):
        self._refresh_mine()
        if apply:
            self._apply_community(slug)
        else:
            self.win.toast("Égaliseur enregistré dans « Mes égaliseurs »")

    def _delete_profile(self, slug):
        prof = self.profiles.get(slug)
        if not prof:
            return
        dialog = Adw.AlertDialog(heading=f"Supprimer « {prof['name']} » ?",
                                 body="Il sera retiré de « Mes égaliseurs ». Le réglage actuel du casque ne change pas.")
        dialog.add_response("cancel", "Annuler")
        dialog.add_response("delete", "Supprimer")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def on_response(_d, resp):
            if resp != "delete":
                return
            eq.delete_profile(slug)
            active = _saved().get("eq_profile") if _saved().get("eq_mode") == "community" else None
            self._refresh_mine(active if active != slug else None)

        dialog.connect("response", on_response)
        dialog.present(self.win)

    def _open_autoeq(self):
        guess = self.name.replace("LIGHTSPEED", "").replace("Logitech", "").strip()
        eq_import.AutoEqDialog(self.win, guess, self._saved_profile).present(self.win)

    def _on_preset(self, _s, i):
        if i < 0:
            return
        self._set_active_pill(None)
        if self.eq_scales:
            self.eq_stack.set_visible_child_name("bands")
        self._apply("equalizer preset", "-p", i, extra={"eq_mode": "preset"})
        values = self.presets.get(self.preset_names[i]) if i < len(self.preset_names) else None
        if values and len(values) == len(self.eq_scales):
            self._eq_quiet = True
            for sc, v in zip(self.eq_scales, values):
                sc.set_value(v)
            self._eq_quiet = False
            self._store({"equalizer": [float(v) for v in values]})

    def _on_eq(self, _sc):
        if self._eq_quiet:
            return
        if getattr(self, "preset_seg", None):
            self.preset_seg.set_selected(-1)
        self._set_active_pill(None)
        if getattr(self, "_eq_timer", 0):
            GLib.source_remove(self._eq_timer)

        def fire():
            self._eq_timer = 0
            values = [round(sc.get_value() * 2) / 2 for sc in self.eq_scales]
            curve = ",".join(f"{v:g}" for v in values)
            self._apply("equalizer", "-e", curve, extra={"eq_mode": "custom", "equalizer": values}, store=False)
            return False

        self._eq_timer = GLib.timeout_add(400, fire)

    def _eq_flat(self):
        self._eq_quiet = True
        for sc in self.eq_scales:
            sc.set_value(0)
        self._eq_quiet = False
        self._on_eq(None)

    def _debounced(self, w, cap, flag):
        if getattr(w, "_timer", 0):
            GLib.source_remove(w._timer)

        def fire():
            w._timer = 0
            self._apply(cap, flag, int(w.get_value()))
            return False

        w._timer = GLib.timeout_add(350, fire)

    def _apply(self, cap, flag, value, extra=None, store=True):
        def done(err):
            if err:
                self.win.toast(f"Casque : {err}")
                return
            update = dict(extra or {})
            if store:
                update[cap] = value
            self._store(update)

        run_bg(lambda: headset.setting(flag, value), done, lambda e: self.win.toast(f"Casque : {e}"))

    @staticmethod
    def _store(update: dict):
        s = _saved()
        s.update(update)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(s))
