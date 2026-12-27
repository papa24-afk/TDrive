import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from ..gdrive import FOLDER
from ..synced import SyncedFolder, sync_folders
from .bridge import Bridge
from .dialogs import _hint, _primary
from .google import GoogleMoveDialog, _size

_SETUP = {
    "onedrive": "TDrive moves files from the OneDrive folder on this PC, so OneDrive has to be signed in here first:"
                "<ol><li>Click <b>Open OneDrive</b> and sign in to your Microsoft, school or work account.</li>"
                "<li>Wait until your files show in the OneDrive folder in File Explorer. They can stay online-only."
                "</li><li>Come back and click <b>Check again</b>.</li></ol>",
    "icloud": "TDrive moves files from the iCloud Drive folder on this PC, so iCloud for Windows has to be set up first:"
              "<ol><li>Click <b>Get iCloud for Windows</b> and install it from the Microsoft Store.</li>"
              "<li>Open it, sign in with your Apple account and turn on <b>iCloud Drive</b>.</li>"
              "<li>Wait until your files show in the iCloud Drive folder in File Explorer, then click <b>Check again"
              "</b>.</li></ol>",
}
_BIN = {"onedrive": ("https://onedrive.live.com/", "OneDrive's online Recycle bin"),
        "icloud": ("https://www.icloud.com/iclouddrive/", "Recently Deleted on iCloud.com")}


def _open_onedrive() -> None:
    for root in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        base = Path(os.environ.get(root, ""))
        for exe in (base / "Microsoft" / "OneDrive" / "OneDrive.exe", base / "Microsoft OneDrive" / "OneDrive.exe"):
            if exe.is_file():
                os.startfile(exe)
                return
    QDesktopServices.openUrl(QUrl("https://www.microsoft.com/microsoft-365/onedrive/download"))


class SyncedMoveDialog(GoogleMoveDialog):
    """Moves the chosen folders and files out of the OneDrive or iCloud Drive folder into TDrive."""

    def __init__(self, bridge: Bridge, parent=None, service: str = "onedrive"):
        self.folder: Optional[Path] = None
        super().__init__(bridge, parent, service=service)
        url, where = _BIN[service]
        self.trash_url = url
        self.trash_btn.setText(f"Open {self.service_name} online")
        self.freed_note = "moved to the Recycle Bin"
        self.finished_note = (f"{self.service_name} also keeps the removed files in {where} for about 30 days. Empty it "
                              "to get the space back sooner.")

    def _route(self) -> None:
        self.setWindowTitle(self.heading)
        self.error.clear()
        if self.move is not None:
            self._show_page(3)
            return
        if self.folder is None or not self.folder.is_dir():
            self.folder = next(iter(sync_folders(self.service)), None)
        if self.folder is None:
            self._show_page(0)
        else:
            self._show_page(2)
            self._load()

    def _setup_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_hint(_SETUP[self.service]))
        lay.addStretch()
        row = QHBoxLayout()
        pick = QPushButton("Choose folder...")
        pick.clicked.connect(self._choose_folder)
        row.addWidget(pick)
        row.addStretch()
        again = QPushButton("Check again")
        again.clicked.connect(self._check_again)
        row.addWidget(again)
        if self.service == "onedrive":
            start = _primary("Open OneDrive")
            start.clicked.connect(_open_onedrive)
        else:
            start = _primary("Get iCloud for Windows")
            start.clicked.connect(lambda: QDesktopServices.openUrl(
                QUrl("https://apps.microsoft.com/detail/9PKTQ5699M62")))
        row.addWidget(start)
        lay.addLayout(row)
        return page

    def _check_again(self) -> None:
        self._route()
        if self.folder is None:
            self.error.setText(f"{self.service_name} isn't signed in on this PC yet.")

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, f"Your {self.service_name} folder",
                                                str(self.folder or Path.home()))
        if path:
            self.folder = Path(path)
            self._route()

    def _pick_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.account = _hint("")
        lay.addWidget(self.account)
        self.everything = QCheckBox(f"Everything in {self.service_name}")
        self.everything.toggled.connect(self._everything_toggled)
        lay.addWidget(self.everything)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMinimumHeight(120)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(22, 0, 0, 0)
        self.list_lay.setSpacing(6)
        self.list_lay.addStretch()
        scroll.setWidget(self.list_host)
        self.list_host.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        lay.addWidget(scroll, 1)
        self.remove = QCheckBox(f"Remove each file from {self.service_name} once it is safely in TDrive")
        self.remove.setChecked(True)
        lay.addWidget(self.remove)
        lay.addWidget(_hint(f"Files go to the TDrive folder \"{self.service_name}\". A file is only removed after TDrive "
                            "has stored all of it, and it goes to the Recycle Bin. Online-only files are fetched one "
                            "at a time, so keep some free disk space. Emptied folders are left in place."))
        row = QHBoxLayout()
        change = QPushButton("Change folder...")
        change.clicked.connect(self._choose_folder)
        row.addWidget(change)
        self.reload_btn = QPushButton("Refresh")
        self.reload_btn.clicked.connect(self._load)
        row.addWidget(self.reload_btn)
        row.addStretch()
        self.start_btn = _primary("Start moving")
        self.start_btn.clicked.connect(self._start)
        row.addWidget(self.start_btn)
        lay.addLayout(row)
        return page

    def _load(self) -> None:
        self.error.clear()
        try:
            self.drive = drive = SyncedFolder(self.service, self.folder)
        except Exception as e:
            self.folder = None
            self._show_page(0)
            self.error.setText(str(e))
            return
        self.account.setText(f"<b>{self.folder}</b><br>Adding up your files...")
        self.reload_btn.setEnabled(False)

        def failed(e: BaseException) -> None:
            self._reload_done()
            self._fail(e)

        def listed(children: list) -> None:
            self._reload_done()
            self._show_items(children, f"This folder is empty. If your files are in {self.service_name} online, check "
                                       "that it is signed in on this PC, then click Refresh.")

        def counted(usage: tuple[int, int]) -> None:
            if self.drive is drive:
                self.account.setText(f"<b>{self.folder}</b><br>{usage[0]:,} files &middot; {_size(usage[1])}")

        self.bridge.run(drive.children("root"), listed, failed)
        self.bridge.run(drive.usage(), counted, failed)

    def _sources(self) -> tuple[list, list]:
        self.drive.keep_online_only = not self.remove.isChecked()
        return super()._sources()

    def _confirm_text(self) -> str:
        text = (f"Each file is copied into TDrive, checked, and then moved to the Recycle Bin. That also removes it from "
                f"{self.service_name} online and from your other devices.")
        shown = {}
        for label, place in (("Desktop", QStandardPaths.DesktopLocation), ("Documents", QStandardPaths.DocumentsLocation),
                             ("Pictures", QStandardPaths.PicturesLocation)):
            shown[os.path.normcase(os.path.abspath(QStandardPaths.writableLocation(place)))] = label
        own = [shown[p] for p in (os.path.normcase(os.path.abspath(self.folder / meta["name"]))
                                  for box, meta in self.boxes if box.isChecked() and meta["mimeType"] == FOLDER)
               if p in shown]
        if own:
            text += f"\n\nThis includes this PC's own {' and '.join(own)} folder, so those files will leave it."
        return text
