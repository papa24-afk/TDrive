import logging
from collections import deque
from typing import Callable, Optional
from urllib.parse import quote

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage

from ..categories import category_of
from ..db import FileRecord

log = logging.getLogger(__name__)

EDGE = 360
TIMEOUT_MS = 60_000


def _is_video(rec: FileRecord) -> bool:
    return not rec.is_dir and ((rec.mime or "").startswith("video/") or category_of(rec.name) == "videos")


def _too_dark(image: QImage) -> bool:
    small = image.scaled(16, 16, Qt.IgnoreAspectRatio, Qt.FastTransformation).convertToFormat(QImage.Format_Grayscale8)
    total = sum(small.pixelColor(x, y).value() for x in range(16) for y in range(16))
    return total / 256 < 18


def _jpeg(image: QImage) -> bytes:
    if max(image.width(), image.height()) > EDGE:
        image = image.scaled(QSize(EDGE, EDGE), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    image.save(buf, "JPEG", 82)
    buf.close()
    return bytes(data)


class VideoThumbnailer(QObject):
    """Grabs one frame from each video through the local WebDAV stream, so only a few megabytes are fetched."""

    ready = Signal(int)

    def __init__(self, db, url_base: Callable[[], Optional[str]], parent=None):
        super().__init__(parent)
        self.db = db
        self.url_base = url_base
        self.queue: deque[FileRecord] = deque()
        self.tried: set[int] = set()
        self.player = None
        self.sink = None
        self.current: Optional[FileRecord] = None
        self.targets: list[int] = []
        self.target: Optional[int] = None
        self.paused = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._give_up)

    def add(self, records: list[FileRecord]) -> None:
        fresh = []
        for rec in records:
            if rec.id in self.tried or not _is_video(rec) or rec.size <= 0:
                continue
            self.tried.add(rec.id)
            if not self.db.thumbnail(rec.id):
                fresh.append(rec)
        self.queue.extendleft(reversed(fresh))
        if self.current is None:
            QTimer.singleShot(0, self._next)

    def _ensure_player(self) -> bool:
        if self.player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
        except ImportError:
            return False
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.errorOccurred.connect(lambda *_: self._give_up())
        self.sink.videoFrameChanged.connect(self._frame)
        return True

    def _next(self) -> None:
        if self.current is not None or self.paused:
            return
        base = self.url_base()
        if not self.queue or not base or not self._ensure_player():
            return
        self.current = self.queue.popleft()
        self.targets = []
        self.timer.start(TIMEOUT_MS)
        self.player.setSource(QUrl(base + quote(self.db.path_of(self.current.id))))

    def _status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if self.current is None:
            return
        if status == QMediaPlayer.LoadedMedia and not self.targets:
            duration = self.player.duration()
            if duration > 0:
                self.targets = [min(duration // 10, 90_000), duration // 3, duration // 2]
            else:
                self.targets = [0]
            self._seek()
        elif status == QMediaPlayer.InvalidMedia:
            self._give_up()

    def _seek(self) -> None:
        self.target = self.targets.pop(0)
        self.player.setPosition(self.target)
        self.player.play()

    def _frame(self, frame) -> None:
        if self.current is None or self.target is None:
            return
        if not frame.isValid() or abs(frame.startTime() // 1000 - self.target) > 5_000:
            return
        image = frame.toImage()
        if image.isNull():
            return
        if _too_dark(image) and self.targets:
            self.player.pause()
            self._seek()
            return
        rec = self.current
        try:
            self.db.set_thumbnail(rec.id, _jpeg(image))
        except Exception:
            log.exception("Saving video thumbnail failed")
        self._finish()
        self.ready.emit(rec.id)

    def _give_up(self) -> None:
        if self.current is not None:
            log.info("No thumbnail for %s", self.current.name)
        self._finish()

    def _finish(self) -> None:
        self.timer.stop()
        self.current = None
        self.target = None
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
        QTimer.singleShot(300, self._next)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if paused and self.current is not None:
            self.queue.appendleft(self.current)
            self._finish()
        elif not paused:
            QTimer.singleShot(0, self._next)
