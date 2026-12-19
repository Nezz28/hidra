"""A large colour picker: a wide colour area, a hue bar, the hex code and R, G, B values.

ColorButton replaces Gtk.ColorDialogButton (same get_rgba / set_rgba / notify::rgba), and opens
ColorPickerDialog. The colour is applied live while you pick; "Annuler" puts the old one back.
"""

from __future__ import annotations

import colorsys
import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gtk  # noqa: E402

from .widgets import button, label  # noqa: E402

PRESETS = ["ffffff", "ff2b2b", "ff8a1f", "ffd21f", "2bff6b", "1fffd2", "1fb6ff", "2b5cff", "8a2bff", "ff2bd6"]


def rgba_to_hex(c: Gdk.RGBA) -> str:
    return "".join(f"{round(max(0.0, min(1.0, v)) * 255):02x}" for v in (c.red, c.green, c.blue))


def hex_to_rgba(h: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse("#" + h)
    return c


def _rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class ColorButton(Gtk.Button):
    """A clearly visible "custom colour" button showing the current colour."""

    __gtype_name__ = "HidraColorButton"

    def __init__(self, title="Choisir une couleur"):
        super().__init__(focus_on_click=False)
        self._rgba = hex_to_rgba("1fb6ff")
        self.title = title
        self.add_css_class("hx-colorbtn")
        self.set_tooltip_text("Choisir n'importe quelle couleur")
        box = Gtk.Box(spacing=10)
        self.swatch = Gtk.DrawingArea(content_width=34, content_height=34, valign=Gtk.Align.CENTER)
        self.swatch.set_draw_func(self._draw)
        box.append(self.swatch)
        box.append(Gtk.Image(icon_name="color-select-symbolic"))
        box.append(label("Personnaliser"))
        self.set_child(box)
        self.connect("clicked", lambda _b: ColorPickerDialog(self).present(self.get_root()))

    @GObject.Property(type=Gdk.RGBA)
    def rgba(self):
        return self._rgba

    @rgba.setter
    def rgba(self, value):
        self._rgba = value.copy()
        self.swatch.queue_draw()

    def get_rgba(self) -> Gdk.RGBA:
        return self._rgba.copy()

    def set_rgba(self, value: Gdk.RGBA):
        if not value.equal(self._rgba):
            self.rgba = value  # emits notify::rgba

    def _draw(self, _a, cr, w, h):
        c = self._rgba
        cr.set_source_rgb(c.red, c.green, c.blue)
        cr.arc(w / 2, h / 2, min(w, h) / 2 - 1, 0, 2 * math.pi)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.35)
        cr.set_line_width(2)
        cr.stroke()


class ColorPickerDialog(Adw.Dialog):
    def __init__(self, target: ColorButton):
        super().__init__(title=target.title, content_width=600)
        self.target = target
        self.original = target.get_rgba()
        c = self.original
        self.h, self.s, self.v = colorsys.rgb_to_hsv(c.red, c.green, c.blue)
        self._quiet = False
        self._live_id = 0

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_start=24, margin_end=24,
                       margin_bottom=24)

        # saturation (left → right) / brightness (top → bottom)
        self.plane = Gtk.DrawingArea(content_height=300, hexpand=True, vexpand=True)
        self.plane.add_css_class("hx-colorplane")
        self.plane.set_cursor(Gdk.Cursor.new_from_name("crosshair"))
        self.plane.set_draw_func(self._draw_plane)
        self._drag(self.plane, self._plane_at)
        body.append(self.plane)

        self.hue = Gtk.DrawingArea(content_height=30, hexpand=True)
        self.hue.set_cursor(Gdk.Cursor.new_from_name("pointer"))
        self.hue.set_draw_func(self._draw_hue)
        self._drag(self.hue, self._hue_at)
        body.append(self.hue)

        presets = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        for hexc in PRESETS:
            b = Gtk.Button()
            b.add_css_class("hx-swatch")
            b.set_valign(Gtk.Align.CENTER)
            prov = Gtk.CssProvider()
            prov.load_from_string(f"button {{ background: #{hexc}; }}")
            b.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_USER + 200)
            b.set_tooltip_text("#" + hexc.upper())
            b.connect("clicked", lambda _b, h=hexc: self._set_rgb(hex_to_rgba(h)))
            presets.append(b)
        body.append(presets)

        values = Gtk.Box(spacing=12)
        self.preview = Gtk.DrawingArea(content_width=64, content_height=44)
        self.preview.set_draw_func(self._draw_preview)
        values.append(self.preview)
        code = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        code.append(label("Code couleur", "hx-dim"))
        self.hex_entry = Gtk.Entry(max_length=7, width_chars=9)
        self.hex_entry.add_css_class("hx-mono")
        self.hex_entry.connect("activate", self._on_hex)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_a: self._on_hex(self.hex_entry))
        self.hex_entry.add_controller(focus)
        code.append(self.hex_entry)
        values.append(code)
        self.spins = []
        for name in ("R", "G", "B"):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            col.append(label(name, "hx-dim"))
            sp = Gtk.SpinButton.new_with_range(0, 255, 1)
            sp.connect("value-changed", self._on_spin)
            col.append(sp)
            values.append(col)
            self.spins.append(sp)
        body.append(values)

        actions = Gtk.Box(spacing=10, halign=Gtk.Align.END)
        actions.append(button("Annuler", on_click=self._cancel))
        actions.append(button("Appliquer", "hx-primary", on_click=self.close))
        body.append(actions)

        view.set_content(body)
        self.set_child(view)
        self.connect("close-attempt", lambda *_a: self._cancel())
        self._sync()

    # ------------------------------------------------------------ input
    @staticmethod
    def _drag(area, at):
        g = Gtk.GestureDrag()
        start = {}

        def begin(_g, x, y):
            start["x"], start["y"] = x, y
            at(area, x, y)

        g.connect("drag-begin", begin)
        g.connect("drag-update", lambda _g, dx, dy: at(area, start["x"] + dx, start["y"] + dy))
        area.add_controller(g)

    def _plane_at(self, area, x, y):
        w, h = area.get_width(), area.get_height()
        self.s = max(0.0, min(1.0, x / max(w, 1)))
        self.v = 1.0 - max(0.0, min(1.0, y / max(h, 1)))
        self._sync()

    def _hue_at(self, area, x, _y):
        self.h = max(0.0, min(0.999, x / max(area.get_width(), 1)))
        self._sync()

    def _on_hex(self, entry):
        if self._quiet:
            return
        text = entry.get_text().strip().lstrip("#")
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        try:
            int(text, 16)
        except ValueError:
            text = ""
        if len(text) == 6:
            self._set_rgb(hex_to_rgba(text))
        else:
            self._sync()  # back to the current code

    def _on_spin(self, _sp):
        if self._quiet:
            return
        c = Gdk.RGBA()
        c.red, c.green, c.blue = (sp.get_value() / 255 for sp in self.spins)
        c.alpha = 1.0
        self._set_rgb(c)

    def _set_rgb(self, c: Gdk.RGBA):
        h, s, v = colorsys.rgb_to_hsv(c.red, c.green, c.blue)
        if s > 0 and v > 0:
            self.h = h
        self.s, self.v = s, v
        self._sync()

    # ------------------------------------------------------------ state
    def current(self) -> Gdk.RGBA:
        c = Gdk.RGBA()
        c.red, c.green, c.blue = colorsys.hsv_to_rgb(self.h, self.s, self.v)
        c.alpha = 1.0
        return c

    def _sync(self):
        c = self.current()
        self._quiet = True
        self.hex_entry.set_text("#" + rgba_to_hex(c).upper())
        for sp, v in zip(self.spins, (c.red, c.green, c.blue)):
            sp.set_value(round(v * 255))
        self._quiet = False
        for a in (self.plane, self.hue, self.preview):
            a.queue_draw()
        # apply live, at most every 80 ms (a mouse or keyboard repaints on each change)
        if not self._live_id:
            self._live_id = GLib.timeout_add(80, self._push_live)

    def _push_live(self):
        self._live_id = 0
        self.target.set_rgba(self.current())
        return False

    def _cancel(self):
        if self._live_id:
            GLib.source_remove(self._live_id)
            self._live_id = 0
        self.target.set_rgba(self.original)
        self.force_close()

    # ------------------------------------------------------------ drawing
    def _draw_plane(self, _a, cr, w, h):
        import cairo

        _rounded(cr, 0, 0, w, h, 12)
        cr.clip()
        r, g, b = colorsys.hsv_to_rgb(self.h, 1, 1)
        across = cairo.LinearGradient(0, 0, w, 0)
        across.add_color_stop_rgb(0, 1, 1, 1)
        across.add_color_stop_rgb(1, r, g, b)
        cr.set_source(across)
        cr.paint()
        down = cairo.LinearGradient(0, 0, 0, h)
        down.add_color_stop_rgba(0, 0, 0, 0, 0)
        down.add_color_stop_rgba(1, 0, 0, 0, 1)
        cr.set_source(down)
        cr.paint()
        x, y = self.s * w, (1 - self.v) * h
        cr.reset_clip()
        cr.set_line_width(3)
        cr.set_source_rgb(1, 1, 1)
        cr.arc(x, y, 11, 0, 2 * math.pi)
        cr.stroke()
        cr.set_line_width(1.5)
        cr.set_source_rgba(0, 0, 0, 0.6)
        cr.arc(x, y, 13, 0, 2 * math.pi)
        cr.stroke()

    def _draw_hue(self, _a, cr, w, h):
        import cairo

        _rounded(cr, 0, 4, w, h - 8, (h - 8) / 2)
        grad = cairo.LinearGradient(0, 0, w, 0)
        for i in range(7):
            grad.add_color_stop_rgb(i / 6, *colorsys.hsv_to_rgb(i / 6 % 1, 1, 1))
        cr.set_source(grad)
        cr.fill()
        x = self.h * w
        cr.set_source_rgb(*colorsys.hsv_to_rgb(self.h, 1, 1))
        cr.arc(x, h / 2, h / 2 - 2, 0, 2 * math.pi)
        cr.fill_preserve()
        cr.set_line_width(3)
        cr.set_source_rgb(1, 1, 1)
        cr.stroke()

    def _draw_preview(self, _a, cr, w, h):
        _rounded(cr, 0, 0, w, h, 10)
        c = self.current()
        cr.set_source_rgb(c.red, c.green, c.blue)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.25)
        cr.set_line_width(2)
        cr.stroke()
