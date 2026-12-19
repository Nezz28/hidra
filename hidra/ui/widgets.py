"""Custom widgets for Hidra's gaming-style interface."""

from __future__ import annotations

import math
import threading

import cairo

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, GObject, Graphene, Gsk, Gtk, Pango, PangoCairo  # noqa: E402

# widest a page's content gets on big screens (1440p and up), so rows stay readable
CONTENT_MAX = 1480

ACCENT = (0x1F / 255, 0xB6 / 255, 1.0)
ACCENT2 = (0x6B / 255, 0x5C / 255, 1.0)
WARN = (1.0, 0x8A / 255, 0x1F / 255)
TEXT = (0.91, 0.93, 0.95)
DIM = (0.53, 0.56, 0.63)


def run_bg(fn, on_done=None, on_error=None):
    """Run blocking hardware I/O off the UI thread, report back on it."""

    def idle(cb, arg):
        cb(arg)
        return False

    def worker():
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001 - surfaced to the user
            if on_error:
                GLib.idle_add(idle, on_error, e)
            return
        if on_done:
            GLib.idle_add(idle, on_done, res)

    threading.Thread(target=worker, daemon=True).start()


# ------------------------------------------------------------------ helpers

def label(text="", *classes, xalign=0.0, wrap=False, **kw) -> Gtk.Label:
    lb = Gtk.Label(label=text, xalign=xalign, wrap=wrap, **kw)
    for c in classes:
        lb.add_css_class(c)
    return lb


def section(text) -> Gtk.Label:
    return label(text.upper(), "hx-section")


def card(*children, spacing=14, orientation=Gtk.Orientation.VERTICAL) -> Gtk.Box:
    box = Gtk.Box(orientation=orientation, spacing=spacing)
    box.add_css_class("hx-card")
    for c in children:
        box.append(c)
    return box


def button(text, *classes, icon=None, on_click=None) -> Gtk.Button:
    if icon:
        b = Gtk.Button()
        inner = Gtk.Box(spacing=8)
        inner.append(Gtk.Image(icon_name=icon))
        inner.append(Gtk.Label(label=text))
        b.set_child(inner)
    else:
        b = Gtk.Button(label=text)
    for c in classes or ("hx-btn",):
        b.add_css_class(c)
    if on_click:
        b.connect("clicked", lambda _b: on_click())
    return b


def setting_row(title, subtitle, widget) -> Gtk.Box:
    row = Gtk.Box(spacing=16)
    row.add_css_class("hx-row")
    text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
    text.append(label(title, "hx-row-title"))
    if subtitle:
        text.append(label(subtitle, "hx-dim", wrap=True))
    row.append(text)
    widget.set_valign(Gtk.Align.CENTER)
    row.append(widget)
    return row


def scale(lo, hi, step, value, width=320, digits=0, fmt=None) -> Gtk.Scale:
    adj = Gtk.Adjustment(lower=lo, upper=hi, step_increment=step, page_increment=step * 10, value=value)
    s = Gtk.Scale(adjustment=adj, digits=digits, draw_value=True, value_pos=Gtk.PositionType.RIGHT,
                  width_request=width, hexpand=False)
    if fmt:
        s.set_format_value_func(lambda _s, v: fmt(v))
    return s


def scrolled(child) -> Gtk.ScrolledWindow:
    clamp = Adw.Clamp(child=child, maximum_size=CONTENT_MAX, tightening_threshold=CONTENT_MAX,
                      margin_top=8, margin_bottom=32, margin_start=32, margin_end=32)
    return Gtk.ScrolledWindow(child=clamp, vexpand=True, hexpand=True,
                              hscrollbar_policy=Gtk.PolicyType.NEVER)


class ColumnsLayout(Gtk.LayoutManager):
    """Children side by side when there is room, one under the other otherwise.

    Side by side needs every column to get at least max(its minimum width, min_column). With
    first_natural, the first child keeps its natural width (a preview, a list) and the others share the rest.
    """

    def __init__(self, spacing=18, min_column=360, first_natural=False):
        super().__init__()
        self.spacing, self.min_column, self.first_natural = spacing, min_column, first_natural

    @staticmethod
    def _kids(widget):
        out, c = [], widget.get_first_child()
        while c:
            if c.should_layout():
                out.append(c)
            c = c.get_next_sibling()
        return out

    def _widths(self, kids, width):
        """Column widths if they fit side by side in width, else None."""
        if len(kids) < 2:
            return None
        mins = [k.measure(Gtk.Orientation.HORIZONTAL, -1)[0] for k in kids]
        gaps = self.spacing * (len(kids) - 1)
        if self.first_natural:
            first = max(mins[0], min(kids[0].measure(Gtk.Orientation.HORIZONTAL, -1)[1], width // 3))
            rest = kids[1:]
            need = first + gaps + sum(max(m, self.min_column) for m in mins[1:])
            if width < need:
                return None
            each = (width - first - gaps) // len(rest)
            return [first] + [each] * len(rest)
        need = gaps + sum(max(m, self.min_column) for m in mins)
        if width < need:
            return None
        each = (width - gaps) // len(kids)
        return [each] * len(kids)

    def do_get_request_mode(self, _widget):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, widget, orientation, for_size):
        kids = self._kids(widget)
        if not kids:
            return 0, 0, -1, -1
        if orientation == Gtk.Orientation.HORIZONTAL:
            sizes = [k.measure(orientation, -1) for k in kids]
            gaps = self.spacing * (len(kids) - 1)
            return max(s[0] for s in sizes), sum(max(s[1], self.min_column) for s in sizes) + gaps, -1, -1
        widths = self._widths(kids, for_size) if for_size >= 0 else None
        if widths:
            sizes = [k.measure(orientation, w) for k, w in zip(kids, widths)]
            return max(s[0] for s in sizes), max(s[1] for s in sizes), -1, -1
        sizes = [k.measure(orientation, for_size) for k in kids]
        gaps = self.spacing * (len(kids) - 1)
        return sum(s[0] for s in sizes) + gaps, sum(s[1] for s in sizes) + gaps, -1, -1

    def do_allocate(self, widget, width, height, _baseline):
        kids = self._kids(widget)
        widths = self._widths(kids, width)
        x = y = 0
        for i, k in enumerate(kids):
            if widths:
                w, h = widths[i], height
            else:
                w = width
                h = k.measure(Gtk.Orientation.VERTICAL, width)[0]
            k.allocate(w, h, -1, Gsk.Transform().translate(Graphene.Point().init(x, y)))
            if widths:
                x += w + self.spacing
            else:
                y += h + self.spacing


def columns(*children, spacing=18, min_column=360, first_natural=False) -> Gtk.Box:
    """A row of cards that stacks them when the window is too narrow."""
    box = Gtk.Box()
    box.set_layout_manager(ColumnsLayout(spacing, min_column, first_natural))
    for c in children:
        box.append(c)
    return box


def wrap_row(*children, spacing=10) -> Adw.WrapBox:
    """Buttons or chips that go on to the next line when they run out of room."""
    box = Adw.WrapBox(child_spacing=spacing, line_spacing=spacing)
    for c in children:
        box.append(c)
    return box


def text_layout(cr, text, font, color, alpha=1.0):
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(Pango.FontDescription.from_string(font))
    layout.set_text(text, -1)
    return layout


def draw_text(cr, text, x, y, font="Sans Bold 10", color=TEXT, alpha=1.0, anchor="center"):
    layout = text_layout(cr, text, font, color)
    w, h = layout.get_pixel_size()
    if anchor == "center":
        x -= w / 2
    elif anchor == "right":
        x -= w
    cr.set_source_rgba(*color, alpha)
    cr.move_to(x, y - h / 2)
    PangoCairo.show_layout(cr, layout)
    cr.new_path()


def glow(cr, x, y, r, color, strength=0.5, layers=6):
    cr.new_path()
    for i in range(layers, 0, -1):
        cr.set_source_rgba(*color, strength * 0.08 * (layers - i + 1) / layers)
        cr.arc(x, y, r + i * 3, 0, 2 * math.pi)
        cr.fill()


# ------------------------------------------------------------- segmented

class Segmented(Gtk.Box):
    """A row of mutually exclusive toggle buttons."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (int,))}

    def __init__(self, labels):
        super().__init__(spacing=2, halign=Gtk.Align.START)
        self.add_css_class("hx-seg")
        self.buttons = []
        self._quiet = False
        first = None
        for i, text in enumerate(labels):
            b = Gtk.ToggleButton(label=text)
            if first:
                b.set_group(first)
            else:
                first = b
            b.connect("toggled", self._toggled, i)
            self.append(b)
            self.buttons.append(b)

    def _toggled(self, b, i):
        if b.get_active() and not self._quiet:
            self.emit("changed", i)

    def set_selected(self, i):
        self._quiet = True
        if 0 <= i < len(self.buttons):
            self.buttons[i].set_active(True)
        else:
            for b in self.buttons:
                b.set_active(False)
        self._quiet = False

    def get_selected(self) -> int:
        return next((i for i, b in enumerate(self.buttons) if b.get_active()), -1)


# ------------------------------------------------------------ DPI slider

class DpiSlider(Gtk.DrawingArea):
    """Horizontal DPI track with one draggable stop per DPI level.

    Log scale, so that 400 → 800 → 1600 → 3200 are evenly spaced.
    """

    __gsignals__ = {
        "level-selected": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        "level-changed": (GObject.SignalFlags.RUN_FIRST, None, (int, int)),
        "level-released": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    PAD = 34
    TRACK_Y = 74

    def __init__(self, lo, hi, step):
        super().__init__(hexpand=True, content_height=132)
        self.lo, self.hi, self.step = max(lo, 50), hi, step
        self.levels = [0] * 5
        self.selected = 0
        self.default = 0
        self.shift = 0
        self.hover = None
        self._drag = None
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_: self._set_hover(None))
        self.add_controller(motion)
        self.set_cursor_from_name("pointer")

    # geometry
    def _x(self, v):
        w = self.get_width()
        t = (math.log(max(v, self.lo)) - math.log(self.lo)) / (math.log(self.hi) - math.log(self.lo))
        return self.PAD + t * (w - 2 * self.PAD)

    def _v(self, x):
        w = self.get_width()
        t = min(1.0, max(0.0, (x - self.PAD) / max(1, w - 2 * self.PAD)))
        v = math.exp(math.log(self.lo) + t * (math.log(self.hi) - math.log(self.lo)))
        v = round(v / self.step) * self.step
        return int(min(self.hi, max(self.lo, v)))

    def _hit(self, x, y):
        best, dist = None, 18
        for i, v in enumerate(self.levels):
            if v:
                d = math.hypot(self._x(v) - x, self.TRACK_Y - y)
                if d < dist:
                    best, dist = i, d
        return best

    # state
    def set_levels(self, levels, selected, default, shift):
        self.levels = list(levels)
        self.selected, self.default, self.shift = selected, default, shift
        self.queue_draw()

    # events
    def _set_hover(self, i):
        if i != self.hover:
            self.hover = i
            self.queue_draw()

    def _motion(self, _c, x, y):
        self._set_hover(self._hit(x, y))

    def _begin(self, _g, x, y):
        i = self._hit(x, y)
        if i is not None:
            self.selected = i
            self._drag = (i, x)
            self.emit("level-selected", i)
        elif abs(y - self.TRACK_Y) < 30 and self.levels[self.selected]:
            # click on the track moves the selected stop there
            self.levels[self.selected] = self._v(x)
            self._drag = (self.selected, x)
            self.emit("level-changed", self.selected, self.levels[self.selected])
        self.queue_draw()

    def _update(self, _g, dx, _dy):
        if self._drag:
            i, x0 = self._drag
            v = self._v(x0 + dx)
            if v != self.levels[i]:
                self.levels[i] = v
                self.emit("level-changed", i, v)
                self.queue_draw()

    def _end(self, _g, _dx, _dy):
        if self._drag:
            i, _ = self._drag
            self._drag = None
            self.emit("level-released", i)

    # drawing
    def _draw(self, _a, cr, w, h):
        y = self.TRACK_Y
        x0, x1 = self.PAD, w - self.PAD
        # ticks + labels
        v = 100
        while v <= self.hi:
            if v >= self.lo:
                x = self._x(v)
                cr.set_source_rgba(1, 1, 1, 0.12)
                cr.rectangle(x - 0.5, y + 14, 1, 8)
                cr.fill()
                draw_text(cr, f"{v:,}".replace(",", " "), x, y + 36, "Sans Bold 8", DIM)
            v *= 2
        # base track
        cr.set_line_cap(1)  # round
        cr.set_line_width(8)
        cr.set_source_rgba(0.15, 0.15, 0.17, 1)
        cr.move_to(x0, y)
        cr.line_to(x1, y)
        cr.stroke()
        # filled part up to the selected level
        sel_v = self.levels[self.selected] if self.selected < len(self.levels) else 0
        if sel_v:
            xs = self._x(sel_v)
            grad = cairo.LinearGradient(x0, 0, xs, 0)
            grad.add_color_stop_rgba(0, *ACCENT2, 1)
            grad.add_color_stop_rgba(1, *ACCENT, 1)
            cr.set_source(grad)
            cr.move_to(x0, y)
            cr.line_to(xs, y)
            cr.stroke()
        # stops
        order = sorted((i for i, v in enumerate(self.levels) if v), key=lambda i: i == self.selected)
        for i in order:
            cr.new_path()
            v = self.levels[i]
            x = self._x(v)
            selected = i == self.selected
            color = WARN if i == self.shift else ACCENT
            if selected:
                glow(cr, x, y, 11, color, 0.9)
                cr.set_source_rgba(1, 1, 1, 1)
                cr.arc(x, y, 12, 0, 2 * math.pi)
                cr.fill()
                cr.set_source_rgba(*color, 1)
                cr.arc(x, y, 7, 0, 2 * math.pi)
                cr.fill()
            else:
                r = 9 if self.hover == i else 8
                cr.set_source_rgba(0.02, 0.02, 0.03, 1)
                cr.arc(x, y, r, 0, 2 * math.pi)
                cr.fill_preserve()
                cr.set_source_rgba(*color, 1)
                cr.set_line_width(3)
                cr.stroke()
            # value bubble above
            txt = f"{v}"
            font = "Sans Heavy 11" if selected else "Sans Bold 9"
            layout = text_layout(cr, txt, font, TEXT)
            tw, th = layout.get_pixel_size()
            bx, by = x - tw / 2 - 8, y - 46
            self._round_rect(cr, bx, by, tw + 16, th + 8, 7)
            if selected:
                cr.set_source_rgba(*color, 1)
            else:
                cr.set_source_rgba(0.12, 0.12, 0.14, 1)
            cr.fill()
            draw_text(cr, txt, x, by + (th + 8) / 2, font, (0, 0.07, 0.11) if selected else TEXT)
            # default marker: small dot under the stop
            if i == self.default:
                cr.set_source_rgba(*ACCENT, 1)
                cr.arc(x, y + 18 - 2, 2.5, 0, 2 * math.pi)
                cr.fill()

    @staticmethod
    def _round_rect(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


# ------------------------------------------------------------ LED preview

class LedPreview(Gtk.DrawingArea):
    """Animated glowing orb that previews an LED effect."""

    def __init__(self, size=150):
        super().__init__(content_width=size, content_height=size)
        self.effect = 0
        self.color = (1, 1, 1)
        self.period = 5000
        self.intensity = 100
        self.set_draw_func(self._draw)
        self.add_tick_callback(self._tick)

    def set_effect(self, effect, color, period, intensity):
        self.effect, self.color, self.period, self.intensity = effect, color, max(200, period), intensity
        self.queue_draw()

    def _tick(self, _w, _clock):
        if self.effect in (0x03, 0x0A):
            self.queue_draw()
        return True

    def _draw(self, _a, cr, w, h):
        t = GLib.get_monotonic_time() / 1000.0
        cx, cy, r = w / 2, h / 2, min(w, h) * 0.26
        k = self.intensity / 100
        if self.effect == 0x00:
            color, level = (0.25, 0.27, 0.3), 0.15
        elif self.effect == 0x01:
            color, level = tuple(c / 255 for c in self.color), k
        elif self.effect == 0x0A:
            color = tuple(c / 255 for c in self.color)
            level = k * (0.1 + 0.9 * (0.5 - 0.5 * math.cos(2 * math.pi * (t % self.period) / self.period)))
        else:
            hue = (t % self.period) / self.period
            color, level = _hsv(hue), k
        for i in range(14, 0, -1):
            cr.set_source_rgba(*color, level * 0.05 * (15 - i) / 14)
            cr.arc(cx, cy, r + i * 4, 0, 2 * math.pi)
            cr.fill()
        cr.set_source_rgba(*(c * (0.25 + 0.75 * level) for c in color), 1)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.18 * level)
        cr.arc(cx - r * 0.3, cy - r * 0.3, r * 0.35, 0, 2 * math.pi)
        cr.fill()


def _hsv(h):
    import colorsys

    return colorsys.hsv_to_rgb(h, 1, 1)


# ------------------------------------------------------------ battery ring

class BatteryRing(Gtk.DrawingArea):
    def __init__(self, size=150):
        super().__init__(content_width=size, content_height=size)
        self.level = None
        self.caption = ""
        self.set_draw_func(self._draw)

    def set_level(self, level, caption=""):
        self.level, self.caption = level, caption
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        cx, cy, r = w / 2, h / 2, min(w, h) / 2 - 12
        cr.set_line_width(10)
        cr.set_line_cap(1)
        cr.set_source_rgba(0.15, 0.15, 0.17, 1)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        if self.level is not None:
            color = WARN if self.level <= 20 else ACCENT
            start = -math.pi / 2
            end = start + 2 * math.pi * self.level / 100
            cr.set_source_rgba(*color, 0.25)
            cr.set_line_width(18)
            cr.arc(cx, cy, r, start, end)
            cr.stroke()
            cr.set_line_width(10)
            cr.set_source_rgba(*color, 1)
            cr.arc(cx, cy, r, start, end)
            cr.stroke()
            draw_text(cr, f"{self.level}%", cx, cy - 6, "Sans Heavy 22", TEXT)
        else:
            draw_text(cr, "—", cx, cy - 6, "Sans Heavy 22", DIM)
        draw_text(cr, self.caption, cx, cy + 22, "Sans Bold 8", DIM)
