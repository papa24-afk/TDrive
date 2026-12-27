from datetime import datetime
from typing import Optional

from PySide6.QtCore import (QAbstractTableModel, QEvent, QMimeData, QModelIndex, QPoint, QRect, QRectF, QSize, Qt,
                            Signal)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QListView, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTreeView)

from ..categories import category_of
from ..db import FileRecord
from . import icons, theme


ITEMS_MIME = "application/x-tdrive-items"


def ids_from_mime(md) -> list[int]:
    if md is None or not md.hasFormat(ITEMS_MIME):
        return []
    raw = bytes(md.data(ITEMS_MIME)).decode()
    return [int(x) for x in raw.split(",") if x]


def human_size(n: Optional[int]) -> str:
    if n is None:
        return ""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


def human_date(ts: Optional[float]) -> str:
    if not ts:
        return ""
    dt = datetime.fromtimestamp(ts)
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("Today, %H:%M")
    if dt.year == now.year:
        return dt.strftime("%b %d, %H:%M")
    return dt.strftime("%b %d, %Y")


class FileModel(QAbstractTableModel):
    RecordRole = Qt.UserRole + 1
    ThumbRole = Qt.UserRole + 2
    COLUMNS = ["Name", "Size", "Date Modified", ""]

    def __init__(self, thumb_loader, parent=None):
        super().__init__(parent)
        self.records: list[FileRecord] = []
        self._thumb_loader = thumb_loader
        self._thumbs: dict[int, Optional[QPixmap]] = {}
        self.show_location = False
        self.location_of = None
        self.drag_enabled = True
        self.drop_row = -1
        self._sort = (0, Qt.AscendingOrder)

    def set_records(self, records: list[FileRecord], keep_order: bool = False) -> None:
        self.beginResetModel()
        self.records = list(records)
        if not keep_order:
            self._apply_sort()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.records)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.COLUMNS[section]
        return None

    def record(self, index: QModelIndex) -> Optional[FileRecord]:
        if not index.isValid() or index.row() >= len(self.records):
            return None
        return self.records[index.row()]

    def thumbnail(self, rec: FileRecord) -> Optional[QPixmap]:
        if rec.is_dir:
            return None
        if rec.id not in self._thumbs:
            data = self._thumb_loader(rec.id)
            pm = None
            if data:
                pm = QPixmap()
                if not pm.loadFromData(data):
                    pm = None
            self._thumbs[rec.id] = pm
        return self._thumbs[rec.id]

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        rec = self.record(index)
        if rec is None:
            return None
        col = index.column()
        if role == self.RecordRole:
            return rec
        if role == Qt.DisplayRole:
            if col == 0:
                return rec.name
            if col == 1:
                if rec.broken:
                    return "Damaged"
                return "—" if rec.is_dir else human_size(rec.size)
            if col == 2:
                return human_date(rec.trashed_at or rec.modified_at)
            return None
        if role == Qt.DecorationRole and col == 0:
            return icons.icon_for(rec.name, rec.is_dir, 24)
        if role == Qt.ForegroundRole and rec.broken and col in (0, 1):
            return QColor(theme.DANGER)
        if role == Qt.ForegroundRole and col in (1, 2):
            return QColor(theme.TEXT_2)
        if role == Qt.ToolTipRole and rec.broken:
            return f"{rec.name}\nDamaged: some of its data was deleted from Telegram and cannot be recovered."
        if role == Qt.ToolTipRole and col == 0:
            if self.show_location and self.location_of:
                return f"{rec.name}\n{self.location_of(rec)}"
            return rec.name
        if role == Qt.SizeHintRole:
            return QSize(0, 42)
        if role == Qt.BackgroundRole and index.row() == self.drop_row:
            return QColor(10, 132, 255, 70)
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self.drag_enabled:
            flags |= Qt.ItemIsDragEnabled
        return flags

    def mimeTypes(self) -> list[str]:
        return [ITEMS_MIME]

    def mimeData(self, indexes) -> QMimeData:
        ids = sorted({self.records[i.row()].id for i in indexes if i.isValid() and i.row() < len(self.records)})
        md = QMimeData()
        md.setData(ITEMS_MIME, ",".join(map(str, ids)).encode())
        return md

    def supportedDragActions(self):
        return Qt.MoveAction

    def thumbnail_ready(self, file_id: int) -> None:
        self._thumbs.pop(file_id, None)
        for row, rec in enumerate(self.records):
            if rec.id == file_id:
                self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.COLUMNS) - 1))

    def set_drop_row(self, row: int) -> None:
        if row == self.drop_row:
            return
        old, self.drop_row = self.drop_row, row
        for r in (old, row):
            if 0 <= r < len(self.records):
                self.dataChanged.emit(self.index(r, 0), self.index(r, len(self.COLUMNS) - 1))

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        self._sort = (column, order)
        self.layoutAboutToBeChanged.emit()
        self._apply_sort()
        self.layoutChanged.emit()

    def _apply_sort(self) -> None:
        column, order = self._sort
        rev = order == Qt.DescendingOrder
        if column == 1:
            key = lambda r: r.size
        elif column == 2:
            key = lambda r: r.trashed_at or r.modified_at
        else:
            key = lambda r: r.name.lower()
        files = sorted([r for r in self.records if not r.is_dir], key=key, reverse=rev)
        dirs = sorted([r for r in self.records if r.is_dir], key=key if column != 1 else (lambda r: r.name.lower()),
                      reverse=rev and column != 1)
        self.records = dirs + files


def _dots_rect(tile: QRect) -> QRectF:
    return QRectF(tile.right() - 44, tile.top() + 14, 28, 28)


class GridDelegate(QStyledItemDelegate):
    menuRequested = Signal(QModelIndex, QPoint)
    TILE = QSize(184, 196)

    def sizeHint(self, option, index) -> QSize:
        return self.TILE

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        rec: FileRecord = index.data(FileModel.RecordRole)
        if rec is None:
            return
        model: FileModel = index.model()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        tile = option.rect.adjusted(6, 6, -6, -6)
        hovered = bool(option.state & QStyle.State_MouseOver)
        selected = bool(option.state & QStyle.State_Selected)
        path = QPainterPath()
        path.addRoundedRect(QRectF(tile), 12, 12)
        if index.row() == model.drop_row:
            painter.fillPath(path, QColor(10, 132, 255, 80))
            painter.setPen(QPen(QColor(theme.ACCENT_HI), 2))
            painter.drawPath(path)
        elif selected:
            painter.fillPath(path, QColor(10, 132, 255, 46))
            painter.setPen(QPen(QColor(theme.ACCENT), 1.5))
            painter.drawPath(path)
        else:
            painter.fillPath(path, QColor(theme.HOVER if hovered else "#232325"))
        preview = QRectF(tile.left() + 8, tile.top() + 8, tile.width() - 16, tile.height() - 64)
        ppath = QPainterPath()
        ppath.addRoundedRect(preview, 8, 8)
        painter.fillPath(ppath, QColor("#1A1A1C"))
        thumb = model.thumbnail(rec)
        if thumb is not None:
            painter.save()
            painter.setClipPath(ppath)
            dpr = painter.device().devicePixelRatioF()
            target = (preview.size() * dpr).toSize()
            scaled = thumb.scaled(target, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            src = QRectF((scaled.width() - target.width()) / 2, (scaled.height() - target.height()) / 2,
                         target.width(), target.height())
            painter.drawPixmap(preview, scaled, src)
            if category_of(rec.name) == "videos":
                c = preview.center()
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 140))
                painter.drawEllipse(c, 20, 20)
                tri = QPainterPath()
                tri.moveTo(c.x() - 6, c.y() - 9)
                tri.lineTo(c.x() + 10, c.y())
                tri.lineTo(c.x() - 6, c.y() + 9)
                tri.closeSubpath()
                painter.fillPath(tri, QColor("#FFFFFF"))
            painter.restore()
        else:
            big = icons.icon_for(rec.name, rec.is_dir, 72)
            painter.drawPixmap(int(preview.center().x() - 36), int(preview.center().y() - 36), big)
        if rec.broken:
            badge = QRectF(preview.left() + 8, preview.top() + 8, 74, 22)
            bpath = QPainterPath()
            bpath.addRoundedRect(badge, 11, 11)
            painter.fillPath(bpath, QColor(theme.DANGER))
            bfont = QFont(option.font)
            bfont.setPixelSize(11)
            bfont.setBold(True)
            painter.setFont(bfont)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(badge, Qt.AlignCenter, "Damaged")
        small = icons.icon_for(rec.name, rec.is_dir, 18)
        text_top = preview.bottom() + 10
        painter.drawPixmap(int(tile.left() + 12), int(text_top + 1), small)
        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(QFont.Medium)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        name_rect = QRectF(tile.left() + 36, text_top, tile.width() - (66 if rec.starred else 46), 20)
        if rec.starred:
            painter.drawPixmap(int(name_rect.right() + 4), int(text_top + 2), icons.glyph_pixmap("star-filled", "#FFD60A", 16))
        painter.drawText(name_rect, Qt.AlignVCenter | Qt.AlignLeft,
                         QFontMetrics(font).elidedText(rec.name, Qt.ElideMiddle, int(name_rect.width())))
        font.setPixelSize(11)
        font.setWeight(QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(theme.DANGER if rec.broken else theme.TEXT_2))
        sub = "Folder" if rec.is_dir else human_size(rec.size)
        if rec.broken:
            sub = "Damaged · data deleted from Telegram"
        elif model.show_location and model.location_of:
            sub = model.location_of(rec)
        elif rec.trashed_at:
            sub = f"{sub}  ·  Deleted {human_date(rec.trashed_at)}"
        painter.drawText(QRectF(tile.left() + 36, text_top + 20, tile.width() - 46, 16), Qt.AlignVCenter | Qt.AlignLeft,
                         QFontMetrics(font).elidedText(sub, Qt.ElideRight, int(tile.width() - 46)))
        if hovered or selected:
            dots = _dots_rect(tile)
            circle = QPainterPath()
            circle.addEllipse(dots)
            painter.fillPath(circle, QColor(0, 0, 0, 150))
            painter.drawPixmap(dots.adjusted(4, 4, -4, -4).toRect(), icons.glyph_pixmap("more", "#FFFFFF", 20))
        painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick):
            tile = option.rect.adjusted(6, 6, -6, -6)
            if _dots_rect(tile).contains(event.position()):
                if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                    self.menuRequested.emit(index, event.globalPosition().toPoint())
                return True
        return False


class MoreDelegate(QStyledItemDelegate):
    menuRequested = Signal(QModelIndex, QPoint)

    def paint(self, painter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.widget.style().drawPrimitive(QStyle.PE_PanelItemViewItem, opt, painter, opt.widget)
        rec = index.data(FileModel.RecordRole)
        if rec is not None and rec.starred and not option.state & (QStyle.State_MouseOver | QStyle.State_Selected):
            r = option.rect
            painter.drawPixmap(r.center().x() - 8, r.center().y() - 8, icons.glyph_pixmap("star-filled", "#FFD60A", 16))
        if option.state & (QStyle.State_MouseOver | QStyle.State_Selected):
            r = option.rect
            size = 28
            target = QRect(r.center().x() - size // 2, r.center().y() - size // 2, size, size)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.drawPixmap(target.adjusted(4, 4, -4, -4), icons.glyph_pixmap("more", theme.TEXT, 20))
            painter.restore()

    def editorEvent(self, event, model, option, index) -> bool:
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            self.menuRequested.emit(index, event.globalPosition().toPoint())
            return True
        return event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick)


class GridView(QListView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(4)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setContentsMargins(16, 8, 16, 16)
        self.setViewportMargins(12, 4, 12, 12)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.MoveAction)


class ListView(QTreeView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRootIsDecorated(False)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setMouseTracking(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setIconSize(QSize(24, 24))
        self.setSortingEnabled(True)
        self.setViewportMargins(12, 0, 12, 0)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setDefaultDropAction(Qt.MoveAction)

    def configure_header(self) -> None:
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(1, 120)
        header.resizeSection(2, 180)
        header.resizeSection(3, 56)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSortIndicator(0, Qt.AscendingOrder)
