"""Community equalizers: curve preview, import dialog and AutoEq search."""

from __future__ import annotations

import math

import gi

gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .. import eq  # noqa: E402
from .widgets import button, draw_text, label, run_bg  # noqa: E402

ACCENT = (0.12, 0.71, 1.0)
DIM = (0.55, 0.55, 0.58)


class EqCurve(Gtk.DrawingArea):
    """Frequency response: the asked curve (dashed) and what the headset plays (solid)."""

    def __init__(self, height=200):
        super().__init__(content_height=height, hexpand=True)
        self.target = None
        self.result = None
        self.set_draw_func(self._draw)

    def set_curves(self, target, result):
        self.target, self.result = target, result
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        left, right, top, bottom = 34, 10, 10, 22
        pw, ph = w - left - right, h - top - bottom
        values = [v for c in (self.target, self.result) if c is not None for v in c]
        span = max(6.0, math.ceil(max((abs(v) for v in values), default=6) / 3) * 3)

        def x(f):
            return left + pw * math.log(f / 20) / math.log(1000)

        def y(db):
            return top + ph * (0.5 - db / (2 * span))

        cr.set_line_width(1)
        for db in range(-int(span), int(span) + 1, 3):
            cr.set_source_rgba(1, 1, 1, 0.16 if db == 0 else 0.05)
            cr.move_to(left, y(db))
            cr.line_to(left + pw, y(db))
            cr.stroke()
            if db % 6 == 0:
                draw_text(cr, f"{db:+d}" if db else "0", left - 6, y(db), "Sans 8", DIM, anchor="right")
        for f, txt in ((20, "20"), (100, "100"), (1000, "1k"), (10000, "10k"), (20000, "20k")):
            cr.set_source_rgba(1, 1, 1, 0.05)
            cr.move_to(x(f), top)
            cr.line_to(x(f), top + ph)
            cr.stroke()
            draw_text(cr, txt, x(f), h - 9, "Sans 8", DIM)

        def path(curve):
            cr.new_path()
            for i, (f, v) in enumerate(zip(eq.GRID, curve)):
                (cr.move_to if i == 0 else cr.line_to)(x(f), y(max(-span, min(span, v))))

        if self.target is not None:
            path(self.target)
            cr.set_source_rgba(1, 1, 1, 0.45)
            cr.set_line_width(1.5)
            cr.set_dash([5, 4])
            cr.stroke()
            cr.set_dash([])
        if self.result is not None:
            for width, alpha in ((7, 0.12), (2.5, 1.0)):
                path(self.result)
                cr.set_source_rgba(*ACCENT, alpha)
                cr.set_line_width(width)
                cr.stroke()
        cr.new_path()


def legend() -> Gtk.Box:
    box = Gtk.Box(spacing=16)
    box.append(label("╌ courbe du profil", "hx-dim"))
    box.append(label("━ ce que joue le casque", "hx-accent-text"))
    return box


# ------------------------------------------------------------------ import dialog
def preview_and_save(window, text: str, name: str, source: str, on_saved):
    """Fit a profile to the headset, show it, and let the user save (and apply) it.

    on_saved(slug, bands, apply) is called after saving.
    """
    try:
        parsed = eq.parse(text)
    except ValueError as e:
        window.toast(str(e))
        return

    def show(fit: eq.Fit):
        dialog = Adw.Dialog(title="Égaliseur de la communauté", content_width=640)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=24, margin_end=24,
                      margin_bottom=24)
        box.append(label("NOM", "hx-section"))
        entry = Gtk.Entry(text=name, placeholder_text="Nom de l'égaliseur")
        box.append(entry)
        curve = EqCurve(220)
        curve.set_curves(fit.target, fit.result)
        curve.set_margin_top(6)
        box.append(curve)
        box.append(legend())
        notes = [f"Écart moyen avec le profil : {fit.rms:.1f} dB".replace(".", ",")
                 + (" (fidèle)" if fit.rms < 0.75 else " (approché : le casque est limité à 10 filtres de ±6 dB)")]
        if abs(fit.level) >= 0.5:
            notes.append(f"Niveau global {'abaissé' if fit.level > 0 else 'remonté'} de "
                         f"{abs(fit.level):.1f} dB : ajuste le volume si besoin.".replace(".", ","))
        if parsed.ignored:
            notes.append("Filtres non pris en charge ignorés : " + ", ".join(sorted(set(parsed.ignored))) + ".")
        for n in notes:
            box.append(label(n, "hx-dim", wrap=True))

        def done(apply):
            title = entry.get_text().strip() or name or "Égaliseur"
            slug = eq.save_profile(title, source, fit.bands)
            dialog.close()
            on_saved(slug, fit.bands, apply)

        actions = Gtk.Box(spacing=10, halign=Gtk.Align.END, margin_top=8)
        actions.append(button("Annuler", on_click=dialog.close))
        actions.append(button("Enregistrer", on_click=lambda: done(False)))
        actions.append(button("Enregistrer et appliquer", "hx-btn", "hx-primary", on_click=lambda: done(True)))
        box.append(actions)
        view.set_content(box)
        dialog.set_child(view)
        dialog.present(window)

    run_bg(lambda: eq.fit(parsed), show, lambda e: window.toast(f"Profil illisible : {e}"))


def import_file(window, on_saved):
    filters = Gio.ListStore.new(Gtk.FileFilter)
    ff = Gtk.FileFilter(name="Profils d'égaliseur (.txt)")
    ff.add_pattern("*.txt")
    ff.add_pattern("*.TXT")
    filters.append(ff)
    every = Gtk.FileFilter(name="Tous les fichiers")
    every.add_pattern("*")
    filters.append(every)
    dialog = Gtk.FileDialog(title="Importer un égaliseur", filters=filters)

    def done(d, res):
        try:
            f = d.open_finish(res)
        except GLib.Error:
            return
        try:
            data = f.load_contents(None)[1]
        except GLib.Error as e:
            window.toast(f"Lecture impossible : {e.message}")
            return
        name = f.get_basename().rsplit(".", 1)[0].replace(" ParametricEQ", "").replace(" GraphicEQ", "")
        preview_and_save(window, data.decode("utf-8", "replace"), name, "Fichier", on_saved)

    dialog.open(window, None, done)


def paste(window, on_saved):
    clip = window.get_clipboard()

    def done(c, res):
        try:
            text = c.read_text_finish(res)
        except GLib.Error:
            text = None
        if not text:
            window.toast("Le presse-papiers ne contient pas de texte")
            return
        preview_and_save(window, text, "Égaliseur collé", "Presse-papiers", on_saved)

    clip.read_text_async(None, done)


# ------------------------------------------------------------------ AutoEq search
class AutoEqDialog(Adw.Dialog):
    def __init__(self, window, suggestion: str, on_saved):
        super().__init__(title="Égaliseurs AutoEq", content_width=620, content_height=620)
        self.win, self.on_saved = window, on_saved
        self.entries = None
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=20, margin_end=20,
                       margin_bottom=20)
        body.append(label("AutoEq corrige un casque précis d'après des mesures publiées par la communauté. "
                          "Choisis ton modèle : un profil fait pour un autre casque ne corrige pas le tien.",
                          "hx-dim", wrap=True))
        self.search = Gtk.SearchEntry(placeholder_text="Modèle de casque (ex. G PRO X 2)", text=suggestion,
                                      search_delay=300)  # wait for a pause in typing before searching
        self.search.connect("search-changed", lambda _e: self._refresh())
        body.append(self.search)
        self.status = label("Chargement de la liste AutoEq…", "hx-dim")
        body.append(self.status)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("hx-list")
        self.list.connect("row-activated", self._activated)
        sc = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sc.set_child(self.list)
        body.append(sc)
        view.set_content(body)
        self.set_child(view)
        run_bg(eq.autoeq_index, self._loaded, lambda e: self.status.set_label(
            f"Impossible de joindre AutoEq (GitHub) : {e}"))

    def _loaded(self, entries):
        self.entries = entries
        self._refresh()

    def _refresh(self):
        if self.entries is None:
            return
        self.list.remove_all()
        query = self.search.get_text().strip()
        found = eq.autoeq_search(self.entries, query)
        close = False
        if not query:
            self.status.set_label(f"{len(self.entries)} profils disponibles : tape le nom de ton casque "
                                  "(les espaces et les majuscules ne comptent pas).")
        elif found:
            self.status.set_label(f"{len(found)} résultat{'s' if len(found) > 1 else ''}")
        else:
            found = eq.autoeq_close(self.entries, query)
            close = bool(found)
            if found:
                self.status.set_label(
                    f"Personne n'a encore publié de mesure de « {query} » dans AutoEq. Voici les modèles les "
                    "plus proches : ce ne sont pas les mêmes casques, donc leur profil ne corrige pas le tien. "
                    "À n'utiliser que comme point de départ, à l'oreille.")
            else:
                self.status.set_label(f"Rien de proche de « {query} » dans AutoEq. Essaie seulement le modèle, "
                                      "par exemple « G PRO X 2 » ou « HD 600 ».")
        self.status.set_wrap(True)
        for name, path, source in found:
            row = Gtk.ListBoxRow(activatable=True)
            row.entry = (name, path, source)
            box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            texts.append(label(name, "hx-strong", wrap=True))
            texts.append(label(("autre modèle · " if close else "") + "mesuré par " + source, "hx-dim", wrap=True))
            box.append(texts)
            box.append(Gtk.Image(icon_name="go-next-symbolic"))
            row.set_child(box)
            self.list.append(row)

    def _activated(self, _l, row):
        name, path, source = row.entry
        self.status.set_label(f"Téléchargement de « {name} »…")

        def got(text):
            self.close()
            preview_and_save(self.win, text, name, f"AutoEq · {source}", self.on_saved)

        run_bg(lambda: eq.autoeq_profile(path), got,
               lambda e: self.status.set_label(f"Téléchargement impossible : {e}"))
