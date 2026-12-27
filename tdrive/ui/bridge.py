from typing import Callable, Coroutine, Optional

from PySide6.QtCore import QObject, Signal, Slot

from ..engine import Engine


class Bridge(QObject):
    """Marshals engine callbacks and coroutine results onto the Qt main thread."""

    job_updated = Signal(dict)
    tree_changed = Signal()
    notice = Signal(str)
    _done = Signal(object, object, object)

    def __init__(self, engine: Engine):
        super().__init__()
        self.engine = engine
        engine.on_job = self.job_updated.emit
        engine.on_notice = self.notice.emit
        self._done.connect(self._dispatch)

    def attach_db(self) -> None:
        self.engine.db.add_listener(self.tree_changed.emit)

    def run(self, coro: Coroutine, on_ok: Optional[Callable] = None, on_err: Optional[Callable] = None) -> None:
        fut = self.engine.submit(coro)

        def done(f):
            try:
                result, error = f.result(), None
            except BaseException as e:
                result, error = None, e
            self._done.emit((on_ok, on_err), result, error)
        fut.add_done_callback(done)

    def call_main(self, fn: Callable, *args) -> None:
        self._done.emit((lambda _r: fn(*args), None), None, None)

    @Slot(object, object, object)
    def _dispatch(self, callbacks, result, error) -> None:
        on_ok, on_err = callbacks
        if error is not None:
            if on_err:
                on_err(error)
            else:
                self.notice.emit(str(error) or error.__class__.__name__)
        elif on_ok:
            on_ok(result)
