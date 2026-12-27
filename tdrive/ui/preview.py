import os
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QImage, QKeySequence, QMovie, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSlider, QStackedWidget,
                               QStyle, QTextBrowser, QVBoxLayout, QWidget)

from ..db import FileRecord
from ..officeview import OFFICE_LIMIT, office_ext, office_html
from . import icons, theme
from .views import human_size
from .widgets import icon_button

IMAGE_LIMIT = 80 * 1024 * 1024
PDF_LIMIT = 300 * 1024 * 1024
TEXT_LIMIT = 2 * 1024 * 1024
_QT_IMAGES = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "svg", "ico"}


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _clock(ms: int) -> str:
    s = max(0, ms // 1000)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def preview_kind(rec: FileRecord) -> str:
    kind = icons.file_kind(rec.name, rec.is_dir)
    if kind == "image" and _ext(rec.name) in _QT_IMAGES:
        return "image"
    if kind in ("video", "audio", "pdf"):
        return kind
    if office_ext(rec.name):
        return "office"
    if kind in ("text", "code") or _ext(rec.name) in ("csv", "srt", "vtt", "log"):
        return "text"
    return "none"


class ImageView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap: Optional[QPixmap] = None
        self.movie: Optional[QMovie] = None
        self._buffer: Optional[QBuffer] = None
        self.scale: Optional[float] = None
        self.offset = QPointF(0, 0)
        self._drag: Optional[QPointF] = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.bar = QFrame(self)
        self.bar.setObjectName("ZoomBar")
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(6, 4, 6, 4)
        bl.setSpacing(2)
        out_btn = icon_button("minus", "Zoom out (-)", 18)
        out_btn.clicked.connect(lambda: self.zoom_by(1 / 1.25))
        self.level = QPushButton("100%")
        self.level.setObjectName("ZoomLevel")
        self.level.setToolTip("Actual size (1)")
        self.level.setCursor(Qt.PointingHandCursor)
        self.level.clicked.connect(lambda: self.set_zoom(1.0))
        in_btn = icon_button("plus", "Zoom in (+)", 18)
        in_btn.clicked.connect(lambda: self.zoom_by(1.25))
        fit_btn = QPushButton("Fit")
        fit_btn.setObjectName("ZoomLevel")
        fit_btn.setToolTip("Fit to window (0)")
        fit_btn.setCursor(Qt.PointingHandCursor)
        fit_btn.clicked.connect(self.fit)
        for w in (out_btn, self.level, in_btn, fit_btn):
            bl.addWidget(w)
        self.bar.hide()

    def _pm(self) -> Optional[QPixmap]:
        pm = self.movie.currentPixmap() if self.movie else self.pixmap
        return None if pm is None or pm.isNull() else pm

    def _area(self) -> QRectF:
        return QRectF(self.rect().adjusted(24, 16, -24, -64))

    def fit_scale(self) -> float:
        pm = self._pm()
        if pm is None:
            return 1.0
        area = self._area()
        return min(area.width() / pm.width(), area.height() / pm.height(), 1.0)

    def current_scale(self) -> float:
        return self.scale if self.scale is not None else self.fit_scale()

    def _target(self) -> QRectF:
        pm = self._pm()
        s = self.current_scale()
        w, h = pm.width() * s, pm.height() * s
        area = self._area()
        c = area.center()
        return QRectF(c.x() - w / 2 + self.offset.x(), c.y() - h / 2 + self.offset.y(), w, h)

    def _clamp(self) -> None:
        pm = self._pm()
        if pm is None:
            return
        s = self.current_scale()
        area = self._area()
        max_x = max(0.0, (pm.width() * s - area.width()) / 2)
        max_y = max(0.0, (pm.height() * s - area.height()) / 2)
        self.offset = QPointF(min(max_x, max(-max_x, self.offset.x())), min(max_y, max(-max_y, self.offset.y())))

    def _changed(self) -> None:
        self._clamp()
        self.level.setText(f"{round(self.current_scale() * 100)}%")
        self.setCursor(Qt.OpenHandCursor if self._pannable() else Qt.ArrowCursor)
        self.update()

    def _pannable(self) -> bool:
        pm = self._pm()
        if pm is None:
            return False
        s = self.current_scale()
        area = self._area()
        return pm.width() * s > area.width() + 1 or pm.height() * s > area.height() + 1

    def zoom_at(self, pos: QPointF, factor: float) -> None:
        if self._pm() is None:
            return
        old = self.current_scale()
        new = min(32.0, max(0.05, old * factor))
        target = self._target()
        rel = QPointF((pos.x() - target.x()) / old, (pos.y() - target.y()) / old)
        self.scale = new
        self.offset = QPointF(0, 0)
        base = self._target()
        self.offset = QPointF(pos.x() - rel.x() * new - base.x(), pos.y() - rel.y() * new - base.y())
        self._changed()

    def zoom_by(self, factor: float) -> None:
        self.zoom_at(self._area().center(), factor)

    def set_zoom(self, scale: float) -> None:
        self.zoom_by(scale / self.current_scale())

    def fit(self) -> None:
        self.scale = None
        self.offset = QPointF(0, 0)
        self._changed()

    def wheelEvent(self, event) -> None:
        steps = event.angleDelta().y() / 120
        if steps:
            self.zoom_at(event.position(), 1.2 ** steps)

    def mouseDoubleClickEvent(self, event) -> None:
        fit = self.fit_scale()
        if abs(self.current_scale() - fit) < 0.01:
            self.zoom_at(event.position(), max(2.0 * fit, 1.0) / fit if fit < 1.0 else 2.0)
        else:
            self.fit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._pannable():
            self._drag = event.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            delta = event.position() - self._drag
            self._drag = event.position()
            self.offset += delta
            self._clamp()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None
        self.setCursor(Qt.OpenHandCursor if self._pannable() else Qt.ArrowCursor)

    def resizeEvent(self, event) -> None:
        self.bar.adjustSize()
        self.bar.move((self.width() - self.bar.width()) // 2, self.height() - self.bar.height() - 14)
        self._changed()

    def set_image(self, data: bytes, animated: bool) -> bool:
        self.clear()
        self.bar.show()
        if animated:
            self._buffer = QBuffer()
            self._buffer.setData(QByteArray(data))
            self._buffer.open(QIODevice.ReadOnly)
            self.movie = QMovie(self._buffer, QByteArray())
            if self.movie.isValid():
                self.movie.frameChanged.connect(self.update)
                self.movie.start()
                self.fit()
                return True
            self.movie = None
        image = QImage.fromData(data)
        if image.isNull():
            return False
        self.pixmap = QPixmap.fromImage(image)
        self.fit()
        return True

    def clear(self) -> None:
        if self.movie:
            self.movie.stop()
        self.movie = None
        self._buffer = None
        self.pixmap = None
        self.scale = None
        self.offset = QPointF(0, 0)
        self.bar.hide()
        self.update()

    def paintEvent(self, event) -> None:
        pm = self._pm()
        if pm is None:
            return
        p = QPainter(self)
        if self.current_scale() < 1.0:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(self._target(), pm, QRectF(pm.rect()))


class MessageView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        self.title = QLabel()
        self.title.setObjectName("EmptyTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.text = QLabel()
        self.text.setObjectName("EmptyText")
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setWordWrap(True)
        self.buttons = QHBoxLayout()
        self.buttons.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon)
        lay.addSpacing(12)
        lay.addWidget(self.title)
        lay.addWidget(self.text)
        lay.addSpacing(14)
        lay.addLayout(self.buttons)

    def show_message(self, rec: Optional[FileRecord], title: str, text: str, actions=()) -> None:
        if rec is not None:
            self.icon.setPixmap(icons.icon_for(rec.name, rec.is_dir, 96))
        self.title.setText(title)
        self.text.setText(text)
        while self.buttons.count():
            w = self.buttons.takeAt(0).widget()
            if w:
                w.deleteLater()
        for label, fn, primary in actions:
            b = QPushButton(label)
            if primary:
                b.setObjectName("Primary")
            b.clicked.connect(fn)
            self.buttons.addWidget(b)


class SeekSlider(QSlider):
    """Jumps straight to the clicked spot instead of creeping one page step at a time."""

    jumped = Signal(int)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.maximum() > 0:
            handle = self.style().pixelMetric(QStyle.PM_SliderLength, None, self)
            span = max(1, self.width() - handle)
            x = event.position().x() - handle / 2
            value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), int(x), span)
            self.setValue(value)
            self.jumped.emit(value)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        event.ignore()


class MediaView(QWidget):
    """Plays video and audio straight from the local WebDAV server, which streams only the chunks being watched."""

    def __init__(self, on_error: Callable[[str], None], parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        self.on_error = on_error
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.8)
        self.player.setAudioOutput(self.audio)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.stage = QStackedWidget()
        self.video = QVideoWidget()
        self.video.setStyleSheet("background: #000;")
        self.player.setVideoOutput(self.video)
        self.cover = QLabel()
        self.cover.setAlignment(Qt.AlignCenter)
        self.stage.addWidget(self.video)
        self.stage.addWidget(self.cover)
        lay.addWidget(self.stage, 1)
        bar = QWidget()
        bar.setObjectName("MediaBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(20, 10, 20, 12)
        bl.setSpacing(12)
        self.play_btn = icon_button("pause", "Play / pause (Space)", 22)
        self.play_btn.clicked.connect(self.toggle)
        self.pos_label = QLabel("0:00")
        self.pos_label.setObjectName("MediaTime")
        self.slider = SeekSlider(Qt.Horizontal)
        self.slider.setObjectName("Seek")
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(lambda ms: self.pos_label.setText(_clock(ms)))
        self.slider.sliderPressed.connect(self._seek_start)
        self.slider.sliderReleased.connect(self._seek_done)
        self.slider.jumped.connect(self.seek)
        self.dur_label = QLabel("0:00")
        self.dur_label.setObjectName("MediaTime")
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setObjectName("Seek")
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(110)
        self.volume.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        self.status = QLabel()
        self.status.setObjectName("MediaTime")
        bl.addWidget(self.play_btn)
        bl.addWidget(self.pos_label)
        bl.addWidget(self.slider, 1)
        bl.addWidget(self.dur_label)
        bl.addSpacing(8)
        bl.addWidget(self.status)
        bl.addWidget(QLabel("Vol"))
        bl.addWidget(self.volume)
        lay.addWidget(bar)
        self._seeking = False
        self._pressed_at = 0
        self.player.positionChanged.connect(self._position)
        self.player.durationChanged.connect(self._duration)
        self.player.playbackStateChanged.connect(self._state)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.errorOccurred.connect(lambda err, text: self.on_error(text or "This file can't be played here"))

    def load(self, url: QUrl, audio_only: bool, rec: FileRecord) -> None:
        self.stage.setCurrentWidget(self.cover if audio_only else self.video)
        if audio_only:
            self.cover.setPixmap(icons.icon_for(rec.name, False, 160))
        self.slider.setRange(0, 0)
        self.pos_label.setText("0:00")
        self.dur_label.setText("0:00")
        self.status.setText("Buffering...")
        self.player.setSource(url)
        self.player.play()

    def stop(self) -> None:
        self.player.stop()
        self.player.setSource(QUrl())

    def toggle(self) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _seek_start(self) -> None:
        self._seeking = True
        self._pressed_at = self.slider.value()

    def _seek_done(self) -> None:
        self._seeking = False
        if self.slider.value() != self._pressed_at:
            self.seek(self.slider.value())

    def seek(self, ms: int) -> None:
        duration = self.player.duration()
        if duration <= 0:
            return
        ms = max(0, min(ms, duration - 1))
        self.slider.setValue(ms)
        self.pos_label.setText(_clock(ms))
        self.player.setPosition(ms)

    def skip(self, seconds: int) -> None:
        self.seek(self.player.position() + seconds * 1000)

    def _position(self, ms: int) -> None:
        if not self._seeking:
            self.slider.setValue(ms)
        self.pos_label.setText(_clock(ms))

    def _duration(self, ms: int) -> None:
        self.slider.setRange(0, ms)
        self.dur_label.setText(_clock(ms))

    def _state(self, state) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        playing = state == QMediaPlayer.PlayingState
        self.play_btn.setIcon(icons.glyph("pause" if playing else "play", theme.TEXT, 22))

    def _media_status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if status in (QMediaPlayer.LoadingMedia, QMediaPlayer.BufferingMedia, QMediaPlayer.StalledMedia):
            self.status.setText("Buffering...")
        else:
            self.status.setText("")


class PreviewDialog(QDialog):
    """Full-window viewer for images, video, audio, PDF and text, without downloading whole files first."""

    def __init__(self, main, records: list[FileRecord], index: int):
        super().__init__(main)
        self.main = main
        self.engine = main.engine
        self.bridge = main.bridge
        self.records = records
        self.index = index
        self._request = 0
        self._media_fallback = False
        self._temp_media: Optional[Path] = None
        self.setObjectName("Preview")
        self.setWindowTitle("Preview")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        geo = main.geometry()
        self.resize(int(geo.width() * 0.94), int(geo.height() * 0.94))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        top = QWidget()
        top.setObjectName("PreviewTop")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 10, 14, 10)
        tl.setSpacing(10)
        self.file_icon = QLabel()
        self.name = QLabel()
        self.name.setObjectName("PreviewName")
        self.meta = QLabel()
        self.meta.setObjectName("PreviewMeta")
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(self.name)
        names.addWidget(self.meta)
        tl.addWidget(self.file_icon)
        tl.addLayout(names, 1)
        self.share_btn = icon_button("upload", "Share link", 20)
        self.share_btn.clicked.connect(lambda: self.main.share_file(self.current))
        self.download_btn = icon_button("download", "Download", 20)
        self.download_btn.clicked.connect(lambda: self.main.download([self.current]))
        self.open_btn = icon_button("open", "Open with the default app", 20)
        self.open_btn.clicked.connect(lambda: self.main.open_file(self.current))
        close = icon_button("close", "Close (Esc)", 20)
        close.clicked.connect(self.close)
        for b in (self.share_btn, self.download_btn, self.open_btn, close):
            tl.addWidget(b)
        lay.addWidget(top)
        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(8, 0, 8, 0)
        self.prev_btn = icon_button("chevron-left", "Previous (Left arrow)", 26)
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        self.next_btn = icon_button("chevron-right", "Next (Right arrow)", 26)
        self.next_btn.clicked.connect(lambda: self.step(1))
        self.stack = QStackedWidget()
        self.image = ImageView()
        self.media = MediaView(self._media_error)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setObjectName("PreviewText")
        self.office = QTextBrowser()
        self.office.setObjectName("PreviewOffice")
        self.office.setOpenLinks(False)
        self.office.setStyleSheet("QTextBrowser#PreviewOffice { background: #ffffff; color: #1f2328; border: none; }")
        self.message = MessageView()
        self.pdf = None
        for w in (self.image, self.media, self.text, self.office, self.message):
            self.stack.addWidget(w)
        bl.addWidget(self.prev_btn)
        bl.addWidget(self.stack, 1)
        bl.addWidget(self.next_btn)
        lay.addWidget(body, 1)
        QShortcut(QKeySequence(Qt.Key_Left), self, activated=lambda: self._arrow(-1))
        QShortcut(QKeySequence(Qt.Key_Right), self, activated=lambda: self._arrow(1))
        QShortcut(QKeySequence(Qt.CTRL | Qt.Key_Left), self, activated=lambda: self.step(-1))
        QShortcut(QKeySequence(Qt.CTRL | Qt.Key_Right), self, activated=lambda: self.step(1))
        QShortcut(QKeySequence(Qt.Key_Space), self, activated=self.media.toggle)
        for keys, action in (((Qt.Key_Plus, Qt.Key_Equal), "in"), ((Qt.Key_Minus,), "out"), ((Qt.Key_0,), "fit"),
                             ((Qt.Key_1,), "actual")):
            for key in keys:
                QShortcut(QKeySequence(key), self, activated=lambda a=action: self.zoom(a))
                QShortcut(QKeySequence(Qt.CTRL | key), self, activated=lambda a=action: self.zoom(a))
        self.show_current()

    def zoom(self, action: str) -> None:
        current = self.stack.currentWidget()
        if current is self.image:
            {"in": lambda: self.image.zoom_by(1.25), "out": lambda: self.image.zoom_by(1 / 1.25),
             "fit": self.image.fit, "actual": lambda: self.image.set_zoom(1.0)}[action]()
        elif self.pdf is not None and current is self.pdf:
            from PySide6.QtPdfWidgets import QPdfView

            if action == "fit":
                self.pdf.setZoomMode(QPdfView.ZoomMode.FitToWidth)
                return
            factor = self.pdf.zoomFactor()
            self.pdf.setZoomMode(QPdfView.ZoomMode.Custom)
            self.pdf.setZoomFactor({"in": factor * 1.25, "out": factor / 1.25, "actual": 1.0}[action])

    @property
    def current(self) -> FileRecord:
        return self.records[self.index]

    def _arrow(self, direction: int) -> None:
        if self.stack.currentWidget() is self.media:
            self.media.skip(10 * direction)
        else:
            self.step(direction)

    def step(self, delta: int) -> None:
        if not self.records:
            return
        new = self.index + delta
        if 0 <= new < len(self.records):
            self.index = new
            self.show_current()

    def _stream_url(self, rec: FileRecord) -> Optional[QUrl]:
        webdav = self.main.webdav
        if not webdav.running:
            return None
        return QUrl(webdav.url + quote(self.engine.db.path_of(rec.id)))

    def _loading(self, rec: FileRecord, text: str = "Loading from your Telegram...") -> None:
        self.message.show_message(rec, rec.name, text)
        self.stack.setCurrentWidget(self.message)

    def _no_preview(self, rec: FileRecord, reason: str) -> None:
        self.message.show_message(rec, "No preview available", reason,
                                  [("Download", lambda: self.main.download([rec]), True),
                                   ("Open with app", lambda: self.main.open_file(rec), False)])
        self.stack.setCurrentWidget(self.message)

    def _drive_path(self, rec: FileRecord) -> Optional[str]:
        drive = getattr(self.main, "drive", None)
        if drive is None or not drive.running:
            return None
        path = drive.letter + self.engine.db.path_of(rec.id).replace("/", "\\")
        return path if os.path.exists(path) else None

    def _media_error(self, text: str) -> None:
        rec = self.current
        if not self._drive_tried:
            self._drive_tried = True
            local = self._drive_path(rec)
            if local is not None:
                self.stack.setCurrentWidget(self.media)
                self.media.load(QUrl.fromLocalFile(local), preview_kind(rec) == "audio", rec)
                return
        if not self._media_fallback and rec.size <= 100 * 1024 * 1024:
            self._media_fallback = True
            request = self._request
            self._loading(rec, "Buffering video for playback...")
            import tempfile
            ext = f".{_ext(rec.name)}" if _ext(rec.name) else ".bin"

            def done(data: bytes) -> None:
                if request != self._request:
                    return
                tmp = Path(tempfile.gettempdir()) / f"tdrive-preview-{rec.id}{ext}"
                tmp.write_bytes(data)
                self._temp_media = tmp
                self.stack.setCurrentWidget(self.media)
                self.media.load(QUrl.fromLocalFile(str(tmp)), preview_kind(rec) == "audio", rec)

            def failed(e: Exception) -> None:
                if request == self._request:
                    self._no_preview(rec, f"{text}. You can download it or open it with another app.")

            self.bridge.run(self.engine.read_bytes(rec, 0, rec.size), done, failed)
            return
        self._no_preview(rec, f"{text}. You can download it or open it with another app.")

    def show_current(self) -> None:
        self._request += 1
        self._media_fallback = False
        self._drive_tried = False
        request = self._request
        self.media.stop()
        self.image.clear()
        rec = self.current
        self.engine.db.touch(rec.id)
        self.file_icon.setPixmap(icons.icon_for(rec.name, False, 28))
        self.name.setText(rec.name)
        self.meta.setText(f"{human_size(rec.size)}  ·  {self.index + 1} of {len(self.records)}")
        self.prev_btn.setEnabled(self.index > 0)
        self.next_btn.setEnabled(self.index < len(self.records) - 1)
        self.share_btn.setVisible(self.main.share is not None and not rec.broken)
        if rec.broken:
            self._no_preview(rec, "This file is damaged: some of its data was deleted from Telegram.")
            return
        kind = preview_kind(rec)
        if kind in ("video", "audio"):
            local = self.engine.local_copy(rec)
            if local is not None:
                self._media_fallback = True
                self.stack.setCurrentWidget(self.media)
                self.media.load(QUrl.fromLocalFile(str(local)), kind == "audio", rec)
                return
            url = self._stream_url(rec)
            if url is None:
                self._media_error("Playback needs the WebDAV server, which is not running")
                return
            self.stack.setCurrentWidget(self.media)
            self.media.load(url, kind == "audio", rec)
            return
        limit = {"image": IMAGE_LIMIT, "pdf": PDF_LIMIT, "text": TEXT_LIMIT, "office": OFFICE_LIMIT}.get(kind)
        if limit is None:
            self._no_preview(rec, "This type of file can't be previewed in TDrive.")
            return
        if kind != "text" and rec.size > limit:
            self._no_preview(rec, f"This file is larger than {human_size(limit)}, too big to preview.")
            return
        self._loading(rec)

        def done(data: bytes) -> None:
            if request != self._request:
                return
            self._render(rec, kind, data)

        def failed(e: Exception) -> None:
            if request == self._request:
                self._no_preview(rec, f"Could not load the file: {e}")

        local = self.engine.local_copy(rec)
        if local is not None:
            with open(local, "rb") as f:
                done(f.read(min(rec.size, limit)))
            return
        self.bridge.run(self.engine.read_bytes(rec, 0, min(rec.size, limit)), done, failed)

    def _render(self, rec: FileRecord, kind: str, data: bytes) -> None:
        if kind == "image":
            if self.image.set_image(data, _ext(rec.name) == "gif"):
                self.stack.setCurrentWidget(self.image)
            else:
                self._no_preview(rec, "This image format can't be shown here.")
        elif kind == "text":
            text = data.decode("utf-8", errors="replace")
            if rec.size > len(data):
                text += f"\n\n[Showing the first {human_size(len(data))} of {human_size(rec.size)}]"
            self.text.setPlainText(text)
            self.stack.setCurrentWidget(self.text)
        elif kind == "pdf":
            self._show_pdf(rec, data)
        elif kind == "office":
            self._show_office(rec, data)

    def _show_office(self, rec: FileRecord, data: bytes) -> None:
        import asyncio

        request = self._request
        self._loading(rec, "Opening document...")

        def shown(html: str) -> None:
            if request == self._request:
                self.office.setHtml(html)
                self.stack.setCurrentWidget(self.office)

        def failed(e: Exception) -> None:
            if request == self._request:
                self._no_preview(rec, f"{e}. You can open it with another app.")

        self.bridge.run(asyncio.to_thread(office_html, rec.name, data), shown, failed)

    def _show_pdf(self, rec: FileRecord, data: bytes) -> None:
        try:
            from PySide6.QtPdf import QPdfDocument
            from PySide6.QtPdfWidgets import QPdfView
        except ImportError:
            self._no_preview(rec, "PDF preview is not available in this installation.")
            return
        if self.pdf is None:
            self.pdf = QPdfView()
            self.pdf.setPageMode(QPdfView.PageMode.MultiPage)
            self.pdf.setZoomMode(QPdfView.ZoomMode.FitToWidth)
            self.pdf.setObjectName("PreviewPdf")
            self.stack.addWidget(self.pdf)
        doc = QPdfDocument(self.pdf)
        self._pdf_buffer = QBuffer()
        self._pdf_buffer.setData(QByteArray(data))
        self._pdf_buffer.open(QIODevice.ReadOnly)
        doc.load(self._pdf_buffer)
        if doc.pageCount() == 0:
            self._no_preview(rec, "This PDF could not be opened.")
            return
        self.pdf.setDocument(doc)
        self.stack.setCurrentWidget(self.pdf)

    def done(self, result: int) -> None:
        self.media.stop()
        super().done(result)

    def closeEvent(self, event) -> None:
        self.media.stop()
        super().closeEvent(event)
