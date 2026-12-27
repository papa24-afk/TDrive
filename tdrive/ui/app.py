import getpass
import logging
import os
import sys
from typing import Optional

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt, QTimer
from PySide6.QtGui import QImageReader
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from ..config import Settings, data_dir
from ..drive import DriveMount, winfsp_status
from ..share import ShareService
from ..engine import Engine
from ..webdav import WebDAVServer
from . import icons, theme
from .bridge import Bridge
from .dialogs import LoginDialog, UnlockDialog
from .main_window import MainWindow


def free_drive_letter() -> Optional[str]:
    for letter in "TUVWXYZSRQPONMLKJIHGFED":
        if not os.path.exists(f"{letter}:\\"):
            return f"{letter}:"
    return None


def make_thumbnail(path: str, edge: int = 360) -> Optional[bytes]:
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and max(size.width(), size.height()) > edge:
        reader.setScaledSize(size.scaled(QSize(edge, edge), Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return None
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    image.save(buf, "JPEG", 82)
    buf.close()
    return bytes(data)


def run(demo: bool = False, minimized: bool = False) -> int:
    if sys.stdout is None or sys.stderr is None:
        log_file = open(data_dir() / "tdrive.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log_file
        sys.stderr = sys.stderr or log_file
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("TDrive")
    app.setWindowIcon(icons.app_icon())
    app.setQuitOnLastWindowClosed(False)
    theme.apply(app)

    instance = "TDrive-" + getpass.getuser() + ("-demo" if demo else "")
    probe = QLocalSocket()
    probe.connectToServer(instance)
    if probe.waitForConnected(400):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(400)
        probe.disconnectFromServer()
        return 0
    single = QLocalServer()
    QLocalServer.removeServer(instance)
    single.listen(instance)

    base = data_dir()
    if demo:
        base = base / "demo"
        base.mkdir(exist_ok=True)
    settings = Settings.load(base)

    def save_settings() -> None:
        settings.save(base)

    engine = Engine(base, settings, demo=demo)
    engine.thumbnailer = make_thumbnail
    engine.start()
    bridge = Bridge(engine)

    try:
        authorized = demo or (engine.api_credentials() is not None
                              and engine.run_sync(engine.connect(), timeout=60))
    except Exception as e:
        logging.warning("Could not connect with saved credentials: %s", e)
        authorized = False
    if not authorized and LoginDialog(bridge, save_settings).exec() != QDialog.Accepted:
        engine.shutdown()
        return 0
    if UnlockDialog(bridge).exec() != QDialog.Accepted:
        engine.shutdown()
        return 0
    try:
        problems = engine.run_sync(engine.open_storage(), timeout=120)
    except Exception as e:
        QMessageBox.critical(None, "TDrive", f"Could not open storage:\n{e}")
        engine.shutdown()
        return 1
    bridge.attach_db()

    webdav = WebDAVServer(engine, settings.webdav_host, settings.webdav_port)
    if not webdav.start():
        problems.append(f"WebDAV server did not start: {webdav.error}")
    if os.path.exists(settings.drive_letter + "\\"):
        free = free_drive_letter()
        if free:
            settings.drive_letter = free
            save_settings()
    drive = DriveMount(engine, settings.drive_letter)
    if settings.auto_mount and winfsp_status() is None:
        if drive.start():
            if not settings.drive_opened and sys.platform == "win32":
                settings.drive_opened = True
                save_settings()
                QTimer.singleShot(1500, lambda: os.startfile(drive.letter + "\\"))
        else:
            problems.append(f"Local disk {settings.drive_letter} was not mounted: {drive.error}")

    share = ShareService(engine, settings.share_port)
    window = MainWindow(bridge, webdav, drive, save_settings, share)

    def bring_to_front() -> None:
        conn = single.nextPendingConnection()
        if conn is not None:
            conn.deleteLater()
        window.show_window()
    single.newConnection.connect(bring_to_front)
    if minimized and window.tray is not None:
        window.hide()
    else:
        window.show()
    resumed = engine.resume_uploads()
    if resumed:
        window.toast.show_message(f"Resuming {resumed} interrupted upload{'s' if resumed != 1 else ''}")
    if problems:
        QMessageBox.warning(window, "TDrive", "Some things need attention:\n\n" + "\n".join(problems))
    code = app.exec()
    share.stop()
    drive.stop()
    webdav.stop()
    engine.shutdown()
    save_settings()
    return code
