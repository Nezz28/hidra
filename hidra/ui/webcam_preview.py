"""Live webcam preview with GStreamer, shown only while the webcam page is on screen."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .widgets import label  # noqa: E402

try:
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst  # noqa: E402

    Gst.init(None)
    AVAILABLE = Gst.ElementFactory.find("appsink") is not None
except (ValueError, ImportError):
    AVAILABLE = False

WIDTH, HEIGHT = 960, 540
SINK = (f"videoconvert ! videoscale ! video/x-raw,format=RGBA,width={WIDTH},height={HEIGHT} ! "
        "appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false")


def pipelines(device: str) -> list[str]:
    """Most webcams send MJPEG at a good frame rate; raw video as a fallback."""
    return [
        f"v4l2src device={device} ! image/jpeg,width=1280,height=720 ! jpegdec ! {SINK}",
        f"v4l2src device={device} ! image/jpeg ! jpegdec ! {SINK}",
        f"v4l2src device={device} ! {SINK}",
    ]


class WebcamPreview(Gtk.Box):
    def __init__(self, device: str, source: str | None = None):
        """source: a GStreamer source to use instead of the webcam (tests)."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("hx-preview")
        self.device = device
        self.source = source
        self.pipeline = None
        self.frames = 0
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, height_request=300, hexpand=True,
                                   can_shrink=True)
        self.picture.add_css_class("hx-preview-picture")
        self.overlay = Gtk.Overlay(child=self.picture)
        self.message = label("", "hx-dim", xalign=0.5, wrap=True, halign=Gtk.Align.CENTER,
                             valign=Gtk.Align.CENTER)
        self.overlay.add_overlay(self.message)
        self.append(self.overlay)
        bar = Gtk.Box(spacing=10)
        bar.append(label("Aperçu en direct : la webcam ne filme que tant que cette page est ouverte.",
                         "hx-dim", hexpand=True, wrap=True))
        self.switch = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
        self.switch.connect("notify::active", lambda s, _p: self.start() if s.get_active() else self.stop(""))
        bar.append(self.switch)
        self.append(bar)
        self.connect("map", lambda _w: self.switch.get_active() and self.start())
        self.connect("unmap", lambda _w: self.stop(""))
        self.connect("unrealize", lambda _w: self.stop(""))

    # ------------------------------------------------------------ pipeline
    def start(self):
        if self.pipeline is not None:
            return
        if not AVAILABLE:
            self._say("Aperçu indisponible : il manque GStreamer (sudo dnf install gstreamer1-plugins-good).")
            return
        self._say("Démarrage de la webcam…")
        candidates = [f"{self.source} ! {SINK}"] if self.source else pipelines(self.device)
        self._try(candidates)

    def _try(self, candidates):
        if not candidates:
            self._say("Impossible d'afficher la webcam. Elle est peut-être utilisée par une autre application "
                      "(appel vidéo, OBS…).")
            return
        try:
            p = Gst.parse_launch(candidates[0])
        except GLib.Error:
            self._try(candidates[1:])
            return
        sink = p.get_by_name("sink")
        sink.connect("new-sample", self._on_sample)
        bus = p.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", lambda _b, m, rest=candidates[1:]: self._failed(p, m, rest))
        self.pipeline = p
        self.frames = 0
        if p.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self._failed(p, None, candidates[1:])

    def _failed(self, p, msg, rest):
        if p is not self.pipeline:
            return
        self._teardown()
        if self.frames == 0:
            self._try(rest)
        else:
            err = msg.parse_error()[0].message if msg else ""
            self._say(f"La webcam s'est arrêtée. {err}")

    def _teardown(self):
        p, self.pipeline = self.pipeline, None
        if p is not None:
            p.get_bus().remove_signal_watch()
            p.set_state(Gst.State.NULL)

    def stop(self, why=""):
        self._teardown()
        self.picture.set_paintable(None)
        self._say(why or "Aperçu en pause.")

    def _say(self, text):
        self.message.set_label(text)
        self.message.set_visible(bool(text))

    # ------------------------------------------------------------ frames (streaming thread)
    def _on_sample(self, sink):
        sample = sink.emit("pull-sample")
        if sample is None:
            return Gst.FlowReturn.OK
        buf = sample.get_buffer()
        s = sample.get_caps().get_structure(0)
        w, h = s.get_value("width"), s.get_value("height")
        ok, info = buf.map(Gst.MapFlags.READ)
        if not ok:
            return Gst.FlowReturn.OK
        data = GLib.Bytes.new(info.data)
        buf.unmap(info)
        GLib.idle_add(self._show, w, h, data)
        return Gst.FlowReturn.OK

    def _show(self, w, h, data):
        if self.pipeline is None:
            return False
        texture = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, data, w * 4)
        self.picture.set_paintable(texture)
        if self.frames == 0:
            self._say("")
        self.frames += 1
        return False
