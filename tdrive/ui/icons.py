import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from . import theme

KIND_EXT = {
    "image": {"jpg", "jpeg", "png", "gif", "webp", "bmp", "heic", "tif", "tiff", "svg", "raw"},
    "video": {"mp4", "mkv", "mov", "avi", "webm", "m4v", "wmv", "flv", "ts"},
    "audio": {"mp3", "flac", "wav", "aac", "ogg", "m4a", "opus", "wma"},
    "pdf": {"pdf"},
    "archive": {"zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "dmg"},
    "code": {"py", "js", "ts", "go", "rs", "java", "c", "cpp", "h", "cs", "html", "css", "json", "xml", "yml",
             "yaml", "sh", "ps1", "sql", "toml"},
    "doc": {"doc", "docx", "odt", "rtf", "pages"},
    "sheet": {"xls", "xlsx", "ods", "csv", "numbers"},
    "slide": {"ppt", "pptx", "odp", "key"},
    "text": {"txt", "md", "log", "ini", "cfg"},
    "app": {"exe", "msi", "apk", "app", "deb", "rpm"},
}

KIND_COLOR = {
    "image": "#FF9F0A", "video": "#FF375F", "audio": "#BF5AF2", "pdf": "#FF453A", "archive": "#AC8E68",
    "code": "#64D2FF", "doc": "#0A84FF", "sheet": "#30D158", "slide": "#FF9F0A", "text": "#8E8E93",
    "app": "#5E5CE6", "file": "#8E8E93",
}


def file_kind(name: str, is_dir: bool) -> str:
    if is_dir:
        return "folder"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    for kind, exts in KIND_EXT.items():
        if ext in exts:
            return kind
    return "file"


def _ext_label(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].upper() if "." in name else ""
    return ext[:4]


def _painter(pm: QPixmap) -> QPainter:
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    return p


@lru_cache(maxsize=256)
def file_pixmap(kind: str, label: str, size: int, dpr: float = 2.0) -> QPixmap:
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = _painter(pm)
    s = size / 64.0
    p.scale(s, s)
    if kind == "folder":
        back = QPainterPath()
        back.moveTo(6, 16)
        back.quadTo(6, 11, 11, 11)
        back.lineTo(24, 11)
        back.quadTo(27, 11, 29, 14)
        back.lineTo(31, 17)
        back.lineTo(53, 17)
        back.quadTo(58, 17, 58, 22)
        back.lineTo(58, 48)
        back.quadTo(58, 53, 53, 53)
        back.lineTo(11, 53)
        back.quadTo(6, 53, 6, 48)
        back.closeSubpath()
        p.fillPath(back, QColor("#1F6FD1"))
        front = QPainterPath()
        front.addRoundedRect(QRectF(6, 22, 52, 31), 5, 5)
        grad = QLinearGradient(0, 22, 0, 53)
        grad.setColorAt(0, QColor("#5AB0FF"))
        grad.setColorAt(1, QColor("#2F8BF5"))
        p.fillPath(front, QBrush(grad))
        p.end()
        return pm
    color = QColor(KIND_COLOR.get(kind, KIND_COLOR["file"]))
    page = QPainterPath()
    page.moveTo(16, 6)
    page.lineTo(38, 6)
    page.lineTo(52, 20)
    page.lineTo(52, 54)
    page.quadTo(52, 58, 48, 58)
    page.lineTo(16, 58)
    page.quadTo(12, 58, 12, 54)
    page.lineTo(12, 10)
    page.quadTo(12, 6, 16, 6)
    page.closeSubpath()
    grad = QLinearGradient(0, 6, 0, 58)
    grad.setColorAt(0, QColor("#F4F4F6"))
    grad.setColorAt(1, QColor("#DCDCE0"))
    p.fillPath(page, QBrush(grad))
    fold = QPainterPath()
    fold.moveTo(38, 6)
    fold.lineTo(38, 17)
    fold.quadTo(38, 20, 41, 20)
    fold.lineTo(52, 20)
    fold.closeSubpath()
    p.fillPath(fold, QColor("#B9B9BF"))
    badge = QPainterPath()
    badge.addRoundedRect(QRectF(8, 36, 34, 15), 3.5, 3.5)
    p.fillPath(badge, color)
    if label:
        font = QFont()
        font.setFamilies(theme.FONT_FAMILIES)
        font.setBold(True)
        font.setPixelSize(10 if len(label) <= 3 else 8)
        p.setFont(font)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(8, 36, 34, 15), Qt.AlignCenter, label)
    p.end()
    return pm


def icon_for(name: str, is_dir: bool, size: int) -> QPixmap:
    kind = file_kind(name, is_dir)
    return file_pixmap(kind, "" if is_dir else _ext_label(name), size)


def _pen(color: str, width: float = 1.7) -> QPen:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _draw_glyph(p: QPainter, name: str, color: str) -> None:
    p.setPen(_pen(color))
    p.setBrush(Qt.NoBrush)
    c = QColor(color)
    if name == "drive":
        p.drawRoundedRect(QRectF(3, 6, 18, 12), 3, 3)
        p.drawLine(QPointF(3, 13), QPointF(21, 13))
        p.setBrush(c)
        p.drawEllipse(QPointF(17, 15.5), 0.9, 0.9)
    elif name == "clock":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QPointF(12, 12), QPointF(12, 7))
        p.drawLine(QPointF(12, 12), QPointF(15.5, 14))
    elif name == "offline":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QPointF(12, 7.5), QPointF(12, 15.5))
        p.drawPolyline([QPointF(8.5, 12.5), QPointF(12, 16), QPointF(15.5, 12.5)])
    elif name == "trash":
        p.drawLine(QPointF(4.5, 7), QPointF(19.5, 7))
        p.drawPolyline([QPointF(9.5, 7), QPointF(10, 4.5), QPointF(14, 4.5), QPointF(14.5, 7)])
        path = QPainterPath()
        path.moveTo(6.5, 7)
        path.lineTo(7.5, 19)
        path.quadTo(7.7, 20.5, 9.2, 20.5)
        path.lineTo(14.8, 20.5)
        path.quadTo(16.3, 20.5, 16.5, 19)
        path.lineTo(17.5, 7)
        p.drawPath(path)
        p.drawLine(QPointF(10.5, 10.5), QPointF(10.5, 17))
        p.drawLine(QPointF(13.5, 10.5), QPointF(13.5, 17))
    elif name == "search":
        p.drawEllipse(QPointF(10.5, 10.5), 6, 6)
        p.drawLine(QPointF(15, 15), QPointF(20, 20))
    elif name == "grid":
        for x in (4, 13):
            for y in (4, 13):
                p.drawRoundedRect(QRectF(x, y, 7, 7), 1.8, 1.8)
    elif name == "list":
        for y in (6, 12, 18):
            p.drawLine(QPointF(8.5, y), QPointF(20, y))
            p.setBrush(c)
            p.drawEllipse(QPointF(4.8, y), 0.8, 0.8)
            p.setBrush(Qt.NoBrush)
    elif name == "plus":
        p.setPen(_pen(color, 2.2))
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif name in ("star", "star-filled"):
        path = QPainterPath()
        for k in range(10):
            r = 9.0 if k % 2 == 0 else 3.9
            a = -math.pi / 2 + k * math.pi / 5
            pt = QPointF(12 + r * math.cos(a), 12.6 + r * math.sin(a))
            if k == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        if name == "star-filled":
            p.setBrush(c)
        p.drawPath(path)
    elif name == "info":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QPointF(12, 11), QPointF(12, 16.5))
        p.setBrush(c)
        p.drawEllipse(QPointF(12, 7.8), 0.9, 0.9)
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 11, 12.5), 2, 2)
        p.drawPolyline([QPointF(5, 16), QPointF(5, 5.5), QPointF(6.5, 4), QPointF(15, 4)])
    elif name == "move":
        path = QPainterPath()
        path.moveTo(3.5, 7)
        path.quadTo(3.5, 5, 5.5, 5)
        path.lineTo(9.5, 5)
        path.lineTo(11.5, 7.5)
        path.lineTo(18.5, 7.5)
        path.quadTo(20.5, 7.5, 20.5, 9.5)
        path.lineTo(20.5, 17)
        path.quadTo(20.5, 19, 18.5, 19)
        path.lineTo(5.5, 19)
        path.quadTo(3.5, 19, 3.5, 17)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(8.5, 13.2), QPointF(15, 13.2))
        p.drawPolyline([QPointF(12.5, 10.7), QPointF(15, 13.2), QPointF(12.5, 15.7)])
    elif name == "minus":
        p.setPen(_pen(color, 2.2))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif name == "more":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        for x in (6, 12, 18):
            p.drawEllipse(QPointF(x, 12), 1.7, 1.7)
    elif name == "pause":
        p.setPen(_pen(color, 2.4))
        p.drawLine(QPointF(9, 7), QPointF(9, 17))
        p.drawLine(QPointF(15, 7), QPointF(15, 17))
    elif name == "play":
        path = QPainterPath()
        path.moveTo(8, 6)
        path.lineTo(18, 12)
        path.lineTo(8, 18)
        path.closeSubpath()
        p.setBrush(c)
        p.drawPath(path)
    elif name == "close":
        p.drawLine(QPointF(7, 7), QPointF(17, 17))
        p.drawLine(QPointF(17, 7), QPointF(7, 17))
    elif name == "chevron-down":
        p.drawPolyline([QPointF(7, 10), QPointF(12, 15), QPointF(17, 10)])
    elif name == "chevron-up":
        p.drawPolyline([QPointF(7, 14), QPointF(12, 9), QPointF(17, 14)])
    elif name == "photo":
        p.drawRoundedRect(QRectF(3.5, 5, 17, 14), 2.5, 2.5)
        p.drawEllipse(QPointF(9, 10), 1.6, 1.6)
        p.drawPolyline([QPointF(4, 17.5), QPointF(10, 12.5), QPointF(13.5, 15.5), QPointF(16, 13.5),
                        QPointF(20, 17)])
    elif name == "video":
        p.drawRoundedRect(QRectF(3, 6.5, 13, 11), 2.5, 2.5)
        path = QPainterPath()
        path.moveTo(16, 10.5)
        path.lineTo(21, 7.5)
        path.lineTo(21, 16.5)
        path.lineTo(16, 13.5)
        p.drawPath(path)
    elif name == "music":
        p.drawLine(QPointF(9, 17), QPointF(9, 5.5))
        p.drawLine(QPointF(19, 15), QPointF(19, 3.5))
        p.drawLine(QPointF(9, 5.5), QPointF(19, 3.5))
        p.drawEllipse(QPointF(6.5, 17.5), 2.6, 2.1)
        p.drawEllipse(QPointF(16.5, 15.5), 2.6, 2.1)
    elif name == "doc":
        path = QPainterPath()
        path.moveTo(6, 3.5)
        path.lineTo(14, 3.5)
        path.lineTo(19, 8.5)
        path.lineTo(19, 20.5)
        path.lineTo(6, 20.5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline([QPointF(14, 3.5), QPointF(14, 8.5), QPointF(19, 8.5)])
        p.drawLine(QPointF(9, 12.5), QPointF(16, 12.5))
        p.drawLine(QPointF(9, 16), QPointF(16, 16))
    elif name == "archive":
        p.drawRoundedRect(QRectF(4, 4, 16, 5), 1.5, 1.5)
        p.drawRoundedRect(QRectF(5, 9, 14, 11), 1.5, 1.5)
        p.drawLine(QPointF(10, 12.5), QPointF(14, 12.5))
    elif name == "chevron-left":
        p.drawPolyline([QPointF(14, 7), QPointF(9, 12), QPointF(14, 17)])
    elif name == "chevron-right":
        p.drawPolyline([QPointF(10, 7), QPointF(15, 12), QPointF(10, 17)])
    elif name == "settings":
        p.drawEllipse(QPointF(12, 12), 3, 3)
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(12 + 6 * math.cos(a), 12 + 6 * math.sin(a)),
                       QPointF(12 + 8.5 * math.cos(a), 12 + 8.5 * math.sin(a)))
        p.drawEllipse(QPointF(12, 12), 6, 6)
    elif name == "mount":
        p.drawRoundedRect(QRectF(3.5, 13, 17, 7), 2, 2)
        p.drawLine(QPointF(12, 3.5), QPointF(12, 10))
        p.drawPolyline([QPointF(9, 7.5), QPointF(12, 10.5), QPointF(15, 7.5)])
        p.setBrush(c)
        p.drawEllipse(QPointF(16.5, 16.5), 0.8, 0.8)
    elif name == "upload":
        p.drawLine(QPointF(12, 16), QPointF(12, 5))
        p.drawPolyline([QPointF(7.5, 9.5), QPointF(12, 5), QPointF(16.5, 9.5)])
        p.drawPolyline([QPointF(5, 15), QPointF(5, 19.5), QPointF(19, 19.5), QPointF(19, 15)])
    elif name == "download":
        p.drawLine(QPointF(12, 4.5), QPointF(12, 15))
        p.drawPolyline([QPointF(7.5, 10.5), QPointF(12, 15), QPointF(16.5, 10.5)])
        p.drawPolyline([QPointF(5, 15), QPointF(5, 19.5), QPointF(19, 19.5), QPointF(19, 15)])
    elif name == "folder-plus":
        path = QPainterPath()
        path.moveTo(3.5, 7)
        path.quadTo(3.5, 5, 5.5, 5)
        path.lineTo(9.5, 5)
        path.lineTo(11.5, 7.5)
        path.lineTo(18.5, 7.5)
        path.quadTo(20.5, 7.5, 20.5, 9.5)
        path.lineTo(20.5, 17)
        path.quadTo(20.5, 19, 18.5, 19)
        path.lineTo(5.5, 19)
        path.quadTo(3.5, 19, 3.5, 17)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12, 10.5), QPointF(12, 16))
        p.drawLine(QPointF(9.2, 13.2), QPointF(14.8, 13.2))
    elif name == "folder-upload":
        path = QPainterPath()
        path.moveTo(3.5, 7)
        path.quadTo(3.5, 5, 5.5, 5)
        path.lineTo(9.5, 5)
        path.lineTo(11.5, 7.5)
        path.lineTo(18.5, 7.5)
        path.quadTo(20.5, 7.5, 20.5, 9.5)
        path.lineTo(20.5, 17)
        path.quadTo(20.5, 19, 18.5, 19)
        path.lineTo(5.5, 19)
        path.quadTo(3.5, 19, 3.5, 17)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12, 16), QPointF(12, 10.5))
        p.drawPolyline([QPointF(9.5, 13), QPointF(12, 10.5), QPointF(14.5, 13)])
    elif name == "edit":
        path = QPainterPath()
        path.moveTo(5, 19)
        path.lineTo(5.8, 15.2)
        path.lineTo(15.5, 5.5)
        path.lineTo(18.5, 8.5)
        path.lineTo(8.8, 18.2)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "link":
        p.drawRoundedRect(QRectF(3, 9, 10, 6), 3, 3)
        p.drawRoundedRect(QRectF(11, 9, 10, 6), 3, 3)
    elif name == "restore":
        p.drawArc(QRectF(4.5, 4.5, 15, 15), 100 * 16, 290 * 16)
        p.drawPolyline([QPointF(4, 5), QPointF(5, 9.5), QPointF(9.5, 8.5)])
    elif name == "open":
        p.drawPolyline([QPointF(17.5, 13), QPointF(17.5, 19), QPointF(5, 19), QPointF(5, 6.5), QPointF(11, 6.5)])
        p.drawLine(QPointF(11, 13), QPointF(19, 5))
        p.drawPolyline([QPointF(14, 5), QPointF(19, 5), QPointF(19, 10)])
    elif name == "pin":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawPolyline([QPointF(8, 12.5), QPointF(11, 15.5), QPointF(16.5, 9)])
    elif name == "refresh":
        p.drawArc(QRectF(5, 5, 14, 14), 30 * 16, 300 * 16)
        p.drawPolyline([QPointF(19.5, 4.5), QPointF(19, 9), QPointF(14.5, 8.5)])
    elif name == "lock":
        p.drawRoundedRect(QRectF(5, 11, 14, 9.5), 2.5, 2.5)
        p.drawArc(QRectF(8, 4, 8, 12), 0, 180 * 16)
        p.drawLine(QPointF(8, 10), QPointF(8, 11))
        p.drawLine(QPointF(16, 10), QPointF(16, 11))


@lru_cache(maxsize=256)
def glyph_pixmap(name: str, color: str, size: int = 20, dpr: float = 2.0) -> QPixmap:
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = _painter(pm)
    p.scale(size / 24.0, size / 24.0)
    _draw_glyph(p, name, color)
    p.end()
    return pm


def glyph(name: str, color: str = theme.TEXT, size: int = 20, active: str | None = None) -> QIcon:
    icon = QIcon()
    icon.addPixmap(glyph_pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    if active:
        icon.addPixmap(glyph_pixmap(name, active, size), QIcon.Normal, QIcon.On)
        icon.addPixmap(glyph_pixmap(name, active, size), QIcon.Active, QIcon.On)
    return icon


_AVATAR_COLORS = [("#FF885E", "#FF516A"), ("#FFCD6A", "#FFA85C"), ("#82B1FF", "#665FFF"), ("#A0DE7E", "#54CB68"),
                  ("#53EDD6", "#28C9B7"), ("#72D5FD", "#2A9EF1"), ("#E0A2F3", "#D669ED")]


def avatar_pixmap(name: str, photo: bytes | None, size: int, dpr: float = 2.0, ring: bool = False) -> QPixmap:
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = _painter(pm)
    inset = 2.0 if ring else 0.0
    circle = QPainterPath()
    circle.addEllipse(QRectF(inset, inset, size - 2 * inset, size - 2 * inset))
    source = QPixmap()
    if photo and source.loadFromData(photo):
        p.setClipPath(circle)
        side = min(source.width(), source.height())
        crop = source.copy((source.width() - side) // 2, (source.height() - side) // 2, side, side)
        p.drawPixmap(QRectF(inset, inset, size - 2 * inset, size - 2 * inset), crop, QRectF(crop.rect()))
        p.setClipping(False)
    else:
        a, b = _AVATAR_COLORS[sum(map(ord, name or "?")) % len(_AVATAR_COLORS)]
        grad = QLinearGradient(0, 0, 0, size)
        grad.setColorAt(0, QColor(a))
        grad.setColorAt(1, QColor(b))
        p.fillPath(circle, QBrush(grad))
        initials = "".join(w[0] for w in (name or "?").split()[:2]).upper() or "?"
        font = QFont()
        font.setFamilies(theme.FONT_FAMILIES)
        font.setBold(True)
        font.setPixelSize(int(size * 0.38))
        p.setFont(font)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, initials)
    if ring:
        p.setPen(QPen(QColor(theme.ACCENT), 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(0.8, 0.8, size - 1.6, size - 1.6))
    p.end()
    return pm


def paint_app_icon(p: QPainter, size: float) -> None:
    """Original TDrive mark: a white cloud carrying a padlock on a blue-violet tile, drawn on a 64-unit grid."""
    p.save()
    p.scale(size / 64.0, size / 64.0)
    tile = QPainterPath()
    tile.addRoundedRect(QRectF(2, 2, 60, 60), 15, 15)
    bg = QLinearGradient(6, 2, 58, 62)
    bg.setColorAt(0, QColor("#2D8CFF"))
    bg.setColorAt(0.55, QColor("#3F6BFF"))
    bg.setColorAt(1, QColor("#7A4DFF"))
    p.fillPath(tile, QBrush(bg))
    shine = QLinearGradient(0, 2, 0, 34)
    shine.setColorAt(0, QColor(255, 255, 255, 60))
    shine.setColorAt(1, QColor(255, 255, 255, 0))
    top = QPainterPath()
    top.addRoundedRect(QRectF(2, 2, 60, 32), 15, 15)
    p.fillPath(top.intersected(tile), QBrush(shine))
    cloud = QPainterPath()
    cloud.setFillRule(Qt.WindingFill)
    cloud.addEllipse(QPointF(22.5, 36.5), 9.5, 9.5)
    cloud.addEllipse(QPointF(33.5, 28.5), 13, 13)
    cloud.addEllipse(QPointF(44.5, 36.5), 8.5, 8.5)
    cloud.addRoundedRect(QRectF(13, 34, 40, 12), 6, 6)
    cloud = cloud.simplified()
    p.fillPath(cloud.translated(0, 1.6), QColor(20, 20, 60, 55))
    p.fillPath(cloud, QColor("#FFFFFF"))
    if size > 24:
        lock = QColor("#4558FF")
        p.setPen(_pen(lock.name(), 2.3))
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(29.6, 28.4, 7.8, 9.4), 0, 180 * 16)
        p.drawLine(QPointF(29.6, 33.1), QPointF(29.6, 35.4))
        p.drawLine(QPointF(37.4, 33.1), QPointF(37.4, 35.4))
        body = QPainterPath()
        body.addRoundedRect(QRectF(27.4, 34.6, 12.2, 9.2), 2.2, 2.2)
        p.fillPath(body, lock)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(33.5, 38.4), 1.35, 1.35)
        p.drawRect(QRectF(32.9, 38.7, 1.2, 2.7))
    p.restore()


def app_icon_image(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    paint_app_icon(p, size)
    p.end()
    return img


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(app_icon_image(size)))
    return icon
