"""Renders the TDrive app icon to packaging/tdrive.ico (16 to 256 px, PNG-compressed entries)."""

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QGuiApplication

from tdrive.ui.icons import app_icon_image

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

app = QGuiApplication(sys.argv)
images = []
for size in SIZES:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    app_icon_image(size).save(buf, "PNG")
    buf.close()
    images.append((size, bytes(data)))

header = struct.pack("<HHH", 0, 1, len(images))
offset = 6 + 16 * len(images)
entries = b""
for size, png in images:
    dim = 0 if size >= 256 else size
    entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset)
    offset += len(png)
out = root / "packaging" / "tdrive.ico"
out.write_bytes(header + entries + b"".join(png for _, png in images))
print(f"Wrote {out} ({len(images)} sizes)")
