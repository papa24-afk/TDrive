import asyncio
import os
import string
import subprocess
import sys
import threading
import time
from datetime import datetime

from typing import Optional

from PySide6.QtCore import QSize, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout,
                               QWidget)

from ..crypto import WrongPassword
from ..relay import parse_relay
from .bridge import Bridge


RELAY_GUIDE = "https://github.com/papa24-afk/TDrive#cloudflare-relay"


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("DialogTitle")
    return label


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    label.setOpenExternalLinks(True)
    label.setTextInteractionFlags(Qt.TextBrowserInteraction)
    return label


def _primary(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("Primary")
    b.setDefault(True)
    b.setCursor(Qt.PointingHandCursor)
    return b


def _error_label() -> QLabel:
    label = QLabel()
    label.setObjectName("Error")
    label.setWordWrap(True)
    return label


class TextPrompt(QDialog):
    def __init__(self, parent, title: str, label: str, value: str = "", select_stem: bool = False,
                 secret: bool = False, text: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(_title(title))
        if text:
            lay.addWidget(_hint(text))
        self.edit = QLineEdit(value)
        if secret:
            self.edit.setEchoMode(QLineEdit.Password)
        self.edit.setPlaceholderText(label)
        lay.addWidget(self.edit)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = _primary("OK")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        if select_stem and "." in value:
            self.edit.setSelection(0, value.rfind("."))
        else:
            self.edit.selectAll()

    @staticmethod
    def ask(parent, title: str, label: str, value: str = "", select_stem: bool = False, secret: bool = False,
            text: str = "") -> str | None:
        dlg = TextPrompt(parent, title, label, value, select_stem, secret, text)
        if dlg.exec() == QDialog.Accepted and dlg.edit.text().strip():
            return dlg.edit.text().strip()
        return None


def confirm(parent, title: str, text: str, action: str = "OK", danger: bool = False) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(f"<b>{title}</b>")
    box.setInformativeText(text)
    ok = box.addButton(action, QMessageBox.AcceptRole)
    ok.setObjectName("Danger" if danger else "Primary")
    box.addButton("Cancel", QMessageBox.RejectRole)
    box.exec()
    return box.clickedButton() is ok


class LoginDialog(QDialog):
    """Collects API credentials, phone number, login code and optional two-step password."""

    def __init__(self, bridge: Bridge, save_settings, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.engine = bridge.engine
        self.save_settings = save_settings
        self.setWindowTitle("Sign in to Telegram")
        self.setFixedWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 24)
        lay.setSpacing(14)
        lay.addWidget(_title("Connect Telegram"))
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self.error = _error_label()
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch()
        self.next_btn = _primary("Continue")
        self.next_btn.clicked.connect(self._next)
        row.addWidget(self.next_btn)
        lay.addLayout(row)

        page = QWidget()
        f = QFormLayout(page)
        f.setContentsMargins(0, 0, 0, 0)
        f.addRow(_hint("TDrive uses your own free Telegram API key. You only do this once:"
                       "<ol><li>Open <a style='color:#409CFF' href='https://my.telegram.org/apps'>my.telegram.org/apps</a> "
                       "and sign in with your phone number.</li>"
                       "<li>Fill in any app title and short name, choose <b>Desktop</b>, and create the app.</li>"
                       "<li>Copy the <b>App api_id</b> and <b>App api_hash</b> here.</li></ol>"
                       "They stay on this computer."))
        self.api_id = QLineEdit(str(self.engine.settings.api_id or ""))
        self.api_hash = QLineEdit(self.engine.settings.api_hash)
        f.addRow("API ID", self.api_id)
        f.addRow("API hash", self.api_hash)
        self.stack.addWidget(page)

        page = QWidget()
        f = QFormLayout(page)
        f.setContentsMargins(0, 0, 0, 0)
        f.addRow(_hint("Enter your phone number in international format."))
        self.phone = QLineEdit()
        self.phone.setPlaceholderText("+1 555 000 0000")
        f.addRow("Phone", self.phone)
        own = QPushButton("Change API ID and hash")
        own.setObjectName("TextLink")
        own.setCursor(Qt.PointingHandCursor)
        own.clicked.connect(lambda: self._goto(0))
        f.addRow("", own)
        self.stack.addWidget(page)

        page = QWidget()
        f = QFormLayout(page)
        f.setContentsMargins(0, 0, 0, 0)
        f.addRow(_hint("Telegram sent a login code to your other devices."))
        self.code = QLineEdit()
        f.addRow("Code", self.code)
        self.stack.addWidget(page)

        page = QWidget()
        f = QFormLayout(page)
        f.setContentsMargins(0, 0, 0, 0)
        f.addRow(_hint("Your account has two-step verification. Enter your cloud password."))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        f.addRow("Password", self.password)
        self.stack.addWidget(page)
        if self.engine.api_credentials() is not None:
            self.stack.setCurrentIndex(1)
            lay.insertWidget(1, _hint("Sign in with the phone number of your Telegram account. Your files are "
                                      "stored in your own Telegram, encrypted before they leave this computer."))

    def _busy(self, busy: bool) -> None:
        self.next_btn.setEnabled(not busy)
        self.next_btn.setText("Please wait..." if busy else "Continue")
        if busy:
            self.error.clear()

    def _fail(self, e: Exception) -> None:
        self._busy(False)
        self.error.setText(str(e) or e.__class__.__name__)

    def _next(self) -> None:
        page = self.stack.currentIndex()
        if page == 0:
            raw_id, raw_hash = self.api_id.text().strip(), self.api_hash.text().strip()
            if raw_id or raw_hash:
                try:
                    self.engine.settings.api_id = int(raw_id)
                except ValueError:
                    self.error.setText("API ID must be a number")
                    return
                self.engine.settings.api_hash = raw_hash
            else:
                self.engine.settings.api_id, self.engine.settings.api_hash = 0, ""
            if self.engine.api_credentials() is None:
                self.error.setText("Enter an API ID and hash")
                return
            self.save_settings()
            self.engine.client = None
            self._busy(True)
            self.bridge.run(self.engine.connect(), lambda ok: self.accept() if ok else self._goto(1), self._fail)
        elif page == 1:
            phone = self.phone.text().strip()
            if not phone:
                self.error.setText("Enter your phone number")
                return
            self._busy(True)
            self.bridge.run(self._start(phone), self._started, self._fail)
        elif page == 2:
            self._busy(True)
            self.bridge.run(self.engine.sign_in_code(self.code.text().strip()),
                            lambda ok: self.accept() if ok else self._goto(3), self._fail)
        else:
            self._busy(True)
            self.bridge.run(self.engine.sign_in_password(self.password.text()), lambda _: self.accept(), self._fail)

    async def _start(self, phone: str) -> bool:
        if await self.engine.connect():
            return True
        await self.engine.send_code(phone)
        return False

    def _started(self, authorized: bool) -> None:
        if authorized:
            self.accept()
        else:
            self._goto(2)

    def _goto(self, page: int) -> None:
        self._busy(False)
        self.stack.setCurrentIndex(page)


class UnlockDialog(QDialog):
    def __init__(self, bridge: Bridge, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.engine = bridge.engine
        self.creating = not self.engine.vault.exists()
        self.setWindowTitle("Unlock TDrive")
        self.setFixedWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 24)
        lay.setSpacing(12)
        self.title = _title("Unlock your drive")
        self.hint = _hint("Enter your encryption password.")
        lay.addWidget(self.title)
        lay.addWidget(self.hint)
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.Password)
        self.pw.setPlaceholderText("Password")
        lay.addWidget(self.pw)
        self.pw2 = QLineEdit()
        self.pw2.setEchoMode(QLineEdit.Password)
        self.pw2.setPlaceholderText("Confirm password")
        self.pw2.setVisible(self.creating)
        lay.addWidget(self.pw2)
        self.error = _error_label()
        lay.addWidget(self.error)
        row = QHBoxLayout()
        self.switch = QPushButton()
        self.switch.setVisible(False)
        self.switch.clicked.connect(self._toggle_mode)
        row.addWidget(self.switch)
        row.addStretch()
        self.ok = _primary("Unlock")
        self.ok.clicked.connect(self._submit)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.restoring = False
        if self.creating:
            self.title.setText("Getting ready...")
            self.hint.setText("Checking your Telegram for TDrive files you already have.")
            self.pw.setEnabled(False)
            self.ok.setEnabled(False)
            self.bridge.run(self.engine.find_backup(), self._found, lambda e: self._found(False))

    def _found(self, has_backup) -> None:
        self.pw.setEnabled(True)
        self.ok.setEnabled(True)
        self.switch.setVisible(True)
        self._set_mode(bool(has_backup))
        self.pw.setFocus()

    def _set_mode(self, restoring: bool) -> None:
        self.restoring = restoring
        self.error.setText("")
        self.pw2.setVisible(not restoring)
        if restoring:
            self.title.setText("Welcome back")
            self.hint.setText("Your Telegram already has TDrive files. Enter the encryption password you use on "
                              "your other computer or phone to load them here.")
            self.ok.setText("Load my files")
            self.switch.setText("Start an empty drive instead")
        else:
            self.title.setText("Create an encryption password")
            self.hint.setText("Every chunk is encrypted with AES-256-GCM using a key derived from this password "
                              "(PBKDF2-SHA256, 600,000 iterations). It cannot be recovered."
                              + (" A new empty drive will not show the files you already have in TDrive."
                                 if self.switch.text() else ""))
            self.ok.setText("Create")
            self.switch.setText("Load my existing files")
        self.adjustSize()

    def _toggle_mode(self) -> None:
        self._set_mode(not self.restoring)

    def _busy(self, busy: bool) -> None:
        self.ok.setEnabled(not busy)
        if busy:
            self.error.setText("Deriving key...")

    def _fail(self, e: Exception) -> None:
        self.ok.setEnabled(True)
        self.error.setText(str(e) or e.__class__.__name__)

    def _submit(self) -> None:
        pw = self.pw.text()
        if self.creating and self.restoring:
            self._restore()
        elif self.creating:
            if len(pw) < 8:
                self.error.setText("Use at least 8 characters")
                return
            if pw != self.pw2.text():
                self.error.setText("Passwords do not match")
                return
            self._busy(True)
            self.bridge.run(self.engine.create_vault(pw), lambda _: self.accept(), self._fail)
        else:
            self._busy(True)
            self.bridge.run(self.engine.unlock(pw), lambda _: self.accept(), self._fail)

    def _restore(self) -> None:
        if not self.pw.text():
            self.error.setText("Enter the password you used with the backup")
            return
        self._busy(True)
        self.error.setText("Loading your files from Telegram...")
        self.bridge.run(self.engine.restore_index(self.pw.text()), lambda _: self.accept(), self._fail)


class MountDialog(QDialog):
    def __init__(self, webdav, drive, settings, save_settings, parent=None):
        super().__init__(parent)
        self.url = webdav.url
        self.drive = drive
        self.settings = settings
        self.save_settings = save_settings
        self.setWindowTitle("Use TDrive in File Explorer")
        self.setMinimumWidth(660)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 24)
        lay.setSpacing(12)
        lay.addWidget(_title("Use TDrive in File Explorer"))
        tabs = QTabWidget()
        tabs.addTab(self._disk_tab(), "Local disk (recommended)")
        tabs.addTab(self._webdav_tab(webdav.running), "Network drive (WebDAV)")
        lay.addWidget(tabs)
        self.result = _hint("")
        lay.addWidget(self.result)
        self._refresh_disk()

    def _disk_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)
        lay.addWidget(_hint("TDrive appears in This PC as a local disk next to C: and D:. Files open straight "
                            "from Telegram, chunks are decrypted on the fly, and anything you copy in uploads in "
                            "the background. Deleted files go to the TDrive Trash. This uses the free WinFsp "
                            "driver."))
        self.disk_state = QLabel()
        lay.addWidget(self.disk_state)
        self.install_box = QWidget()
        il = QVBoxLayout(self.install_box)
        il.setContentsMargins(0, 0, 0, 0)
        il.addWidget(_hint('Install WinFsp from <a style="color:#409CFF" href="https://winfsp.dev/rel/">'
                           "winfsp.dev/rel</a> (choose the Core component), or run this, then restart TDrive:"))
        il.addLayout(self._code_row("winget install WinFsp.WinFsp"))
        lay.addWidget(self.install_box)
        row = QHBoxLayout()
        self.disk_letter = QComboBox()
        used = {f"{c}:" for c in string.ascii_uppercase[3:] if os.path.exists(f"{c}:\\")} if sys.platform == "win32" else set()
        letters = [f"{c}:" for c in reversed(string.ascii_uppercase[3:])]
        for letter in letters:
            if letter not in used or letter == self.drive.letter:
                self.disk_letter.addItem(letter)
        self.disk_letter.setCurrentText(self.drive.letter)
        row.addWidget(QLabel("Drive letter"))
        row.addWidget(self.disk_letter)
        row.addStretch()
        self.open_btn = QPushButton("Open in File Explorer")
        self.open_btn.clicked.connect(lambda: os.startfile(self.drive.letter + "\\") if sys.platform == "win32"
                                      else None)
        self.unmount_btn = QPushButton("Unmount")
        self.unmount_btn.clicked.connect(self._unmount)
        self.mount_btn = _primary("Mount")
        self.mount_btn.clicked.connect(self._mount)
        row.addWidget(self.open_btn)
        row.addWidget(self.unmount_btn)
        row.addWidget(self.mount_btn)
        lay.addLayout(row)
        self.auto = QCheckBox("Mount automatically when TDrive starts")
        self.auto.setChecked(self.settings.auto_mount)
        self.auto.toggled.connect(self._auto_changed)
        lay.addWidget(self.auto)
        lay.addStretch()
        return w

    def _webdav_tab(self, running: bool) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(10)
        url = self.url
        status = "running" if running else "not running"
        lay.addWidget(_hint(f"Without WinFsp, TDrive can be mapped as a network drive over WebDAV at <b>{url}</b> "
                            f"({status}). It is slower and Windows limits files to 50 MB unless changed below."))
        lay.addWidget(QLabel("<b>1.</b> Open Command Prompt and run:"))
        lay.addLayout(self._code_row(f"net use Z: {url}"))
        lay.addWidget(QLabel("<b>2.</b> If mapping fails, start the Windows WebDAV client (as administrator):"))
        lay.addLayout(self._code_row("sc config WebClient start= auto && net start WebClient"))
        lay.addWidget(QLabel("<b>3.</b> Raise the 50 MB file limit to 4 GB (administrator, then restart WebClient):"))
        lay.addLayout(self._code_row(r"reg add HKLM\SYSTEM\CurrentControlSet\Services\WebClient\Parameters "
                                     r"/v FileSizeLimitInBytes /t REG_DWORD /d 4294967295 /f"))
        lay.addWidget(QLabel("<b>4.</b> To disconnect:"))
        lay.addLayout(self._code_row("net use Z: /delete"))
        if sys.platform == "win32":
            row = QHBoxLayout()
            self.letter = QComboBox()
            self.letter.addItems([f"{c}:" for c in reversed(string.ascii_uppercase[3:])])
            row.addWidget(QLabel("Drive letter"))
            row.addWidget(self.letter)
            row.addStretch()
            unmount = QPushButton("Disconnect")
            unmount.clicked.connect(lambda: self._net(["net", "use", self.letter.currentText(), "/delete", "/y"]))
            mount = QPushButton("Map network drive")
            mount.clicked.connect(lambda: self._net(["net", "use", self.letter.currentText(), self.url]))
            row.addWidget(unmount)
            row.addWidget(mount)
            lay.addLayout(row)
        return w

    def _refresh_disk(self) -> None:
        from ..drive import winfsp_status

        reason = winfsp_status()
        running = self.drive.running
        if reason:
            self.disk_state.setText(f'<span style="color:#FF453A">●</span>&nbsp; {reason}')
        elif running:
            self.disk_state.setText(f'<span style="color:#30D158">●</span>&nbsp; Mounted as '
                                    f"<b>TDrive ({self.drive.letter})</b>")
        else:
            extra = f" ({self.drive.error})" if self.drive.error else ""
            self.disk_state.setText(f'<span style="color:#A1A1A6">●</span>&nbsp; Not mounted{extra}')
        self.install_box.setVisible(bool(reason))
        self.mount_btn.setEnabled(not reason and not running)
        self.unmount_btn.setEnabled(running)
        self.open_btn.setEnabled(running)
        self.disk_letter.setEnabled(not reason and not running)

    def _mount(self) -> None:
        self.drive.letter = self.disk_letter.currentText()
        self.settings.drive_letter = self.drive.letter
        self.save_settings()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok = self.drive.start()
        finally:
            QApplication.restoreOverrideCursor()
        self.result.setText(f"Mounted {self.drive.letter}" if ok else f"Mount failed: {self.drive.error}")
        self._refresh_disk()

    def _unmount(self) -> None:
        busy = self.drive.busy()
        if busy and not confirm(self, "Uploads in progress", f"{busy} file(s) copied to the drive are still "
                                "uploading. They resume the next time the drive is mounted.", "Unmount"):
            return
        self.drive.stop()
        self.result.setText(f"Unmounted {self.drive.letter}")
        self._refresh_disk()

    def _auto_changed(self, on: bool) -> None:
        self.settings.auto_mount = on
        self.save_settings()

    def _code_row(self, text: str) -> QHBoxLayout:
        row = QHBoxLayout()
        field = QLineEdit(text)
        field.setObjectName("Code")
        field.setReadOnly(True)
        field.setCursorPosition(0)
        copy = QPushButton("Copy")
        copy.clicked.connect(lambda: (QGuiApplication.clipboard().setText(text), self.result.setText("Copied")))
        row.addWidget(field, 1)
        row.addWidget(copy)
        return row

    def _net(self, args: list[str]) -> None:
        try:
            out = subprocess.run(args, capture_output=True, text=True, timeout=60,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            text = (out.stdout or out.stderr).strip()
            self.result.setText(text or ("Done" if out.returncode == 0 else f"Exit code {out.returncode}"))
        except Exception as e:
            self.result.setText(str(e))


class SettingsDialog(QDialog):
    def __init__(self, bridge: Bridge, webdav, save_settings, parent=None, share=None, page: int = 0):
        super().__init__(parent)
        self.bridge = bridge
        self.engine = bridge.engine
        self.webdav = webdav
        self.save_settings = save_settings
        self.share = share
        self.setWindowTitle("Settings")
        self.setMinimumSize(680, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(14)
        lay.addWidget(_title("Settings"))
        tabs = QTabWidget()
        tabs.addTab(self._transfer_tab(), "Transfers")
        tabs.addTab(self._sharing_tab(), "Sharing")
        tabs.addTab(self._webdav_tab(), "WebDAV")
        tabs.addTab(self._account_tab(), "Backup and account")
        tabs.setCurrentIndex(page)
        lay.addWidget(tabs, 1)
        self.status = _hint("")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch()
        done = _primary("Done")
        done.clicked.connect(self.accept)
        row.addWidget(done)
        lay.addLayout(row)

    def _transfer_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(16, 16, 16, 16)
        f.setSpacing(12)
        s = self.engine.settings
        self.up_workers = QSpinBox()
        self.up_workers.setRange(1, 8)
        self.up_workers.setValue(s.upload_workers)
        self.down_workers = QSpinBox()
        self.down_workers.setRange(1, 8)
        self.down_workers.setValue(s.download_workers)
        self.files = QSpinBox()
        self.files.setRange(1, 6)
        self.files.setValue(s.parallel_files)
        self.cache = QSpinBox()
        self.cache.setRange(1, 16)
        self.cache.setValue(s.cache_chunks)
        self.retention = QSpinBox()
        self.retention.setRange(1, 365)
        self.retention.setValue(s.trash_retention_days)
        f.addRow("Parallel chunk uploads per file", self.up_workers)
        f.addRow("Parallel chunk downloads (read-ahead)", self.down_workers)
        f.addRow("Files transferred at once", self.files)
        f.addRow("Decrypted chunk cache (x 20 MB)", self.cache)
        f.addRow("Delete trash items after (days)", self.retention)
        self.capacity = QSpinBox()
        self.capacity.setRange(1, 10000)
        self.capacity.setSuffix(" TB")
        self.capacity.setValue(max(1, s.quota_gb // 1024))
        f.addRow("Capacity shown for the drive", self.capacity)
        f.addRow(_hint("Peak memory is about 2 x chunk size x parallel uploads per file, plus the cache. "
                       "File transfer slots apply after restart."))
        return w

    def _webdav_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(16, 16, 16, 16)
        f.setSpacing(12)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(self.engine.settings.webdav_port)
        restart = QPushButton("Apply and restart server")
        restart.clicked.connect(self._restart_dav)
        self.dav_state = _hint("")
        f.addRow("Address", QLabel(self.engine.settings.webdav_host))
        f.addRow("Port", self.port)
        f.addRow("", restart)
        f.addRow("", self.dav_state)
        f.addRow(_hint("The server only listens on the loopback interface and rejects requests for any other "
                       "host name. Any program on this computer can read your files while TDrive is unlocked."))
        self._dav_status()
        return w

    def _sharing_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(16, 16, 16, 16)
        f.setSpacing(12)
        s = self.engine.settings
        f.addRow(_hint("Shared links go through your own free Cloudflare relay. "
                       f"<a style='color:#409CFF' href='{RELAY_GUIDE}'>Set up your relay</a>, then enter its address and "
                       "the key you chose. Everything else in TDrive works without it."))
        self.relay_url = QLineEdit(s.relay_url)
        self.relay_url.setPlaceholderText("https://tdrive-relay.yourname.workers.dev")
        self.relay_key = QLineEdit(s.relay_key)
        self.relay_key.setEchoMode(QLineEdit.Password)
        self.relay_key.setPlaceholderText("The RELAY_KEY you set on Cloudflare")
        self.relay_proxy = QLineEdit(s.relay_proxy)
        self.relay_proxy.setEchoMode(QLineEdit.Password)
        self.relay_proxy.setPlaceholderText("Optional: http://name:password@host:port")
        f.addRow("Relay address", self.relay_url)
        f.addRow("Relay key", self.relay_key)
        f.addRow("Proxy", self.relay_proxy)
        test = QPushButton("Test connection")
        test.clicked.connect(self._test_relay)
        f.addRow("", test)
        self.relay_state = _hint("")
        f.addRow("", self.relay_state)
        return w

    def _relay_values(self) -> tuple[str, str, str]:
        return self.relay_url.text(), self.relay_key.text(), self.relay_proxy.text()

    def _test_relay(self) -> None:
        try:
            relay = parse_relay(*self._relay_values())
        except ValueError as e:
            self.relay_state.setText(str(e))
            return
        if relay is None:
            self.relay_state.setText("Enter your relay address first.")
            return
        self.relay_state.setText("Checking...")
        self.bridge.run(asyncio.to_thread(relay.check),
                        lambda _: self.relay_state.setText("It works. Sharing is ready."),
                        lambda e: self.relay_state.setText(str(e)))

    def _account_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)
        self.account = QLabel("Loading account...")
        lay.addWidget(self.account)
        self.bridge.run(self.engine.account_name(), lambda n: self.account.setText(f"Signed in as <b>{n}</b>"),
                        lambda e: self.account.setText("Account unavailable"))
        lay.addSpacing(8)
        lay.addWidget(_hint("The index maps your files to Telegram messages. Without it the chunks cannot be "
                            "reassembled, so TDrive keeps an encrypted copy in your Saved Messages (automatically "
                            "10 minutes after it changes, so your phone stays up to date)."))
        last = float(self.engine.db.meta("last_backup", "0") or 0)
        self.backup_state = QLabel("Last backup: " + (datetime.fromtimestamp(last).strftime("%b %d %Y, %H:%M")
                                                      if last else "never"))
        lay.addWidget(self.backup_state)
        row = QHBoxLayout()
        backup = QPushButton("Back up index now")
        backup.clicked.connect(self._backup)
        restore = QPushButton("Restore index from backup...")
        restore.clicked.connect(self._restore)
        row.addWidget(backup)
        row.addWidget(restore)
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        logout = QPushButton("Log out of Telegram")
        logout.setObjectName("Danger")
        logout.clicked.connect(self._logout)
        lay.addWidget(logout, 0, Qt.AlignLeft)
        return w

    def _dav_status(self) -> None:
        if self.webdav.running:
            self.dav_state.setText(f"Running at {self.webdav.url}")
        else:
            self.dav_state.setText(f"Stopped {self.webdav.error}")

    def _restart_dav(self) -> None:
        self.engine.settings.webdav_port = self.port.value()
        self.save_settings()
        self.webdav.restart(self.engine.settings.webdav_host, self.port.value())
        self._dav_status()

    def _backup(self) -> None:
        self.backup_state.setText("Backing up...")
        self.bridge.run(self.engine.backup_index(),
                        lambda _: self.backup_state.setText("Last backup: just now"),
                        lambda e: self.backup_state.setText(f"Backup failed: {e}"))

    def _restore(self) -> None:
        pw = TextPrompt.ask(self, "Restore index", "Encryption password of the backup", secret=True)
        if not pw:
            return
        if not confirm(self, "Replace the local index?",
                       "The latest backup from Saved Messages replaces the current index the next time TDrive "
                       "starts. Changes made since that backup will be lost.", "Restore", danger=True):
            return
        self.backup_state.setText("Downloading backup...")
        self.bridge.run(self.engine.restore_index(pw),
                        lambda _: self.backup_state.setText("Restored. Restart TDrive to load it."),
                        lambda e: self.backup_state.setText(f"Restore failed: {e}"))

    def _logout(self) -> None:
        if confirm(self, "Log out?", "TDrive will close. Your files stay in Telegram and the local index is kept.",
                   "Log out", danger=True):
            self.bridge.run(self.engine.log_out(), lambda _: QGuiApplication.quit())

    def accept(self) -> None:
        s = self.engine.settings
        if self.share is not None and self._relay_values() != (s.relay_url, s.relay_key, s.relay_proxy):
            try:
                self.share.set_relay(*self._relay_values())
            except ValueError as e:
                self.status.setText(str(e))
                return
        s.upload_workers = self.up_workers.value()
        s.download_workers = self.down_workers.value()
        s.parallel_files = self.files.value()
        s.cache_chunks = self.cache.value()
        s.trash_retention_days = self.retention.value()
        if self.capacity.value() * 1024 != s.quota_gb:
            s.quota_gb = self.capacity.value() * 1024
            s.quota_custom = True
        self.save_settings()
        super().accept()


class ShareDialog(QDialog):
    _created = Signal(object, object)
    _progress = Signal(object, object, str)

    def __init__(self, share, rec, parent=None):
        super().__init__(parent)
        self.share = share
        self.rec = rec
        self.link = None
        self.setWindowTitle("Share link")
        self.setFixedWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 24)
        lay.setSpacing(12)
        lay.addWidget(_title(f"Share “{rec.name}”"))
        lay.addWidget(_hint("Anyone with this link can view or download — even if TDrive is closed."))
        dur_row = QHBoxLayout()
        dur_row.addWidget(QLabel("Expires after"))
        from PySide6.QtWidgets import QComboBox, QSpinBox
        self.dur_combo = QComboBox()
        for label, mins in (("5 minutes", 5), ("1 hour", 60), ("24 hours", 1440),
                            ("7 days", 10080), ("30 days", 43200),
                            ("1 year", 525600), ("10 years", 5256000), ("Custom...", -1)):
            self.dur_combo.addItem(label, mins)
        self.dur_combo.currentIndexChanged.connect(self._duration_changed)
        dur_row.addWidget(self.dur_combo, 1)
        lay.addLayout(dur_row)
        self.custom_row = QWidget()
        cl = QHBoxLayout(self.custom_row)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)
        self.custom_num = QSpinBox()
        self.custom_num.setRange(1, 999)
        self.custom_num.setValue(2)
        self.custom_unit = QComboBox()
        for ulabel, umult in (("minutes", 1), ("hours", 60), ("days", 1440), ("years", 525600)):
            self.custom_unit.addItem(ulabel, umult)
        self.custom_unit.setCurrentIndex(3)
        self.custom_num.valueChanged.connect(self._duration_changed)
        self.custom_unit.currentIndexChanged.connect(self._duration_changed)
        cl.addWidget(QLabel("Custom duration"))
        cl.addWidget(self.custom_num)
        cl.addWidget(self.custom_unit, 1)
        self.custom_row.setVisible(False)
        lay.addWidget(self.custom_row)
        self.state = QLabel("Choose how long this link should stay active, then click Create link.")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        from PySide6.QtWidgets import QProgressBar
        p_row = QHBoxLayout()
        p_row.setSpacing(10)
        self.pbar = QProgressBar()
        self.pbar.setRange(0, 0)
        self.pbar.setTextVisible(False)
        self.pbar.setFixedHeight(8)
        self.pct_lbl = QLabel("")
        self.pct_lbl.setStyleSheet("color:#A1A1A6; font-weight:600; min-width:38px;")
        p_row.addWidget(self.pbar, 1)
        p_row.addWidget(self.pct_lbl)
        self.pbar_row = QWidget()
        self.pbar_row.setLayout(p_row)
        self.pbar_row.setVisible(False)
        lay.addWidget(self.pbar_row)
        row = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setObjectName("Code")
        self.url.setReadOnly(True)
        self.copy_btn = _primary("Copy link")
        self.copy_btn.clicked.connect(self._copy)
        row.addWidget(self.url, 1)
        row.addWidget(self.copy_btn)
        self.url_row = QWidget()
        self.url_row.setLayout(row)
        self.url_row.setVisible(False)
        lay.addWidget(self.url_row)
        self.info = _hint("")
        lay.addWidget(self.info)
        buttons = QHBoxLayout()
        self.extend_btn = QPushButton("Add 5 minutes")
        self.extend_btn.clicked.connect(self._extend)
        self.stop_btn = QPushButton("Stop sharing")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.clicked.connect(self._stop)
        self.create_btn = _primary("Create link")
        self.create_btn.clicked.connect(self._start_create)
        self.done_btn = QPushButton("Cancel")
        self.done_btn.clicked.connect(self.accept)
        for b in (self.extend_btn, self.stop_btn):
            b.setEnabled(False)
            b.setVisible(False)
            buttons.addWidget(b)
        buttons.addStretch()
        buttons.addWidget(self.create_btn)
        buttons.addWidget(self.done_btn)
        lay.addLayout(buttons)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._progress.connect(self._on_progress)
        self._created.connect(self._on_created)

    def _start_create(self) -> None:
        self.create_btn.setVisible(False)
        self.done_btn.setText("Done")
        self.pbar_row.setVisible(True)
        self.pbar.setRange(0, 0)
        self.pct_lbl.setText("")
        self.state.setText("Connecting to cloud relay...")
        threading.Thread(target=self._create, daemon=True).start()

    def _selected_minutes(self) -> float:
        data = float(self.dur_combo.currentData() or 5)
        if data < 0:
            return float(self.custom_num.value()) * float(self.custom_unit.currentData() or 525600)
        return data

    def _create(self) -> None:
        try:
            link, url = self.share.create(
                self.rec.id,
                minutes=self._selected_minutes(),
                on_progress=lambda d, t, msg: self._progress.emit(d, t, msg),
            )
            self._created.emit(link, url)
        except Exception as e:
            self._created.emit(None, e)

    def _on_progress(self, done, total, msg: str) -> None:
        self.state.setText(msg)
        if not total or total <= 0:
            self.pbar.setRange(0, 0)
            self.pct_lbl.setText("")
        else:
            if self.pbar.maximum() == 0:
                self.pbar.setRange(0, 100)
            pct = max(0, min(100, int(done * 100 / total)))
            self.pbar.setValue(pct)
            self.pct_lbl.setText(f"{pct}%")

    def _duration_changed(self) -> None:
        is_custom = float(self.dur_combo.currentData() or 5) < 0
        self.custom_row.setVisible(is_custom)
        if self.link is not None and not self.link.revoked:
            self.share.set_duration(self.link.token, self._selected_minutes())
            self._tick()

    def _on_created(self, link, result) -> None:
        self.pbar_row.setVisible(False)
        if link is None:
            self.state.setText(f"Could not create a link: {result}")
            self.create_btn.setText("Retry")
            self.create_btn.setVisible(True)
            return
        self.link = link
        self.share.set_duration(self.link.token, self._selected_minutes())
        self.url.setText(result)
        self.url.setCursorPosition(0)
        self.url_row.setVisible(True)
        self.extend_btn.setVisible(True)
        self.stop_btn.setVisible(True)
        self.extend_btn.setEnabled(True)
        self.stop_btn.setEnabled(True)
        self._copy()
        self._tick()
        self._timer.start()

    def _copy(self) -> None:
        if self.url.text():
            QGuiApplication.clipboard().setText(self.url.text())
            self.copy_btn.setText("Copied")
            QTimer.singleShot(1500, lambda: self.copy_btn.setText("Copy link"))

    def _tick(self) -> None:
        if self.link is None:
            return
        left = int(self.link.expires_at - time.time())
        downloads = self.link.downloads
        started = f" · {downloads} download{'s' if downloads != 1 else ''} started" if downloads else ""
        if self.link.revoked:
            self.state.setText("Sharing stopped. The link no longer works.")
            self._timer.stop()
        elif left <= 0:
            self.state.setText(f"Link expired{started}")
            self.extend_btn.setText("Reopen for 5 minutes")
        else:
            if left >= 31536000:
                span = f"{left // 31536000}y {(left % 31536000) // 86400}d"
            elif left >= 86400:
                span = f"{left // 86400}d {(left % 86400) // 3600}h"
            elif left >= 3600:
                span = f"{left // 3600}h {(left % 3600) // 60}m"
            else:
                span = f"{left // 60}:{left % 60:02d}"
            self.state.setText(f'<span style="color:#30D158">●</span>&nbsp; Live · expires in '
                               f"{span}{started}")
            self.extend_btn.setText("Add 5 minutes")

    def _extend(self) -> None:
        if self.link is not None:
            self.share.extend(self.link.token, 5)
            self._tick()

    def _stop(self) -> None:
        if self.link is not None:
            self.share.revoke(self.link.token)
            self.extend_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.extend_btn.setVisible(False)
            self.stop_btn.setVisible(False)
            self.url_row.setVisible(False)
            self.create_btn.setText("Share again")
            self.create_btn.setVisible(True)
            self._tick()


class ActiveLinksDialog(QDialog):
    """Lists all live shared links so the user can open, copy or terminate any of them."""

    def __init__(self, share, parent=None, on_open=None):
        super().__init__(parent)
        self.share = share
        self._on_open = on_open
        self._rows: list[tuple] = []
        self.setWindowTitle("Active shared links")
        self.setFixedWidth(580)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(_title("Active shared links"))
        self.sub = _hint("")
        lay.addWidget(self.sub)
        self.list_box = QVBoxLayout()
        self.list_box.setSpacing(8)
        lay.addLayout(self.list_box)
        buttons = QHBoxLayout()
        self.stop_all_btn = QPushButton("Stop all")
        self.stop_all_btn.setObjectName("Danger")
        self.stop_all_btn.clicked.connect(self._stop_all)
        done = QPushButton("Done")
        done.clicked.connect(self.accept)
        buttons.addWidget(self.stop_all_btn)
        buttons.addStretch()
        buttons.addWidget(done)
        lay.addLayout(buttons)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._rebuild()

    @staticmethod
    def _fmt_left(left: int) -> str:
        if left >= 31536000:
            return f"{left // 31536000}y {(left % 31536000) // 86400}d"
        if left >= 86400:
            return f"{left // 86400}d {(left % 86400) // 3600}h"
        if left >= 3600:
            return f"{left // 3600}h {(left % 3600) // 60}m"
        return f"{left // 60}:{left % 60:02d}"

    def _tick(self) -> None:
        for link, info in self._rows:
            left = max(0, int(link.expires_at - time.time()))
            prefix = "📁 " if link.is_dir else ""
            info.setText(f"<b>{prefix}{link.name}</b> · <span style='color:#9E9EA4'>Expires in {self._fmt_left(left)}</span>")

    def _open_item(self, link) -> None:
        if self._on_open is not None:
            self._on_open(link)
        self.accept()

    def _rebuild(self) -> None:
        self._rows.clear()
        while self.list_box.count():
            item = self.list_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        active = self.share.active_links()
        self.stop_all_btn.setEnabled(bool(active))
        self.sub.setText(f"{len(active)} active link{'s' if len(active) != 1 else ''}" if active else "No active shared links.")
        for link, url in active:
            row_w = QWidget()
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 4, 0, 4)
            rl.setSpacing(8)
            left = max(0, int(link.expires_at - time.time()))
            prefix = "📁 " if link.is_dir else ""
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(4)
            info = QLabel(f"<b>{prefix}{link.name}</b> · <span style='color:#9E9EA4'>Expires in {self._fmt_left(left)}</span>")
            info.setWordWrap(True)
            col.addWidget(info)
            self._rows.append((link, info))
            if url:
                u_box = QLineEdit(url)
                u_box.setObjectName("Code")
                u_box.setReadOnly(True)
                u_box.setCursorPosition(0)
                col.addWidget(u_box)
            rl.addLayout(col, 1)
            if self._on_open is not None:
                op = QPushButton("Open")
                op.clicked.connect(lambda _=False, l=link: self._open_item(l))
                rl.addWidget(op)
            cp = QPushButton("Copy")
            def _copy_url(_=False, u=url, btn=cp):
                QGuiApplication.clipboard().setText(u)
                btn.setText("Copied")
                QTimer.singleShot(1500, lambda b=btn: b.setText("Copy"))
            cp.clicked.connect(_copy_url)
            stp = QPushButton("Stop")
            stp.setObjectName("Danger")
            stp.clicked.connect(lambda _=False, t=link.token: self._stop_one(t))
            rl.addWidget(cp)
            rl.addWidget(stp)
            self.list_box.addWidget(row_w)

    def _stop_one(self, token: str) -> None:
        self.share.revoke(token)
        self._rebuild()

    def _stop_all(self) -> None:
        for link, _ in self.share.active_links():
            self.share.revoke(link.token)
        self._rebuild()


class MoveDialog(QDialog):
    """Folder picker for Move to. Folders being moved, and anything inside them, cannot be chosen."""

    def __init__(self, db, items, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

        from ..db import ROOT_ID
        from . import icons

        self.db = db
        self.chosen: Optional[int] = None
        label = f"“{items[0].name}”" if len(items) == 1 else f"{len(items)} items"
        self.setWindowTitle("Move to")
        self.setMinimumSize(460, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(_title(f"Move {label}"))
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(20, 20))
        self.tree.setObjectName("FolderTree")
        lay.addWidget(self.tree, 1)
        blocked = {i.id for i in items if i.is_dir}
        children: dict[int, list] = {}
        for folder in db.folders():
            children.setdefault(folder.parent_id, []).append(folder)
        folder_icon = QIcon(icons.icon_for("", True, 20))
        root = QTreeWidgetItem([" My Drive"])
        root.setIcon(0, QIcon(icons.glyph_pixmap("drive", "#A1A1A6", 20)))
        root.setData(0, Qt.UserRole, ROOT_ID)
        self.tree.addTopLevelItem(root)
        current_parent = items[0].parent_id if len({i.parent_id for i in items}) == 1 else None

        def add(node, folder_id):
            for folder in children.get(folder_id, []):
                if folder.id in blocked:
                    continue
                item = QTreeWidgetItem([" " + folder.name])
                item.setIcon(0, folder_icon)
                item.setData(0, Qt.UserRole, folder.id)
                node.addChild(item)
                if folder.id == current_parent:
                    item.setText(0, f" {folder.name}  (current)")
                add(item, folder.id)
        add(root, ROOT_ID)
        if current_parent == ROOT_ID:
            root.setText(0, " My Drive  (current)")
        self.tree.expandToDepth(0)
        self.tree.setCurrentItem(root)
        self.current_parent = current_parent
        self.status = _hint("")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        new_btn = QPushButton("New folder")
        new_btn.clicked.connect(self._new_folder)
        row.addWidget(new_btn)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok = _primary("Move here")
        self.ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.tree.itemDoubleClicked.connect(lambda *_: self._accept())
        self.tree.currentItemChanged.connect(self._changed)
        self._changed()

    def _changed(self, *args) -> None:
        item = self.tree.currentItem()
        same = item is not None and item.data(0, Qt.UserRole) == self.current_parent
        self.ok.setEnabled(item is not None and not same)
        self.status.setText("Already in this folder" if same else "")

    def _new_folder(self) -> None:
        from PySide6.QtWidgets import QTreeWidgetItem

        from ..db import NameConflict
        from . import icons

        item = self.tree.currentItem()
        if item is None:
            return
        name = TextPrompt.ask(self, "New folder", "Folder name", "Untitled folder")
        if not name:
            return
        try:
            fid = self.db.mkdir(item.data(0, Qt.UserRole), name)
        except (NameConflict, ValueError) as e:
            self.status.setText(f"Could not create the folder: {e}")
            return
        child = QTreeWidgetItem([" " + name])
        child.setIcon(0, QIcon(icons.icon_for("", True, 20)))
        child.setData(0, Qt.UserRole, fid)
        item.addChild(child)
        item.setExpanded(True)
        self.tree.setCurrentItem(child)

    def _accept(self) -> None:
        item = self.tree.currentItem()
        if item is None or item.data(0, Qt.UserRole) == self.current_parent:
            return
        self.chosen = item.data(0, Qt.UserRole)
        self.accept()


class DetailsDialog(QDialog):
    def __init__(self, main, rec, parent=None):
        super().__init__(parent or main)
        from . import icons
        from .views import human_date, human_size

        db = main.db
        self.setWindowTitle("Details")
        self.setMinimumWidth(500)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(14)
        head = QHBoxLayout()
        pic = QLabel()
        pic.setPixmap(icons.icon_for(rec.name, rec.is_dir, 48))
        head.addWidget(pic)
        title = _title(rec.name)
        title.setWordWrap(True)
        head.addWidget(title, 1)
        lay.addLayout(head)
        form = QFormLayout()
        form.setHorizontalSpacing(22)
        form.setVerticalSpacing(9)

        def row(label: str, value: str, selectable: bool = False) -> None:
            v = QLabel(value)
            v.setWordWrap(True)
            if selectable:
                v.setTextInteractionFlags(Qt.TextSelectableByMouse)
                v.setObjectName("Code")
            name = QLabel(label)
            name.setObjectName("Hint")
            form.addRow(name, v)

        location = main._location(rec) if rec.parent_id else "My Drive"
        if rec.is_dir:
            entries = db.walk_files(rec.id)
            files = [r for r, _ in entries if not r.is_dir]
            row("Type", "Folder")
            row("Contains", f"{len(files):,} files, {len(entries) - len(files):,} folders")
            row("Size", f"{human_size(sum(r.size for r in files))}")
        else:
            kind = (rec.mime or "application/octet-stream").split(";")[0]
            row("Type", kind)
            row("Size", f"{human_size(rec.size)}  ({rec.size:,} bytes)")
        row("Location", location)
        row("Created", human_date(rec.created_at))
        row("Modified", human_date(rec.modified_at))
        if rec.accessed_at:
            row("Last opened", human_date(rec.accessed_at))
        if not rec.is_dir:
            pieces = len(db.chunks(rec.id))
            row("Stored as", f"{pieces:,} encrypted piece{'s' if pieces != 1 else ''} in Saved Messages "
                             f"(AES-256-GCM)")
            row("Status", "Damaged: data was deleted from Telegram" if rec.broken else "Intact")
            row("Offline copy", "Yes" if rec.offline_path else "No")
        row("Starred", "Yes" if rec.starred else "No")
        if rec.sha256:
            row("SHA-256", rec.sha256, selectable=True)
        lay.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addStretch()
        close = _primary("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        lay.addLayout(buttons)
