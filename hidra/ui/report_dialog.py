"""Dialog showing a device report, with a button to copy it."""

from __future__ import annotations

from gi.repository import Adw, Gdk, GLib, Gtk

from .widgets import button, label, run_bg


def _of(the: str) -> str:
    return "du " + the[3:] if the.startswith("le ") else "de " + the


def show_report(win, make_report, the: str):
    """make_report: () -> str, run in the background (reads the device). the: "le clavier", "la souris"…"""
    dialog = Adw.Dialog(title=f"Rapport {_of(the)}", content_width=720, content_height=600)
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_start=24, margin_end=24,
                   margin_top=8, margin_bottom=24)
    body.append(label(f"Ce rapport décrit {the} (son nom, ce qu'il sait faire, ses réglages actuels). "
                      "Il ne contient rien de personnel. Copie-le et envoie-le par message.", "hx-dim",
                      wrap=True))
    text = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                        top_margin=12, bottom_margin=12, left_margin=12, right_margin=12)
    text.add_css_class("hx-report")
    text.get_buffer().set_text(f"Lecture {_of(the)}…")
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
        win.toast("Rapport copié : colle-le dans un message")

    copy.connect("clicked", do_copy)
    run_bg(make_report, ready,
           lambda e: text.get_buffer().set_text(f"Lecture impossible : {e}"))
    dialog.present(win)
