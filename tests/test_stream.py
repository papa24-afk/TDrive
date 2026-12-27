import os
import random

from tdrive.config import Settings
from tdrive.crypto import ChunkCipher, chunk_aad
from tdrive.db import ROOT_ID
from tdrive.engine import Engine

CHUNK = 256 * 1024


def test_decrypt_slice_matches_full_decrypt():
    cipher = ChunkCipher(os.urandom(32))
    data = os.urandom(100_003)
    nonce, ct = cipher.encrypt(data, chunk_aad(3))
    for offset, length in ((0, 10), (15, 33), (16, 4096), (99_990, 13), (12_345, 50_000)):
        assert cipher.decrypt_slice(nonce, ct[offset:offset + length], offset) == data[offset:offset + length]


def test_stream_range_returns_exact_bytes(tmp_path):
    eng = Engine(tmp_path, Settings(), demo=True, chunk_size=CHUNK)
    eng.start()
    try:
        eng.run_sync(eng.create_vault("stream-pw"))
        eng.run_sync(eng.open_storage())
        eng.transport.latency = 0
        payload = os.urandom(CHUNK * 3 + 777)
        src = tmp_path / "movie.mp4"
        src.write_bytes(payload)
        job = eng.enqueue_upload(str(src), ROOT_ID)
        import time
        deadline = time.time() + 30
        while not job.finished and time.time() < deadline:
            time.sleep(0.02)
        assert job.state == "done", job.error
        rec = eng.db.resolve_path("/movie.mp4")
        eng._cache.clear()

        def read(start, end, window):
            async def go():
                out = bytearray()
                async for piece in eng.stream_range(rec, start, end, window=window):
                    out += piece
                return bytes(out)
            return eng.run_sync(go())

        rnd = random.Random(7)
        cases = [(0, len(payload) - 1), (len(payload) - 65536, len(payload) - 1), (CHUNK - 5, CHUNK + 5),
                 (CHUNK * 2, CHUNK * 2), (1, 1)]
        cases += [tuple(sorted(rnd.sample(range(len(payload)), 2))) for _ in range(20)]
        for start, end in cases:
            assert read(start, end, 64 * 1024) == payload[start:end + 1], (start, end)
        eng.run_sync(eng.get_chunk(eng.db.chunks(rec.id)[1]))
        assert read(CHUNK - 10, CHUNK * 2 + 10, 64 * 1024) == payload[CHUNK - 10:CHUNK * 2 + 11]
    finally:
        eng.shutdown()
