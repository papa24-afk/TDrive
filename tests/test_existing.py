import json
import os
import time

import pytest

from tdrive.gdrive import GoogleItem, GoogleMove
from test_gdrive import make_engine, read_all


class Source:
    """A link whose files are given by id, name and content."""
    dest = "iCloud"

    def __init__(self, files):
        self.files = files
        self.broken = set()

    async def download(self, fid, piece=0):
        if fid in self.broken:
            raise ConnectionError("lost the connection")
        yield self.files[fid][1]

    def items(self):
        return [GoogleItem(fid, name, "application/pdf", len(data), "", False, "Trip")
                for fid, (name, data) in self.files.items()]


def run(eng, source, choice=None, stop=False):
    asked = []

    def progress(p):
        if p["phase"] == "asking" and not asked:
            asked.append((p["existing"], p["existing_names"]))
            move.cancel() if stop else move.answer(choice)
    move = GoogleMove(eng, source, [], False, progress, files=source.items(), ask=True)
    result = eng.run_sync(move.run(), timeout=60)
    return result, asked


def names(eng):
    return sorted(c.name for c in eng.db.children(eng.db.resolve_path("/iCloud/Trip").id))


@pytest.fixture
def eng(tmp_path):
    e = make_engine(tmp_path)
    yield e
    e.shutdown()


def first_import(eng):
    result, asked = run(eng, Source({"a": ("a.pdf", b"old a"), "b": ("b.pdf", b"old b")}))
    assert result["files_done"] == 2 and not asked
    return eng.db.resolve_path("/iCloud/Trip/a.pdf").id


def content(eng, name):
    return read_all(eng, eng.db.resolve_path(f"/iCloud/Trip/{name}"))


def test_replace_keeps_the_old_version_in_the_trash(eng):
    old = first_import(eng)
    result, asked = run(eng, Source({"a": ("a.pdf", b"new a!"), "z": ("b.pdf", b"other b"), "c": ("c.pdf", b"c")}), "replace")
    assert asked == [(2, ["Trip/a.pdf", "Trip/b.pdf"])] and result["files_done"] == 3 and not result["failed"]
    assert names(eng) == ["a.pdf", "b.pdf", "c.pdf"]
    assert content(eng, "a.pdf") == b"new a!" and content(eng, "b.pdf") == b"other b"
    assert eng.db.get(old).trashed_at is not None and read_all(eng, eng.db.get(old)) == b"old a"


def test_keep_both_and_skip(eng):
    first_import(eng)
    result, _ = run(eng, Source({"a": ("a.pdf", b"new a!")}), "keep")
    assert result["files_done"] == 1 and names(eng) == ["a (1).pdf", "a.pdf", "b.pdf"]
    assert content(eng, "a.pdf") == b"old a" and content(eng, "a (1).pdf") == b"new a!"
    result, asked = run(eng, Source({"b": ("b.pdf", b"new b"), "c": ("c.pdf", b"c")}), "skip")
    assert asked[0][0] == 1 and result["skipped_existing"] == 1 and result["files_done"] == 1
    assert content(eng, "b.pdf") == b"old b" and content(eng, "c.pdf") == b"c"


def test_two_new_files_with_one_name_never_replace_each_other(eng):
    first_import(eng)
    run(eng, Source({"x": ("a.pdf", b"first"), "y": ("a.pdf", b"second")}), "replace")
    assert names(eng) == ["a (1).pdf", "a.pdf", "b.pdf"]
    assert {content(eng, "a.pdf"), content(eng, "a (1).pdf")} == {b"first", b"second"}


def test_stopping_or_failing_leaves_the_old_file(eng):
    old = first_import(eng)
    source = Source({"a": ("a.pdf", b"new a!")})
    assert run(eng, source, stop=True)[0]["phase"] == "cancelled"
    source.broken.add("a")
    result, _ = run(eng, source, "replace")
    assert len(result["failed"]) == 1
    assert eng.db.get(old).trashed_at is None and content(eng, "a.pdf") == b"old a" and names(eng) == ["a.pdf", "b.pdf"]


def test_replace_follows_a_file_you_moved(eng):
    old = first_import(eng)
    docs = eng.db.mkdirs("/Docs")
    eng.db.move(old, docs, "my a.pdf")
    run(eng, Source({"a": ("a.pdf", b"new a!")}), "replace")
    assert read_all(eng, eng.db.resolve_path("/Docs/my a.pdf")) == b"new a!" and names(eng) == ["b.pdf"]


def test_phone_is_asked_and_tells_the_pc_about_the_new_version(tmp_path):
    from test_mobile_bridge import tdrive_mobile

    tdrive_mobile._state.update({"engine": None, "server": None, "port": 0, "jobs": {}, "gmove": None,
                                 "gdrive": Source({"a": ("a.pdf", b"old a")}), "link_service": "google"})
    tdrive_mobile.init(str(tmp_path / "phone"), "", True)
    e = tdrive_mobile._engine()
    try:
        e.run_sync(e.create_vault("phone-ask-pw"))
        e.run_sync(e.open_storage())
        e.transport.latency = 0
        sent = []
        real = e.send_journal

        async def send(ids):
            sent.append(ids)
            return await real(ids)
        e.send_journal = send
        tree = json.dumps([{"meta": {"id": "a", "name": "a.pdf", "mimeType": "application/pdf", "size": -1}, "state": "all"}])

        def until(*phases):
            end = time.time() + 20
            while time.time() < end:
                st = json.loads(tdrive_mobile.gdrive_status())
                if st["phase"] in phases:
                    return st
                time.sleep(0.02)
            raise AssertionError(st)
        tdrive_mobile.gdrive_import(tree)
        until("done")
        tdrive_mobile._state["gdrive"].files["a"] = ("a.pdf", b"new a from the phone")
        tdrive_mobile.gdrive_import(tree)
        assert until("asking")["existing_names"] == ["a.pdf"]
        with pytest.raises(RuntimeError):
            tdrive_mobile.gdrive_import(tree)
        tdrive_mobile.gdrive_answer("replace")
        until("done")
        rec = e.db.resolve_path("/iCloud/a.pdf")
        assert read_all(e, rec) == b"new a from the phone"
        end = time.time() + 5
        while len(sent) < 2 and time.time() < end:
            time.sleep(0.02)
        assert sent[-1] == [rec.id]
    finally:
        e.shutdown()
        for key in ("gdrive", "gmove"):
            tdrive_mobile._state[key] = None
        tdrive_mobile._state.pop("link_service", None)