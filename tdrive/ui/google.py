import asyncio
import threading
from typing import Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..gdrive import (EXPORTS, FOLDER, TRASH_URL, GoogleAuth, GoogleDrive, GoogleMove, NotConnected, importable,
                      parse_link, picked)
from ..links import SERVICE_NAMES, link_service, make_reader, resolve_link
from .icons import icon_for

_META = Qt.UserRole
_LOADED = Qt.UserRole + 1
_KIND = {".docx": "Google Doc, comes in as Word", ".xlsx": "Google Sheet, comes in as Excel",
         ".pptx": "Google Slides, comes in as PowerPoint", ".pdf": "Google Drawing, comes in as PDF"}
from .bridge import Bridge
from .dialogs import _error_label, _hint, _primary, _title, confirm


def _size(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unit == "TB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{n} B"


SETUP_STEPS = (
    "TDrive talks to Google Drive through your own Google Cloud project. This is a one-time setup and is free:"
    "<ol>"
    "<li>Open <a href='https://console.cloud.google.com/projectcreate'>Google Cloud</a> and create a project.</li>"
    "<li>Enable the <a href='https://console.cloud.google.com/apis/library/drive.googleapis.com'>Google Drive API"
    "</a>.</li>"
    "<li>Open <a href='https://console.cloud.google.com/auth/overview'>Google Auth Platform</a>, set it up as "
    "<b>External</b>, and under <b>Audience</b> add your Google address as a test user.</li>"
    "<li>Under <a href='https://console.cloud.google.com/auth/clients'>Clients</a>, create a client of type "
    "<b>Desktop app</b> and download its JSON file.</li>"
    "<li>Choose that file below.</li>"
    "</ol>"
    "Google will say the app is unverified when you sign in. That is expected for your own project: choose "
    "<b>Continue</b>. In testing mode Google asks you to sign in again every 7 days."
)


class GoogleMoveDialog(QDialog):
    """Connects a Google account and moves the chosen folders into TDrive.

    With link_mode it only imports share links (Google Drive, OneDrive, iCloud) and needs no account. It is a window of
    its own, not owned by the main one, so it can be minimized and never covers the app."""

    ended = Signal(str)

    def __init__(self, bridge: Bridge, parent=None, link: str = "", link_mode: bool = False,
                 service: str = "google"):
        super().__init__(None, Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint | Qt.WindowMinimizeButtonHint
                         | Qt.WindowCloseButtonHint)
        self._result_seen = True
        self._told = None
        self.service = service
        self.service_name = SERVICE_NAMES[service]
        self.trash_url = TRASH_URL
        self.freed_note = "moved to Google's trash"
        self.finished_note = ("Empty the Google Drive trash to get the space back. Running the move again skips files "
                              "already moved.")
        self.link_mode = link_mode
        self.readers: dict[str, GoogleDrive] = {}
        self.reader: Optional[GoogleDrive] = None
        self.importing = False
        self.bridge = bridge
        self.engine = bridge.engine
        self.auth = GoogleAuth(self.engine.base)
        self.drive: Optional[GoogleDrive] = None
        self.move: Optional[GoogleMove] = None
        self.boxes: list[tuple[QCheckBox, dict]] = []
        self._waiting: Optional[threading.Event] = None
        self.empty_hint: Optional[QLabel] = None
        heading = "Import from a link" if link_mode else self.service_name
        self.heading = heading
        self.setWindowTitle(heading)
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(_title(heading))
        self.pages = QStackedWidget()
        lay.addWidget(self.pages)
        self.error = _error_label()
        lay.addWidget(self.error)
        for page in (self._setup_page, self._connect_page, self._pick_page):
            self.pages.addWidget(QWidget() if link_mode else page())
        self.pages.addWidget(self._progress_page())
        self.pages.addWidget(self._choose_page())
        if link_mode:
            self.pages.addWidget(self._link_page())
        self._link_name = ""
        self._ticking = False
        if link:
            self.link.setText(link)
        self._route()

    def bring_up(self) -> None:
        """Shows the window, starting over when the last result has already been seen."""
        if self.move is not None and not self.active and self._result_seen and not self.isVisible():
            self.move = None
            self.importing = False
            self._route()
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self._fit()
        self.raise_()
        self.activateWindow()
        if not self.active:
            self._result_seen = True

    @property
    def active(self) -> bool:
        return self.move is not None and self.move.progress.phase in ("scanning", "asking", "moving")

    def _route(self) -> None:
        self.setWindowTitle(self.heading)
        self.error.clear()
        if self.move is not None:
            self._show_page(3)
        elif self.link_mode:
            self._show_page(5)
        elif not self.auth.has_client():
            self._show_page(0)
        elif not self.auth.connected:
            self._show_page(1)
        else:
            self._show_page(2)
            self._load()

    def _show_page(self, index: int) -> None:
        for i in range(self.pages.count()):
            policy = QSizePolicy.Preferred if i == index else QSizePolicy.Ignored
            self.pages.widget(i).setSizePolicy(policy, policy)
        self.pages.setCurrentIndex(index)
        self._fit()

    def _fit(self) -> None:
        """Keeps the whole window, buttons included, on the screen."""
        if not self.isVisible() or self.isMinimized():
            return
        room = self.screen().availableGeometry()
        frame = self.frameGeometry()
        edge_w, edge_h = frame.width() - self.width(), frame.height() - self.height()
        self.layout().activate()
        height = max(self.height(), self.layout().totalHeightForWidth(self.width()), 420)
        self.resize(min(self.width(), room.width() - edge_w), min(height, room.height() - edge_h))
        frame = self.frameGeometry()
        QDialog.move(self, self.pos().x() + max(room.left() - frame.left(), min(0, room.right() - frame.right())),
                     self.pos().y() + max(room.top() - frame.top(), min(0, room.bottom() - frame.bottom())))

    def _fail(self, e: BaseException) -> None:
        if isinstance(e, NotConnected):
            self._route()
        self.error.setText(str(e) or e.__class__.__name__)

    def _setup_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_hint(SETUP_STEPS))
        row = QHBoxLayout()
        row.addStretch()
        choose = _primary("Choose client file...")
        choose.clicked.connect(self._choose_client)
        row.addWidget(choose)
        lay.addLayout(row)
        return page

    def _choose_client(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Google client file", "", "JSON files (*.json)")
        if not path:
            return
        try:
            self.auth.set_client(path)
        except Exception as e:
            self.error.setText(str(e))
            return
        self._route()

    def _connect_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_hint("Sign in to the Google account whose Drive is full. Your browser will open; allow "
                            "TDrive to see and manage your Google Drive files, then come back here."))
        row = QHBoxLayout()
        other = QPushButton("Use a different client file")
        other.clicked.connect(self._choose_client)
        row.addWidget(other)
        row.addStretch()
        self.connect_btn = _primary("Connect Google Drive")
        self.connect_btn.clicked.connect(self._connect)
        row.addWidget(self.connect_btn)
        lay.addLayout(row)
        self.waiting_hint = _hint("")
        lay.addWidget(self.waiting_hint)
        lay.addStretch()
        return page

    def _connect(self) -> None:
        if self._waiting is not None:
            self._waiting.set()
            return
        self._waiting = threading.Event()
        cancel = self._waiting
        self.connect_btn.setText("Cancel sign-in")
        self.error.clear()
        self.waiting_hint.setText("Waiting for you to finish signing in to Google in your browser. If Google shows "
                                  "\"Access blocked\", add your Google address as a test user in your Cloud "
                                  "project, then click Cancel sign-in and try again.")

        def finished(_=None, err: Optional[BaseException] = None) -> None:
            self._waiting = None
            self.connect_btn.setText("Connect Google Drive")
            self.waiting_hint.clear()
            if err is not None:
                self.error.setText(str(err))
            else:
                self._route()

        self.bridge.run(asyncio.to_thread(self.auth.authorize, cancel=cancel), finished, lambda e: finished(err=e))

    def _pick_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        link_box = QFrame()
        link_box.setObjectName("GoogleCard")
        ll = QVBoxLayout(link_box)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(8)
        head = QLabel("<b>Import a shared link</b>")
        ll.addWidget(head)
        ll.addWidget(_hint("Paste a Google Drive folder or file link someone shared with you, then choose what to "
                           "copy into TDrive. Google Docs, Sheets and Slides come in as Word, Excel and PowerPoint "
                           "files. Nothing is removed from Google Drive."))
        ll.addLayout(self._link_row("https://drive.google.com/drive/folders/..."))
        lay.addWidget(link_box)
        lay.addWidget(_title("Or move your own Google Drive"))
        self.account = _hint("Loading your Google Drive...")
        lay.addWidget(self.account)
        self.quota_bar = QProgressBar()
        self.quota_bar.setTextVisible(False)
        lay.addWidget(self.quota_bar)
        self.everything = QCheckBox("Everything in My Drive")
        self.everything.toggled.connect(self._everything_toggled)
        lay.addWidget(self.everything)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMinimumHeight(90)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(22, 0, 0, 0)
        self.list_lay.setSpacing(6)
        self.list_lay.addStretch()
        scroll.setWidget(self.list_host)
        self.list_host.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        lay.addWidget(scroll)
        self.remove = QCheckBox("Remove each file from Google Drive once it is safely in TDrive")
        self.remove.setChecked(True)
        lay.addWidget(self.remove)
        lay.addWidget(_hint("Files go to the TDrive folder \"Google Drive\". A file is only removed after its "
                            "copy is checked against Google's checksum, and it goes to the Google Drive trash, "
                            "so you can still restore it there for 30 days. Google Docs, Sheets and Slides are "
                            "skipped: they do not use your Google storage."))
        row = QHBoxLayout()
        out = QPushButton("Disconnect Google")
        out.clicked.connect(self._disconnect)
        row.addWidget(out)
        self.reload_btn = QPushButton("Refresh")
        self.reload_btn.clicked.connect(self._load)
        row.addWidget(self.reload_btn)
        row.addStretch()
        self.start_btn = _primary("Start moving")
        self.start_btn.clicked.connect(self._start)
        row.addWidget(self.start_btn)
        lay.addLayout(row)
        return page

    def _link_row(self, placeholder: str) -> QHBoxLayout:
        row = QHBoxLayout()
        self.link = QLineEdit()
        self.link.setPlaceholderText(placeholder)
        self.link.setClearButtonEnabled(True)
        self.link.returnPressed.connect(self._import_link)
        row.addWidget(self.link, 1)
        self.link_btn = _primary("Import link")
        self.link_btn.clicked.connect(self._import_link)
        row.addWidget(self.link_btn)
        return row

    def _link_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(_hint("Paste a link that is shared with \"Anyone with the link\". For a folder or album you "
                            "choose what to copy. No sign-in is needed and nothing is removed from the original."))
        lay.addLayout(self._link_row("Google Drive, OneDrive or iCloud link"))
        lay.addWidget(_hint("<b>Google Drive</b>: folders and files. Docs, Sheets and Slides come in as Word, Excel "
                            "and PowerPoint.<br>"
                            "<b>OneDrive</b>: folders and files, from personal, school and work accounts.<br>"
                            "<b>iCloud</b>: single iCloud Drive files, and Shared Albums with Public Website turned "
                            "on."))
        lay.addWidget(_hint("Your own OneDrive or iCloud Drive folder on this computer can be added with New > "
                            "Upload Folder."))
        lay.addStretch()
        return page

    def _reader_for(self, service: str) -> GoogleDrive:
        """The signed-in Google account when there is one, since it also opens links shared only with that account."""
        if service == "google" and self.auth.connected:
            if self.drive is None:
                self.drive = GoogleDrive(self.auth)
            return self.drive
        if service not in self.readers:
            self.readers[service] = make_reader(service)
        return self.readers[service]

    def _import_link(self) -> None:
        url = self.link.text().strip()
        try:
            service = link_service(url)
            if service == "google":
                parse_link(url)
        except ValueError as e:
            self.error.setText(str(e))
            return
        self.reader = drive = self._reader_for(service)
        self.error.clear()
        self.link_btn.setEnabled(False)
        self.link_btn.setText("Opening link...")

        def failed(e: BaseException) -> None:
            self.link_btn.setEnabled(True)
            self.link_btn.setText("Import link")
            self._fail(e)

        def resolved(result) -> None:
            self.link_btn.setEnabled(True)
            self.link_btn.setText("Import link")
            sources, files, name, meta = result
            if sources:
                self._open_chooser(meta, name)
            else:
                self._run_import(sources, files, name)

        self.bridge.run(resolve_link(drive, url), resolved, failed)

    def _run_import(self, sources: list, files: list, name: str) -> None:
        self.importing = True
        self._result_seen = False
        self.move = GoogleMove(self.engine, self.reader, sources, False,
                               lambda snap: self.bridge.call_main(self._on_progress, snap),
                               files=files, export_native=True, ask=True)
        self._show_page(3)
        self.error.clear()
        self.state.setText(f"Opening \"{name}\"...")
        self.cancel_btn.setText("Stop")
        self.cancel_btn.setEnabled(True)
        self.trash_btn.hide()
        self.bridge.run(self.move.run(), self._on_progress, self._fail)

    def _choose_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.choose_head = QLabel()
        self.choose_head.setWordWrap(True)
        lay.addWidget(self.choose_head)
        lay.addWidget(_hint("Tick the folders and files you want. Click the arrow next to a folder to choose "
                            "inside it. A ticked folder comes with everything in it."))
        self.tree = QTreeWidget()
        self.tree.setObjectName("GooglePickTree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Name", "Size"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.setMinimumHeight(180)
        self.tree.setUniformRowHeights(True)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.itemChanged.connect(self._ticked)
        lay.addWidget(self.tree, 1)
        self.pick_summary = _hint("")
        lay.addWidget(self.pick_summary)
        row = QHBoxLayout()
        back = QPushButton("Back")
        back.clicked.connect(self._route)
        row.addWidget(back)
        all_btn = QPushButton("Select all")
        all_btn.clicked.connect(lambda: self._tick_all(Qt.Checked))
        row.addWidget(all_btn)
        none_btn = QPushButton("Select none")
        none_btn.clicked.connect(lambda: self._tick_all(Qt.Unchecked))
        row.addWidget(none_btn)
        row.addStretch()
        self.import_btn = _primary("Import selected")
        self.import_btn.clicked.connect(self._import_selected)
        row.addWidget(self.import_btn)
        lay.addLayout(row)
        return page

    def _node(self, meta: dict, state=Qt.Checked) -> QTreeWidgetItem:
        folder = meta.get("mimeType") == FOLDER
        export = EXPORTS.get(meta.get("mimeType", ""))
        shown = meta.get("name", "") + (export[1] if export and not meta.get("name", "").endswith(export[1]) else "")
        size = int(meta.get("size") or 0)
        item = QTreeWidgetItem([meta.get("name", ""), "" if folder or export or size < 0 else _size(size)])
        item.setIcon(0, QIcon(icon_for(shown, folder, 18)))
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, state)
        item.setData(0, _META, meta)
        if export:
            item.setToolTip(0, _KIND.get(export[1], ""))
        if folder:
            item.setData(0, _LOADED, False)
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        return item

    def _open_chooser(self, meta: dict, name: str) -> None:
        self._link_name = name
        self._ticking = True
        self.tree.clear()
        root = self._node(meta)
        self.tree.addTopLevelItem(root)
        self._ticking = False
        self.choose_head.setText(f"<b>{name}</b>")
        self.error.clear()
        self._show_page(4)
        root.setExpanded(True)
        self._summarize()

    def _expand(self, item: QTreeWidgetItem) -> None:
        if item.data(0, _LOADED) is not False:
            return
        item.setData(0, _LOADED, None)
        loading = QTreeWidgetItem(["Loading..."])
        loading.setFlags(Qt.NoItemFlags)
        item.addChild(loading)
        meta = item.data(0, _META)

        def loaded(children) -> None:
            self._ticking = True
            item.removeChild(loading)
            state = Qt.Unchecked if item.checkState(0) == Qt.Unchecked else Qt.Checked
            for child in children:
                if importable(child):
                    item.addChild(self._node(child, state))
            item.setData(0, _LOADED, True)
            if item.childCount() == 0:
                item.setChildIndicatorPolicy(QTreeWidgetItem.DontShowIndicatorWhenChildless)
            self._ticking = False
            self._summarize()

        def failed(e: BaseException) -> None:
            item.removeChild(loading)
            item.setData(0, _LOADED, False)
            item.setExpanded(False)
            self._fail(e)

        self.bridge.run(self.reader.children(meta["id"]), loaded, failed)

    def _ticked(self, item: QTreeWidgetItem, column: int) -> None:
        if self._ticking or column != 0 or not item.flags() & Qt.ItemIsUserCheckable:
            return
        self._ticking = True
        state = item.checkState(0)
        if state == Qt.PartiallyChecked:
            state = Qt.Checked
            item.setCheckState(0, state)
        self._set_down(item, state)
        parent = item.parent()
        while parent is not None:
            states = {parent.child(i).checkState(0) for i in range(parent.childCount())
                      if parent.child(i).flags() & Qt.ItemIsUserCheckable}
            parent.setCheckState(0, states.pop() if len(states) == 1 and Qt.PartiallyChecked not in states
                                 else Qt.PartiallyChecked)
            parent = parent.parent()
        self._ticking = False
        self._summarize()

    def _set_down(self, item: QTreeWidgetItem, state) -> None:
        for i in range(item.childCount()):
            child = item.child(i)
            if child.flags() & Qt.ItemIsUserCheckable:
                child.setCheckState(0, state)
                self._set_down(child, state)

    def _tick_all(self, state) -> None:
        root = self.tree.topLevelItem(0)
        if root is not None:
            root.setCheckState(0, state)

    def _tree_nodes(self, item: QTreeWidgetItem) -> dict:
        state = {Qt.Checked: "all", Qt.PartiallyChecked: "some"}.get(item.checkState(0), "none")
        children = [self._tree_nodes(item.child(i)) for i in range(item.childCount())
                    if item.child(i).flags() & Qt.ItemIsUserCheckable]
        return {"meta": item.data(0, _META), "state": state, "children": children}

    def _summarize(self) -> None:
        root = self.tree.topLevelItem(0)
        if root is None:
            return
        sources, files = picked([self._tree_nodes(root)])
        parts = []
        if sources:
            parts.append(f"{len(sources)} folder{'s' if len(sources) != 1 else ''} with everything in "
                         + ("them" if len(sources) != 1 else "it"))
        if files:
            size = sum(max(0, f.size) for f in files)
            parts.append(f"{len(files)} file{'s' if len(files) != 1 else ''}" + (f" ({_size(size)})" if size else ""))
        self.pick_summary.setText("Selected: " + " and ".join(parts) if parts else "Nothing selected yet.")
        self.import_btn.setEnabled(bool(parts))

    def _import_selected(self) -> None:
        root = self.tree.topLevelItem(0)
        if root is None:
            return
        sources, files = picked([self._tree_nodes(root)])
        if not sources and not files:
            self.error.setText("Tick at least one folder or file.")
            return
        self._run_import(sources, files, self._link_name)

    def _disconnect(self) -> None:
        self.auth.disconnect()
        self._route()

    def _everything_toggled(self, on: bool) -> None:
        for box, _ in self.boxes:
            box.setChecked(on)
            box.setEnabled(not on)

    def _load(self) -> None:
        if self.drive is None:
            self.drive = GoogleDrive(self.auth)
        drive = self.drive
        self.reload_btn.setEnabled(False)
        self.reload_btn.setText("Refreshing...")

        async def load():
            return await drive.about(), await drive.children("root")

        def failed(e: BaseException) -> None:
            self._reload_done()
            self._fail(e)

        self.bridge.run(load(), self._loaded, failed)

    def _reload_done(self) -> None:
        self.reload_btn.setEnabled(True)
        self.reload_btn.setText("Refresh")

    def _loaded(self, result) -> None:
        self._reload_done()
        self.error.clear()
        about, children = result
        user = about.get("user", {})
        quota = about.get("storageQuota", {})
        used, limit = int(quota.get("usage") or 0), int(quota.get("limit") or 0)
        in_drive = int(quota.get("usageInDrive") or 0)
        trash = int(quota.get("usageInDriveTrash") or 0)
        text = f"<b>{user.get('displayName', '')}</b> &middot; {user.get('emailAddress', '')}<br>"
        text += (f"{_size(used)} of {_size(limit)} used" if limit else f"{_size(used)} used")
        text += f" &middot; Drive files {_size(in_drive)}"
        if trash:
            text += f" &middot; {_size(trash)} already in Google's trash"
        self.account.setText(text)
        self.quota_bar.setRange(0, 1000)
        self.quota_bar.setValue(int(1000 * used / limit) if limit else 0)
        self._show_items(children, "There are no files in My Drive to move. Add some, then click Refresh.")

    def _show_items(self, children: list, empty: str) -> None:
        if self.empty_hint is not None:
            self.empty_hint.deleteLater()
            self.empty_hint = None
        for box, _ in self.boxes:
            box.deleteLater()
        self.boxes = []
        for f in children:
            if f["mimeType"].startswith("application/vnd.google-apps.") and f["mimeType"] != FOLDER:
                continue
            label = f["name"] + ("" if f["mimeType"] == FOLDER else f"  ({_size(int(f.get('size') or 0))})")
            box = QCheckBox(label)
            self.list_lay.insertWidget(self.list_lay.count() - 1, box)
            self.boxes.append((box, f))
        if not self.boxes:
            self.empty_hint = _hint(empty)
            self.list_lay.insertWidget(0, self.empty_hint)
        self._everything_toggled(self.everything.isChecked())

    def _sources(self) -> tuple[list, list]:
        if self.everything.isChecked():
            return [("root", "")], []
        return picked([{"meta": meta, "state": "all"} for box, meta in self.boxes if box.isChecked()])

    def _confirm_text(self) -> str:
        return ("Each file is copied into TDrive, checked, and then moved to your Google Drive trash. Empty Google's "
                "trash afterwards to get the space back.")

    def _start(self) -> None:
        self.importing = False
        sources, files = self._sources()
        if not sources and not files:
            self.error.setText("Choose what to move first.")
            return
        remove = self.remove.isChecked()
        if remove and not confirm(self, "Move to TDrive", self._confirm_text(), "Start moving"):
            return
        self._result_seen = False
        self.move = GoogleMove(self.engine, self.drive, sources, remove,
                               lambda snap: self.bridge.call_main(self._on_progress, snap), files=files, ask=True)
        self._show_page(3)
        self.error.clear()
        self.state.setText(f"Looking through your {self.service_name}...")
        self.cancel_btn.setText("Stop")
        self.cancel_btn.setEnabled(True)
        self.trash_btn.hide()
        self.bridge.run(self.move.run(), self._on_progress, self._fail)

    def _progress_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.state = QLabel()
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 0)
        lay.addWidget(self.bar)
        self.current = _hint("")
        lay.addWidget(self.current)
        self.summary = _hint("")
        lay.addWidget(self.summary)
        self.ask_box = QWidget()
        ask_row = QHBoxLayout(self.ask_box)
        ask_row.setContentsMargins(0, 6, 0, 0)
        self.ask_btns = {}
        for choice, text in (("replace", "Replace"), ("keep", "Keep both"), ("skip", "Skip")):
            btn = _primary(text) if choice == "replace" else QPushButton(text)
            btn.clicked.connect(lambda _=False, c=choice: self._answer(c))
            self.ask_btns[choice] = btn
            ask_row.addWidget(btn)
        ask_row.addStretch()
        self.ask_box.hide()
        lay.addWidget(self.ask_box)
        lay.addStretch(1)
        self.background_hint = _hint("You can minimize or close this window. It keeps going in the background, and "
                                     "TDrive tells you when it is finished.")
        lay.addWidget(self.background_hint)
        row = QHBoxLayout()
        self.trash_btn = QPushButton("Open Google Drive trash")
        self.trash_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.trash_url)))
        row.addWidget(self.trash_btn)
        row.addStretch()
        self.cancel_btn = QPushButton("Stop")
        self.cancel_btn.clicked.connect(self._stop_or_close)
        row.addWidget(self.cancel_btn)
        self.minimize_btn = _primary("Minimize")
        self.minimize_btn.clicked.connect(self.showMinimized)
        row.addWidget(self.minimize_btn)
        lay.addLayout(row)
        return page

    def _stop_or_close(self) -> None:
        if self.active:
            self.move.cancel()
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText("Stopping after this file...")
        else:
            self._result_seen = True
            self.close()

    def _answer(self, choice: str) -> None:
        if self.move is not None:
            self.ask_box.hide()
            self.move.answer(choice)

    def _show_question(self, p: dict) -> None:
        n = p["existing"]
        many = n != 1
        question = f"{n:,} file{'s are' if many else ' is'} already in TDrive"
        self.setWindowTitle(f"Waiting for you - {self.heading}")
        self.state.setText(f"<b>{question}</b>")
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        names = "\n".join(p["existing_names"]) + (f"\nand {n - len(p['existing_names']):,} more"
                                                  if n > len(p["existing_names"]) else "")
        self.current.setText(names)
        self.summary.setText(f"<b>Replace</b>: use the new version. The old one goes to the TDrive Trash.<br>"
                             f"<b>Keep both</b>: add the new one with a number after its name.<br>"
                             f"<b>Skip</b>: leave {'them' if many else 'it'} as {'they are' if many else 'it is'}.")
        self.ask_box.show()
        self._fit()
        if not (self.isVisible() and not self.isMinimized() and self.isActiveWindow()):
            if not self.isVisible():
                self.showMinimized()
            QApplication.alert(self)
            self.ended.emit(f"{self.heading} is waiting for you: {question}. Replace, keep both or skip?")

    def _on_progress(self, p: Optional[dict]) -> None:
        if not p:
            return
        phase = p["phase"]
        running = phase in ("scanning", "asking", "moving")
        if phase == "asking":
            self.background_hint.hide()
            self.minimize_btn.show()
            if self.move is not None and self.move.choice is None:
                self._show_question(p)
            return
        self.ask_box.hide()
        self.background_hint.setVisible(running)
        self.minimize_btn.setVisible(running)
        if phase == "scanning":
            self._result_seen = False
            self.setWindowTitle(f"Looking through files - {self.heading}")
            where = "the shared link" if self.importing else f"your {self.service_name}"
            self.state.setText(f"Looking through {where}... {p['found']:,} items found")
            self.bar.setRange(0, 0)
            return
        total = max(1, p["bytes_total"])
        done = min(total, p["bytes_done"] + p.get("current_bytes", 0))
        self.bar.setRange(0, 1000)
        self.bar.setValue(1000 if phase == "done" else int(1000 * done / total))
        head = {"moving": "Importing" if self.importing else "Moving", "done": "Finished", "cancelled": "Stopped",
                "failed": "Stopped"}[phase]
        pct = f" ({100 * done // total}%)" if phase == "moving" else ""
        self.setWindowTitle(f"{100 * done // total}% - {self.heading}" if running else f"{head} - {self.heading}")
        self.state.setText(f"<b>{head}</b>: {p['files_done']:,} of {p['files_total']:,} files "
                           f"&middot; {_size(done)} of {_size(p['bytes_total'])}{pct}")
        self.current.setText(p["current"])
        notes = []
        if p["freed"]:
            notes.append(f"{_size(p['freed'])} {self.freed_note}")
        if p["skipped_native"]:
            notes.append(f"{p['skipped_native']:,} Google Docs/Sheets/Slides skipped")
        if p["skipped_shared"]:
            notes.append(f"{p['skipped_shared']:,} shared files copied but left in place (not yours)")
        if p["skipped_existing"]:
            n = p["skipped_existing"]
            notes.append(f"{n:,} file{'s' if n != 1 else ''} already in TDrive skipped")
        if p["failed"]:
            first = p["failed"][0]
            notes.append(f"{len(p['failed']):,} failed "
                         f"(first: {first['name']}: {first['error']})")
        if p["error"]:
            notes.append(p["error"])
        self.summary.setText("<br>".join(notes))
        if phase in ("done", "cancelled", "failed"):
            self.cancel_btn.setEnabled(True)
            self.cancel_btn.setText("Done")
            self.trash_btn.setVisible(p["freed"] > 0)
            if self.importing and phase == "done":
                self.summary.setText((self.summary.text() + "<br>" if self.summary.text() else "")
                                     + f"Find it in the TDrive folder \"{self.move.dest}\". If you import the "
                                       "same link again, TDrive asks before replacing anything.")
            if p["freed"]:
                self.summary.setText(self.summary.text() + "<br>" + self.finished_note)
            self._announce(p, head)

    def _announce(self, p: dict, head: str) -> None:
        """Tells the main window once, when the result came in while this window was out of sight."""
        if self._result_seen:
            return
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            self._result_seen = True
            return
        if self._told is self.move:
            return
        self._told = self.move
        good = p["files_done"] - len(p["failed"])
        text = f"{head}: {good:,} file{'s' if good != 1 else ''} added to the TDrive folder \"{self.move.dest}\""
        if p["failed"]:
            text += f". {len(p['failed']):,} couldn't be copied"
        elif p["error"]:
            text = f"{self.heading} stopped: {p['error']}"
        self.ended.emit(text)
