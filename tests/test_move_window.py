import asyncio
import os
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from test_gdrive import make_engine

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Sync folders are a Windows feature")


def test_move_runs_while_minimized_and_reports_once(tmp_path, monkeypatch):
    from tdrive.ui.bridge import Bridge
    from tdrive.ui.cloudmove import SyncedMoveDialog

    app = QApplication.instance() or QApplication([])

    def spin(until, limit=20):
        end = time.time() + limit
        while time.time() < end and not until():
            app.processEvents()
            time.sleep(0.01)
        assert until()

    base = tmp_path / "OneDrive"
    base.mkdir()
    for n in range(3):
        (base / f"{n}.bin").write_bytes(os.urandom(5000))
    eng = make_engine(tmp_path)
    store = eng.store_stream
    gate = {"open": False}

    async def slow(*a, **kw):
        while not gate["open"]:
            await asyncio.sleep(0.01)
        return await store(*a, **kw)
    monkeypatch.setattr(eng, "store_stream", slow)
    try:
        d = SyncedMoveDialog(Bridge(eng), QWidget(), "onedrive")
        assert d.parent() is None and d.windowFlags() & Qt.WindowMinimizeButtonHint and not d.isModal()
        told = []
        d.ended.connect(told.append)
        d.folder = base
        d._route()
        d.bring_up()
        spin(lambda: len(d.boxes) == 3)
        d.everything.setChecked(True)
        d.remove.setChecked(False)
        d._start()
        spin(lambda: d.windowTitle().startswith("0%"))
        assert not d.minimize_btn.isHidden() and not d.background_hint.isHidden()
        d.minimize_btn.click()
        assert d.isMinimized() and d.active
        gate["open"] = True
        spin(lambda: told)
        spin(lambda: not d.active and d.windowTitle().startswith("Finished"))
        for _ in range(20):
            app.processEvents()
        assert told == ["Finished: 3 files added to the TDrive folder \"OneDrive\""]
        assert d.minimize_btn.isHidden() and d.background_hint.isHidden()
        d.bring_up()
        assert not d.isMinimized() and d.pages.currentIndex() == 3
        d.cancel_btn.click()
        assert not d.isVisible()
        d.bring_up()
        assert d.move is None and d.pages.currentIndex() == 2
        d.close()
    finally:
        eng.shutdown()