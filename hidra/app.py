"""Hidra: open-source settings for Logitech peripherals on Linux."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __version__, headset, update  # noqa: E402
from .hidpp import HidppError, logitech_hidraw_nodes  # noqa: E402
from .keyboard import Keyboard  # noqa: E402
from .lighting import LightingService  # noqa: E402
from .mouse import F_DPI, RATE_MS_TO_HZ, Mouse  # noqa: E402
from .ui.art import visual  # noqa: E402
from .ui.headset_view import LOW_BATTERY, HeadsetView  # noqa: E402
from .ui.headset_view import _saved as headset_state  # noqa: E402
from .ui.keyboard_view import KeyboardView  # noqa: E402
from .ui.mouse_view import MouseView  # noqa: E402
from .ui.webcam_view import WebcamView  # noqa: E402
from .ui.widgets import label, run_bg  # noqa: E402
from .webcam import logitech_webcams  # noqa: E402

APP_ID = "io.github.hidra.Hidra"
CSS = Path(__file__).parent / "ui" / "style.css"

KINDS = {
    "mouse": ("SOURIS", "hidra-mouse-symbolic"),
    "keyboard": ("CLAVIER", "hidra-keyboard-symbolic"),
    "headset": ("CASQUE", "hidra-headset-symbolic"),
    "webcam": ("WEBCAM", "hidra-webcam-symbolic"),
}


@dataclass
class Device:
    key: str
    kind: str
    name: str
    obj: object
    status: str = ""


def _hidpp_device(path: str, product_id: int, index: int, connection: str, key: str) -> Device | None:
    """Probe one HID++ 2.0 endpoint (reads only) and wrap it as a mouse or keyboard."""
    m = Mouse(path, product_id, index)
    try:
        if not m.probe():
            m.dev.close()
            return None
        dtype = m.dev.device_type()
    except (HidppError, OSError):
        m.dev.close()
        return None
    if dtype in (8, 9):  # headsets and webcams are handled elsewhere
        m.dev.close()
        return None
    m.connection = connection
    if m.dev.has(F_DPI) and dtype not in (0, 2):
        status = ""
        try:
            status = f"{m.get_dpi()} DPI"
            if m.rates_ms:
                status += f" · {RATE_MS_TO_HZ.get(m.get_rate(), '?')} Hz"
        except (HidppError, OSError):
            pass
        return Device(key, "mouse", m.name, m, status)
    kb = Keyboard(m.dev, product_id, m.name, connection)
    kb.probe()
    status = "Sans fil" if index != 0xFF or "sans fil" in connection else "Filaire"
    try:
        bat = kb.battery()
        if bat and bat.percent is not None:
            status = f"Batterie {bat.percent} %"
    except (HidppError, OSError):
        pass
    return Device(key, "keyboard", m.name, kb, status)


def discover() -> list[Device]:
    devices: list[Device] = []
    seen = set()
    names = set()
    receivers = []
    for n in logitech_hidraw_nodes():
        if n.product_id in seen:
            continue
        if n.is_hidpp:
            if n.is_receiver:
                receivers.append(n)
                continue
            behind_receiver = Path(n.sys_dir).parent.name.count(":") == 2
            d = _hidpp_device(n.path, n.product_id, 0xFF, "sans fil (récepteur)" if behind_receiver else "câble USB",
                              f"hidpp:{n.product_id:04x}")
            if d is None:
                continue
            seen.add(n.product_id)
            names.add(d.name)
            devices.append(d)
        elif n.product_id & 0xFF00 in (0x0A00, 0x0B00):
            seen.add(n.product_id)
            name = n.name.removeprefix("Logitech ").split(" - ")[0]
            status = "HeadsetControl requis"
            if headset.available():
                try:
                    devs = headset.query()
                    if devs:
                        st, level = headset.battery(devs[0])
                        status = f"Batterie {level} %" if level is not None else (st or "Connecté")
                    else:
                        status = "Non reconnu par HeadsetControl"
                except Exception:  # noqa: BLE001
                    status = "Connecté"
            devices.append(Device(f"headset:{n.product_id:04x}", "headset", name, n, status))
    # Receivers the kernel does not split into one node per device: ask each pairing slot.
    for r in receivers:
        if r.product_id in seen or r.has_kernel_children:
            continue
        seen.add(r.product_id)
        for slot in range(1, 7):
            d = _hidpp_device(r.path, r.product_id, slot, "sans fil (récepteur)",
                              f"hidpp:{r.product_id:04x}:{slot}")
            if d is not None and d.name not in names:
                names.add(d.name)
                devices.append(d)
    for cam in logitech_webcams():
        devices.append(Device(f"webcam:{cam.path}", "webcam", cam.name.removeprefix("Logitech "), cam, "Webcam UVC"))
    return devices


def window_size() -> tuple[int, int]:
    """A first window size that suits the screen: 1080p, 1440p, a small laptop…

    Monitor sizes are in logical pixels, so a scaled 4K screen counts as its scaled size.
    """
    sizes = []
    display = Gdk.Display.get_default()
    if display is not None:
        monitors = display.get_monitors()
        for i in range(monitors.get_n_items()):
            g = monitors.get_item(i).get_geometry()
            sizes.append((g.width, g.height))
    if not sizes:
        return 1240, 860
    sw, sh = min(sizes, key=lambda s: s[0] * s[1])  # it must fit on the smallest screen
    width = max(820, min(int(sw * 0.72), 1680))
    height = max(560, min(int(sh * 0.86), 1180))
    return min(width, sw), min(height, sh - 40)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        w, h = window_size()
        super().__init__(application=app, title="Hidra", default_width=w, default_height=h)
        self.add_css_class("hidra")
        self.devices: list[Device] = []
        self.views = {}

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.nav = Adw.NavigationView()
        self.toasts.set_child(self.nav)

        home = Adw.ToolbarView()
        header = Adw.HeaderBar()
        brand = Gtk.Box()
        brand.append(label("HID", "hx-brand"))
        brand.append(label("RA", "hx-brand", "hx-brand-accent"))
        header.set_title_widget(brand)
        quit_btn = Gtk.Button(icon_name="system-shutdown-symbolic",
                              tooltip_text="Quitter complètement Hidra (le clavier reprend son propre éclairage)")
        quit_btn.connect("clicked", lambda _b: app.quit_all())
        header.pack_end(quit_btn)
        self.connect("close-request", self._on_close)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Rechercher les appareils")
        refresh.connect("clicked", lambda _b: self.refresh())
        header.pack_end(refresh)
        home.add_top_bar(header)
        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", lambda _b: self._banner_clicked())
        home.add_top_bar(self.banner)
        self.release = None
        self.update_ready = False

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=48, margin_end=48,
                       margin_top=24, margin_bottom=48)
        body.append(label("Mes appareils", "hx-title"))
        self.home_sub = label("Recherche des appareils Logitech…", "hx-dim")
        body.append(self.home_sub)
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=22,
                                row_spacing=22, max_children_per_line=4, min_children_per_line=1,
                                margin_top=24, valign=Gtk.Align.START)
        body.append(self.grid)
        version = label(f"Hidra {__version__}", "hx-dim", xalign=0.5, margin_top=24, vexpand=True,
                        valign=Gtk.Align.END)
        body.append(version)
        home.set_content(Gtk.ScrolledWindow(child=body, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.nav.add(Adw.NavigationPage(title="Appareils", child=home, tag="home"))
        self.refresh()
        if update.is_installed_copy():
            run_bg(update.check, self._update_found, lambda _e: None)

    def _on_close(self, _w):
        app = self.get_application()
        if app.wants_background():
            # keep running without a window: Hidra drives the keyboard lighting and its sleep
            app.keep_in_background()
            self.set_visible(False)
            return True
        return False

    # ------------------------------------------------------------ updates
    def _update_found(self, release):
        if release is None:
            return
        self.release = release
        self.banner.set_title(f"Une nouvelle version de Hidra est disponible ({release.version})")
        self.banner.set_button_label("Mettre à jour")
        self.banner.set_revealed(True)

    def _banner_clicked(self):
        if self.update_ready:
            update.restart()
            return
        if self.release is None:
            return
        self.banner.set_title(f"Installation de Hidra {self.release.version}…")
        self.banner.set_button_label(None)

        def done(_out):
            self.update_ready = True
            self.banner.set_title(f"Hidra {self.release.version} est installé. Redémarre pour l'utiliser.")
            self.banner.set_button_label("Redémarrer")

        def failed(e):
            self.banner.set_title(f"La mise à jour a échoué : {e}")
            self.banner.set_button_label("Réessayer")

        run_bg(lambda: update.install(self.release), done, failed)

    def toast(self, msg):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(str(msg)), timeout=4))

    def refresh(self):
        self.home_sub.set_label("Recherche des appareils Logitech…")
        run_bg(discover, self._discovered, lambda e: self.toast(f"Recherche impossible : {e}"))

    def _discovered(self, devices):
        self.devices = devices
        app = self.get_application()
        for d in devices:
            if d.kind in ("keyboard", "mouse"):
                app.lighting.attach(d.key, d.obj, d.kind)
        self.views = {}
        while (c := self.grid.get_first_child()) is not None:
            self.grid.remove(c)
        n = len(devices)
        self.home_sub.set_label(f"{n} appareil{'s' if n > 1 else ''} connecté{'s' if n > 1 else ''}" if n else
                                "Aucun appareil Logitech trouvé. Branche un appareil puis actualise.")
        order = {"mouse": 0, "keyboard": 1, "headset": 2, "webcam": 3}
        for d in sorted(devices, key=lambda d: order[d.kind]):
            self.grid.append(Gtk.FlowBoxChild(child=self._device_card(d), focusable=False))

    def _device_card(self, d: Device):
        kind, _icon = KINDS[d.kind]
        cardbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        cardbox.add_css_class("hx-device-card")
        cardbox.set_cursor_from_name("pointer")
        cardbox.append(visual(d.kind, 200, 160))
        cardbox.append(label(kind, "hx-kind", xalign=0.5, margin_top=6))
        name = label(d.name, "hx-h2", xalign=0.5, wrap=True, justify=Gtk.Justification.CENTER)
        name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        cardbox.append(name)
        if d.status:
            chip = label(d.status, "hx-status-chip", xalign=0.5)
            chip.set_halign(Gtk.Align.CENTER)
            cardbox.append(chip)
        open_btn = Gtk.Button(label="Configurer  →", halign=Gtk.Align.CENTER, margin_top=8)
        open_btn.add_css_class("hx-btn")
        open_btn.connect("clicked", lambda _b: self.open_device(d))
        cardbox.append(open_btn)

        def card_clicked(_g, _n, x, y):
            # a click on the "Configurer" button is the button's, not the card's
            w = cardbox.pick(x, y, Gtk.PickFlags.DEFAULT)
            while w is not None and w is not cardbox:
                if isinstance(w, Gtk.Button):
                    return
                w = w.get_parent()
            self.open_device(d)

        click = Gtk.GestureClick()
        click.connect("released", card_clicked)
        cardbox.add_controller(click)
        return cardbox

    def open_device(self, d: Device):
        if d.key not in self.views:
            if d.kind == "mouse":
                view = MouseView(self, d.obj, d.key)
            elif d.kind == "headset":
                view = HeadsetView(self, d.name, d.key)
            elif d.kind == "webcam":
                view = WebcamView(self, d.obj, d.key)
            else:
                view = KeyboardView(self, d.obj, d.key)
            self.views[d.key] = view
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar(show_title=False))
        tv.set_content(self.views[d.key])
        page = Adw.NavigationPage(title=d.name, child=tv)
        page.connect("hidden", lambda _p: tv.set_content(None))
        self.nav.push(page)


AUTOSTART = Path(GLib.get_user_config_dir()) / "autostart" / f"{APP_ID}.desktop"


def set_autostart(enabled: bool):
    """Start Hidra hidden at login while it manages a keyboard's lighting (installed copy only)."""
    if not enabled:
        AUTOSTART.unlink(missing_ok=True)
        return
    if not update.LAUNCHER.exists():
        return
    AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
    AUTOSTART.write_text(f"""[Desktop Entry]
Type=Application
Name=Hidra
Comment=Garde l'éclairage du clavier Logitech et gère sa mise en veille
Exec={update.LAUNCHER} --background
Icon={APP_ID}
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
X-KDE-autostart-after=panel
""")


class HidraApp(Adw.Application):
    def __init__(self, background=False):
        super().__init__(application_id=APP_ID)
        self.lighting = LightingService()
        self.lighting.listeners.append(lambda _c: self.refresh_background())
        self._battery_alerted = False
        self.start_hidden = background
        self._held = False
        self._retry_id = None

    def wants_background(self) -> bool:
        """Hidra keeps running without a window while it drives lighting or watches the headset battery."""
        return self.lighting.managing or bool(headset_state().get("battery_alert"))

    def refresh_background(self):
        set_autostart(self.wants_background())

    def _check_headset_battery(self):
        if not headset_state().get("battery_alert") or not headset.available():
            return True

        def read():
            devs = headset.query()
            return headset.battery(devs[0]) if devs else ("", None)

        def got(result):
            status, level = result
            if level is None:
                return
            if status == "en charge" or level > LOW_BATTERY + 5:
                self._battery_alerted = False
            elif level <= LOW_BATTERY and not self._battery_alerted:
                self._battery_alerted = True
                n = Gio.Notification.new("Batterie du casque faible")
                n.set_body(f"Il reste {level} % : pense à le recharger.")
                n.set_icon(Gio.ThemedIcon.new("battery-caution-symbolic"))
                self.send_notification("headset-battery", n)

        run_bg(read, got, lambda _e: None)
        return True

    def keep_in_background(self):
        if not self._held:
            self.hold()
            self._held = True

    def quit_all(self):
        self.lighting.release_all()
        self.quit()

    def do_shutdown(self):
        self.lighting.release_all()
        Adw.Application.do_shutdown(self)

    def _background_scan(self):
        """Without a window: find the devices whose lighting Hidra keeps (they may be off at login)."""
        def found(devices):
            for d in devices:
                if d.kind in ("keyboard", "mouse"):
                    self.lighting.attach(d.key, d.obj, d.kind)

        run_bg(discover, found, lambda _e: None)
        return not self.lighting.controllers  # keep looking every 30 s until one is found

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(str(CSS.parent / "icons"))
        Gtk.Window.set_default_icon_name(APP_ID)
        provider = Gtk.CssProvider()
        provider.load_from_path(str(CSS))
        # above the user's gtk.css (KDE/Breeze writes one), so the theme looks the same everywhere
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER + 100)
        GLib.timeout_add_seconds(20, lambda: (self._check_headset_battery(), False)[1])
        GLib.timeout_add_seconds(300, self._check_headset_battery)

    def do_activate(self):
        if self.start_hidden:
            self.start_hidden = False
            self.keep_in_background()
            if self._background_scan():
                self._retry_id = GLib.timeout_add_seconds(30, self._background_scan)
            return
        win = self.get_active_window() or next(iter(self.get_windows()), None) or MainWindow(self)
        win.set_visible(True)
        win.present()


def main():
    argv = list(sys.argv)
    background = "--background" in argv
    if background:
        argv.remove("--background")
    return HidraApp(background).run(argv)
