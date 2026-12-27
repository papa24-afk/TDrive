from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from . import icons, theme
from .views import human_size
from .widgets import icon_button


class JobRow(QFrame):
    pauseToggled = Signal(int, bool)
    cancelled = Signal(int)
    retried = Signal(int)
    opened = Signal(str)
    located = Signal(int)
    HEIGHT = 68

    def __init__(self, job: dict, parent=None):
        super().__init__(parent)
        self.job_id = job["id"]
        self.state = ""
        self.path = None
        self.setFixedHeight(self.HEIGHT)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 8, 6)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icons.icon_for(job["name"], False, 30))
        ic.setFixedSize(30, 30)
        lay.addWidget(ic)
        mid = QVBoxLayout()
        mid.setSpacing(4)
        self.name = QLabel()
        self.name.setObjectName("JobName")
        self.name.setFixedWidth(196)
        self.name.setText(QFontMetrics(self.name.font()).elidedText(job["name"], Qt.ElideMiddle, 190))
        self.name.setToolTip(job["name"])
        self.status = QLabel()
        self.status.setObjectName("JobStatus")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        mid.addWidget(self.name)
        mid.addWidget(self.bar)
        mid.addWidget(self.status)
        lay.addLayout(mid, 1)
        self.pause_btn = icon_button("pause", "Pause", 16)
        self.pause_btn.clicked.connect(self._toggle)
        self.cancel_btn = icon_button("close", "Cancel", 16)
        self.cancel_btn.clicked.connect(self._cancel_or_retry)
        lay.addWidget(self.pause_btn)
        lay.addWidget(self.cancel_btn)
        self.update_job(job)

    def _toggle(self) -> None:
        self.pauseToggled.emit(self.job_id, self.state != "paused")

    def _cancel_or_retry(self) -> None:
        if self.state in ("failed", "cancelled"):
            self.retried.emit(self.job_id)
        elif self.state == "done" and self.file_id:
            self.located.emit(self.file_id)
        elif self.state == "done" and self.path:
            self.opened.emit(self.path)
        else:
            self.cancelled.emit(self.job_id)

    def update_job(self, job: dict) -> None:
        self.state = job["state"]
        self.path = job.get("path")
        self.file_id = job.get("file_id") if job["kind"] == "upload" else None
        total = max(job["total"], 1)
        done = min(job["done"], total)
        self.bar.setValue(int(1000 * done / total) if job["total"] else (1000 if self.state == "done" else 0))
        self.bar.setProperty("state", self.state)
        self.bar.style().unpolish(self.bar)
        self.bar.style().polish(self.bar)
        verb = "Uploading" if job["kind"] == "upload" else "Downloading"
        via = " via WebDAV" if job.get("source") == "WebDAV" else ""
        if self.state == "running":
            speed = f" · {human_size(int(job['speed']))}/s" if job["speed"] > 0 else ""
            text = f"{human_size(done)} of {human_size(job['total'])}{speed}"
            if job.get("resumed"):
                text = f"Resumed · {text}"
        elif self.state == "queued":
            text = "Waiting to start"
        elif self.state == "paused":
            text = f"Paused · {human_size(done)} of {human_size(job['total'])}"
        elif self.state == "waiting":
            text = f"Rate limited by Telegram, resuming in {job['wait']}s"
        elif self.state == "done" and job["kind"] == "upload" and job.get("dest"):
            text = f"In {job['dest']} · {human_size(job['total'])}"
        elif self.state == "done":
            text = ("Uploaded" if job["kind"] == "upload" else "Downloaded") + f" · {human_size(job['total'])}{via}"
        elif self.state == "cancelled":
            text = "Cancelled"
        else:
            text = f"Failed: {job['error'][:60]}"
        if self.state == "running" and via:
            text = f"{verb}{via} · {text}"
        self.status.setText(text)
        active = self.state in ("running", "queued", "paused", "waiting")
        self.pause_btn.setVisible(active)
        self.pause_btn.setIcon(icons.glyph("play" if self.state == "paused" else "pause", theme.TEXT_2, 16))
        self.pause_btn.setToolTip("Resume" if self.state == "paused" else "Pause")
        if self.state in ("failed", "cancelled") and job.get("can_retry"):
            self.cancel_btn.setIcon(icons.glyph("refresh", theme.TEXT_2, 16))
            self.cancel_btn.setToolTip("Retry")
            self.cancel_btn.setVisible(True)
        elif self.state == "done" and (self.path or self.file_id):
            self.cancel_btn.setIcon(icons.glyph("open", theme.TEXT_2, 16))
            self.cancel_btn.setToolTip("Show in TDrive" if self.file_id else "Show in folder")
            self.cancel_btn.setVisible(True)
        else:
            self.cancel_btn.setIcon(icons.glyph("close", theme.TEXT_2, 16))
            self.cancel_btn.setToolTip("Cancel")
            self.cancel_btn.setVisible(active)


class UploadManager(QFrame):
    pauseToggled = Signal(int, bool)
    cancelled = Signal(int)
    retried = Signal(int)
    clearFinished = Signal()
    opened = Signal(str)
    located = Signal(int)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("Uploader")
        self.setFixedWidth(372)
        self.rows: dict[int, JobRow] = {}
        self.jobs: dict[int, dict] = {}
        self.collapsed = False
        self.top_offset = 72
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(4000)
        self._idle_timer.timeout.connect(self._auto_collapse)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.setGraphicsEffect(shadow)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 6)
        lay.setSpacing(0)
        header = QFrame()
        header.setObjectName("UploaderHeader")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 8, 8, 8)
        self.title = QLabel("Uploads")
        self.title.setObjectName("UploaderTitle")
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("TextLink")
        self.clear_btn.setCursor(Qt.PointingHandCursor)
        self.clear_btn.clicked.connect(self.clearFinished)
        self.toggle_btn = icon_button("chevron-up", "Collapse", 16)
        self.toggle_btn.clicked.connect(self.toggle)
        close_btn = icon_button("close", "Hide", 16)
        close_btn.clicked.connect(self.hide)
        hl.addWidget(self.title)
        hl.addStretch()
        hl.addWidget(self.clear_btn)
        hl.addWidget(self.toggle_btn)
        hl.addWidget(close_btn)
        lay.addWidget(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"QScrollArea, QScrollArea > QWidget > QWidget {{ background: {theme.SURFACE}; }}")
        body = QWidget()
        self.list = QVBoxLayout(body)
        self.list.setContentsMargins(0, 4, 0, 0)
        self.list.setSpacing(0)
        self.list.addStretch()
        self.scroll.setWidget(body)
        lay.addWidget(self.scroll)
        self.hide()

    def toggle(self) -> None:
        self.collapsed = not self.collapsed
        self.scroll.setVisible(not self.collapsed)
        self.toggle_btn.setIcon(icons.glyph("chevron-down" if self.collapsed else "chevron-up", theme.TEXT_2, 16))
        self.toggle_btn.setToolTip("Expand" if self.collapsed else "Collapse")
        self.relayout()

    def update_job(self, job: dict) -> None:
        self.jobs[job["id"]] = job
        row = self.rows.get(job["id"])
        if row is None:
            row = JobRow(job)
            row.pauseToggled.connect(self.pauseToggled)
            row.cancelled.connect(self.cancelled)
            row.retried.connect(self.retried)
            row.opened.connect(self.opened)
            row.located.connect(self.located)
            self.list.insertWidget(0, row)
            self.rows[job["id"]] = row
            self.show()
            self.raise_()
        else:
            row.update_job(job)
        self._update_title()
        self.relayout()

    def remove(self, job_ids: list[int]) -> None:
        for jid in job_ids:
            row = self.rows.pop(jid, None)
            self.jobs.pop(jid, None)
            if row:
                row.deleteLater()
        self._update_title()
        if not self.rows:
            self.hide()
        self.relayout()

    def _update_title(self) -> None:
        active = [j for j in self.jobs.values() if j["state"] in ("running", "queued", "paused", "waiting")]
        ups = sum(1 for j in active if j["kind"] == "upload")
        downs = len(active) - ups
        if active:
            parts = []
            if ups:
                parts.append(f"Uploading {ups} item{'s' if ups != 1 else ''}")
            if downs:
                parts.append(f"Downloading {downs}")
            self.title.setText(", ".join(parts))
        else:
            failed = sum(1 for j in self.jobs.values() if j["state"] == "failed")
            done = sum(1 for j in self.jobs.values() if j["state"] == "done")
            self.title.setText(f"{done} complete" + (f", {failed} failed" if failed else ""))
        self.clear_btn.setVisible(len(active) < len(self.jobs))
        if active:
            self._idle_timer.stop()
            if self.collapsed:
                self.toggle()
        elif self.jobs and not self.collapsed:
            self._idle_timer.start()

    def _auto_collapse(self) -> None:
        idle = not any(j["state"] in ("running", "queued", "paused", "waiting") for j in self.jobs.values())
        if idle and not self.collapsed:
            self.toggle()

    def relayout(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        rows = len(self.rows)
        top = self.top_offset + 6
        room = max(JobRow.HEIGHT, parent.height() - top - 24 - 54)
        body = 0 if self.collapsed else min(4 * JobRow.HEIGHT, max(rows, 1) * JobRow.HEIGHT, room) + 6
        self.setFixedHeight(54 + body)
        self.move(parent.width() - self.width() - 24, top)
        self.raise_()
