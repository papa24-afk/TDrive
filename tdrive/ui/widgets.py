from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon
from PySide6.QtWidgets import (QButtonGroup, QScrollArea, QWidgetAction, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QProgressBar, QPushButton, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from ..categories import CATEGORIES
from . import icons, theme
from .views import human_size, ids_from_mime


def icon_button(name: str, tip: str, size: int = 20) -> QToolButton:
    b = QToolButton()
    b.setObjectName("IconButton")
    b.setIcon(icons.glyph(name, theme.TEXT_2, size))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(size + 16, size + 16)
    return b


class Sidebar(QFrame):
    sectionChanged = Signal(str)
    itemsDropped = Signal(str, list)
    moveFromGoogle = Signal()
    moveFromSynced = Signal(str)
    importDriveLink = Signal()
    SECTIONS = [("drive", "My Drive", "drive"), ("recent", "Recent", "clock"), ("starred", "Starred", "star"),
                ("offline", "Offline", "offline"), ("trash", "Trash", "trash")]

    def __init__(self, quota_gb: int, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(248)
        self.quota = max(1, quota_gb) * 1024 ** 3
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 18, 14, 18)
        lay.setSpacing(4)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(30, 30))
        title = QLabel("TDrive")
        title.setObjectName("Brand")
        brand.addWidget(logo)
        brand.addSpacing(6)
        brand.addWidget(title)
        brand.addStretch()
        lay.addLayout(brand)
        lay.addSpacing(18)
        nav = QWidget()
        nav.setObjectName("SidebarNav")
        nav_lay = QVBoxLayout(nav)
        nav_lay.setContentsMargins(0, 0, 0, 0)
        nav_lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, label, glyph in self.SECTIONS:
            b = QPushButton(f"  {label}")
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(icons.glyph(glyph, theme.TEXT_2, 20, active=theme.ACCENT_HI))
            b.setIconSize(QSize(20, 20))
            b.clicked.connect(lambda _=False, k=key: self.sectionChanged.emit(k))
            self.group.addButton(b)
            self.buttons[key] = b
            nav_lay.addWidget(b)
            if key in ("drive", "trash"):
                b.setAcceptDrops(True)
                b.installEventFilter(self)
        self.buttons["drive"].setChecked(True)
        nav_lay.addSpacing(14)
        heading = QLabel("Categories")
        heading.setObjectName("SectionLabel")
        nav_lay.addWidget(heading)
        nav_lay.addSpacing(2)
        self.category_sizes: dict[str, QLabel] = {}
        for key, label, glyph, _ in CATEGORIES:
            b = QPushButton(f"  {label}")
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(icons.glyph(glyph, theme.TEXT_2, 20, active=theme.ACCENT_HI))
            b.setIconSize(QSize(20, 20))
            inner = QHBoxLayout(b)
            inner.setContentsMargins(0, 0, 14, 0)
            inner.addStretch()
            size = QLabel()
            size.setObjectName("CategorySize")
            size.setAttribute(Qt.WA_TransparentForMouseEvents)
            inner.addWidget(size)
            self.category_sizes[key] = size
            section = f"cat:{key}"
            b.clicked.connect(lambda _=False, k=section: self.sectionChanged.emit(k))
            self.group.addButton(b)
            self.buttons[section] = b
            nav_lay.addWidget(b)
        nav_lay.addStretch()
        scroll = QScrollArea()
        scroll.setObjectName("SidebarScroll")
        scroll.setWidget(nav)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setStyleSheet("background: transparent;")
        lay.addWidget(scroll, 1)
        lay.addSpacing(10)
        card = QFrame()
        card.setObjectName("GoogleCard")
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 12)
        cl.setSpacing(6)
        gt = QLabel("Cloud storage full?")
        gt.setObjectName("GoogleTitle")
        gh = QLabel("Move your files here and free up space there.")
        gh.setObjectName("GoogleHint")
        gh.setWordWrap(True)
        gb = QPushButton("Move from Google Drive")
        gb.setObjectName("GoogleMove")
        gb.setCursor(Qt.PointingHandCursor)
        gb.setIcon(icons.glyph("drive", "#FFFFFF", 16))
        gb.clicked.connect(self.moveFromGoogle)
        others = QHBoxLayout()
        others.setSpacing(6)
        for service, name in (("onedrive", "OneDrive"), ("icloud", "iCloud")):
            b = QPushButton(name)
            b.setObjectName("GoogleMove")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"Move files from {name} into TDrive")
            b.clicked.connect(lambda _=False, s=service: self.moveFromSynced.emit(s))
            others.addWidget(b)
        gl = QPushButton("Import from a link")
        gl.setToolTip("Copy files from a Google Drive, OneDrive or iCloud link")
        gl.setObjectName("GoogleLink")
        gl.setCursor(Qt.PointingHandCursor)
        gl.setIcon(icons.glyph("link", theme.ACCENT, 15))
        gl.clicked.connect(self.importDriveLink)
        cl.addWidget(gt)
        cl.addWidget(gh)
        cl.addWidget(gb)
        cl.addLayout(others)
        cl.addWidget(gl)
        lay.addWidget(card)
        lay.addSpacing(10)
        meter = QFrame()
        meter.setObjectName("Meter")
        meter.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        ml = QVBoxLayout(meter)
        ml.setContentsMargins(8, 8, 8, 0)
        ml.setSpacing(8)
        mt = QLabel("Storage")
        mt.setObjectName("MeterTitle")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.used = QLabel()
        self.count = QLabel()
        ml.addWidget(mt)
        ml.addWidget(self.bar)
        ml.addWidget(self.used)
        ml.addWidget(self.count)
        lay.addWidget(meter)

    def eventFilter(self, obj, event) -> bool:
        key = next((k for k, b in self.buttons.items() if b is obj), None)
        if key and event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.DragLeave, QEvent.Drop):
            if event.type() == QEvent.DragLeave:
                obj.setDown(False)
                return False
            ids = ids_from_mime(event.mimeData())
            if not ids:
                return False
            event.setDropAction(Qt.MoveAction)
            event.accept()
            obj.setDown(event.type() != QEvent.Drop)
            if event.type() == QEvent.Drop:
                self.itemsDropped.emit(key, ids)
            return True
        return super().eventFilter(obj, event)

    def set_category_usage(self, usage: dict[str, tuple[int, int]]) -> None:
        for key, label in self.category_sizes.items():
            count, size = usage.get(key, (0, 0))
            label.setText(human_size(size) if count else "")
            self.buttons[f"cat:{key}"].setToolTip(f"{count:,} file{'s' if count != 1 else ''}" if count else
                                                  "No files yet")

    def set_quota(self, quota_gb: int) -> None:
        self.quota = max(1, quota_gb) * 1024 ** 3

    def select(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)
        else:
            checked = self.group.checkedButton()
            if checked:
                self.group.setExclusive(False)
                checked.setChecked(False)
                self.group.setExclusive(True)

    def set_usage(self, used: int, files: int) -> None:
        self.bar.setValue(min(1000, int(1000 * used / self.quota)) if used else 0)
        self.used.setText(f"{human_size(used)} of {human_size(self.quota)} used")
        self.count.setText(f"{files:,} files · encrypted")


class TopBar(QFrame):
    searchChanged = Signal(str)
    viewChanged = Signal(str)
    uploadFiles = Signal()
    uploadFolder = Signal()
    newFolder = Signal()
    openSettings = Signal()
    openMount = Signal()
    signOut = Signal()
    checkFiles = Signal()
    refreshRequested = Signal()
    openLinks = Signal()
    moveFromGoogle = Signal()
    moveFromSynced = Signal(str)
    importDriveLink = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TopBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 16, 20, 8)
        lay.setSpacing(10)
        self.new_btn = QPushButton("  New")
        self.new_btn.setObjectName("NewButton")
        self.new_btn.setIcon(icons.glyph("plus", "#FFFFFF", 18))
        self.new_btn.setIconSize(QSize(18, 18))
        self.new_btn.setCursor(Qt.PointingHandCursor)
        menu = QMenu(self)
        a = menu.addAction(icons.glyph("upload", theme.TEXT, 18), "Upload Files...")
        a.triggered.connect(self.uploadFiles)
        a = menu.addAction(icons.glyph("folder-upload", theme.TEXT, 18), "Upload Folder...")
        a.triggered.connect(self.uploadFolder)
        menu.addSeparator()
        a = menu.addAction(icons.glyph("folder-plus", theme.TEXT, 18), "New Folder")
        a.triggered.connect(self.newFolder)
        menu.addSeparator()
        a = menu.addAction(icons.glyph("drive", theme.TEXT, 18), "Move from Google Drive...")
        a.triggered.connect(self.moveFromGoogle)
        for service, name in (("onedrive", "OneDrive"), ("icloud", "iCloud Drive")):
            a = menu.addAction(icons.glyph("drive", theme.TEXT, 18), f"Move from {name}...")
            a.triggered.connect(lambda _=False, s=service: self.moveFromSynced.emit(s))
        a = menu.addAction(icons.glyph("link", theme.TEXT, 18), "Import from Google Drive, OneDrive or iCloud link...")
        a.triggered.connect(self.importDriveLink)
        self.new_btn.setMenu(menu)
        lay.addWidget(self.new_btn)
        lay.addSpacing(10)
        self.search = QLineEdit()
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("Search in Drive")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(QAction(icons.glyph("search", theme.TEXT_2, 18), "", self.search),
                              QLineEdit.LeadingPosition)
        self.search.setMaximumWidth(720)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(220)
        self._debounce.timeout.connect(lambda: self.searchChanged.emit(self.search.text().strip()))
        self.search.textChanged.connect(lambda _: self._debounce.start())
        lay.addWidget(self.search, 1)
        lay.addStretch(0)
        seg = QFrame()
        seg.setObjectName("Segment")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(2, 2, 2, 2)
        sl.setSpacing(0)
        self.view_group = QButtonGroup(self)
        self.view_buttons = {}
        for key, glyph, tip in (("grid", "grid", "Grid view"), ("list", "list", "List view")):
            b = QToolButton()
            b.setObjectName("SegmentButton")
            b.setCheckable(True)
            b.setIcon(icons.glyph(glyph, theme.TEXT_2, 18, active=theme.TEXT))
            b.setIconSize(QSize(18, 18))
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.viewChanged.emit(k))
            self.view_group.addButton(b)
            self.view_buttons[key] = b
            sl.addWidget(b)
        lay.addWidget(seg)
        self.refresh_btn = icon_button("refresh", "Refresh (get files added from your phone)")
        self.refresh_btn.clicked.connect(self.refreshRequested)
        lay.addWidget(self.refresh_btn)
        self.links_btn = QPushButton(" 0")
        self.links_btn.setIcon(icons.glyph("link", "#30D158", 18))
        self.links_btn.setToolTip("Active shared links — click to manage or stop")
        self.links_btn.setCursor(Qt.PointingHandCursor)
        self.links_btn.setVisible(False)
        self.links_btn.clicked.connect(self.openLinks)
        lay.addWidget(self.links_btn)
        mount = icon_button("mount", "Mount as a network drive")
        mount.clicked.connect(self.openMount)
        settings = icon_button("settings", "Settings")
        settings.clicked.connect(self.openSettings)
        lay.addWidget(mount)
        lay.addWidget(settings)
        lay.addSpacing(4)
        self.profile = {"name": "", "phone": "", "username": "", "photo": None}
        self.avatar = QToolButton()
        self.avatar.setObjectName("Avatar")
        self.avatar.setFixedSize(42, 42)
        self.avatar.setIconSize(QSize(36, 36))
        self.avatar.setCursor(Qt.PointingHandCursor)
        self.avatar.setToolTip("Account")
        self.avatar.clicked.connect(self._account_menu)
        lay.addWidget(self.avatar)
        self.set_profile(self.profile)

    def set_profile(self, profile: dict) -> None:
        self.profile = profile
        self.avatar.setIcon(QIcon(icons.avatar_pixmap(profile.get("name", ""), profile.get("photo"), 36, ring=True)))
        self.avatar.setToolTip(profile.get("name") or "Account")

    def set_active_links(self, count: int, label: str = "") -> None:
        self.links_btn.setVisible(count > 0)
        if count == 1 and label:
            short = label if len(label) <= 18 else label[:15] + "..."
            self.links_btn.setText(f" {short}")
        else:
            self.links_btn.setText(f" {count} shared")

    def _account_menu(self) -> None:
        menu = QMenu(self)
        menu.setMinimumWidth(280)
        header = QWidget()
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 12, 18, 12)
        hl.setSpacing(14)
        pic = QLabel()
        pic.setPixmap(icons.avatar_pixmap(self.profile.get("name", ""), self.profile.get("photo"), 52))
        hl.addWidget(pic)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(self.profile.get("name") or "Telegram account")
        name.setObjectName("ProfileName")
        text.addWidget(name)
        for key in ("username", "phone"):
            if self.profile.get(key):
                sub = QLabel(self.profile[key])
                sub.setObjectName("ProfileSub")
                text.addWidget(sub)
        badge = QLabel("●  Files encrypted before upload")
        badge.setObjectName("ProfileBadge")
        text.addWidget(badge)
        hl.addLayout(text, 1)
        action = QWidgetAction(menu)
        action.setDefaultWidget(header)
        menu.addAction(action)
        menu.addSeparator()
        menu.addAction(icons.glyph("settings", theme.TEXT, 18), "Settings", self.openSettings.emit)
        menu.addAction(icons.glyph("mount", theme.TEXT, 18), "Use in File Explorer", self.openMount.emit)
        menu.addAction(icons.glyph("pin", theme.TEXT, 18), "Check files", self.checkFiles.emit)
        menu.addSeparator()
        menu.addAction(icons.glyph("close", theme.DANGER, 18), "Sign out", self.signOut.emit)
        menu.exec(self.avatar.mapToGlobal(self.avatar.rect().bottomRight()) - QPoint(menu.sizeHint().width(), -6))

    def set_view(self, mode: str) -> None:
        self.view_buttons[mode].setChecked(True)


class Breadcrumbs(QWidget):
    navigate = Signal(int)
    itemsDropped = Signal(int, list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(22, 4, 24, 10)
        self.lay.setSpacing(2)
        self._targets: dict = {}

    def eventFilter(self, obj, event) -> bool:
        fid = self._targets.get(obj)
        if fid is not None and event.type() in (QEvent.DragEnter, QEvent.DragMove, QEvent.DragLeave, QEvent.Drop):
            if event.type() == QEvent.DragLeave:
                obj.setDown(False)
                return False
            ids = ids_from_mime(event.mimeData())
            if not ids:
                return False
            event.setDropAction(Qt.MoveAction)
            event.accept()
            obj.setDown(event.type() != QEvent.Drop)
            if event.type() == QEvent.Drop:
                self.itemsDropped.emit(fid, ids)
            return True
        return super().eventFilter(obj, event)

    def _clear(self) -> None:
        self._targets.clear()
        while self.lay.count():
            item = self.lay.takeAt(0)
            w = item.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _finish(self) -> None:
        self.lay.addStretch()
        for i in range(self.lay.count()):
            w = self.lay.itemAt(i).widget()
            if w is not None:
                w.show()
        self.lay.activate()

    def set_title(self, text: str, subtitle: str = "") -> None:
        self._clear()
        label = QLabel(text)
        label.setObjectName("CrumbCurrent")
        self.lay.addWidget(label)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("CrumbSub")
            self.lay.addWidget(sub, 0, Qt.AlignBottom)
        self._finish()

    def set_path(self, chain: list[tuple[int, str]]) -> None:
        self._clear()
        for i, (fid, name) in enumerate(chain):
            last = i == len(chain) - 1
            if last:
                w = QLabel(name)
                w.setObjectName("CrumbCurrent")
            else:
                w = QPushButton(name)
                w.setObjectName("Crumb")
                w.setCursor(Qt.PointingHandCursor)
                w.clicked.connect(lambda _=False, f=fid: self.navigate.emit(f))
                w.setAcceptDrops(True)
                w.installEventFilter(self)
                self._targets[w] = fid
            self.lay.addWidget(w)
            if not last:
                sep = QLabel()
                sep.setPixmap(icons.glyph_pixmap("chevron-right", theme.TEXT_3, 18))
                self.lay.addWidget(sep)
        self._finish()


class EmptyState(QWidget):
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
        lay.addWidget(self.icon)
        lay.addSpacing(10)
        lay.addWidget(self.title)
        lay.addWidget(self.text)

    def show_state(self, glyph: str, title: str, text: str) -> None:
        self.icon.setPixmap(icons.glyph_pixmap(glyph, theme.TEXT_3, 64))
        self.title.setText(title)
        self.text.setText(text)


class Toast(QLabel):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.hide()
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 160))
        self.setGraphicsEffect(shadow)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, text: str, ms: int = 2600) -> None:
        self.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        self.move((parent.width() - self.width()) // 2, parent.height() - self.height() - 28)
        self.show()
        self.raise_()
        self._timer.start(ms)
