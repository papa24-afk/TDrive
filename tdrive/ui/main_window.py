import os
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from PySide6.QtCore import QEvent, QItemSelectionModel, QModelIndex, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QMessageBox, QHBoxLayout, QMainWindow, QMenu, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from ..db import ROOT_ID, FileRecord, NameConflict, split_name
from ..engine import Engine
from . import icons, theme
from .bridge import Bridge
from ..relay import NEED_RELAY
from .dialogs import ActiveLinksDialog, DetailsDialog, MountDialog, MoveDialog, SettingsDialog, ShareDialog, TextPrompt, confirm
from .preview import PreviewDialog
from .videothumbs import VideoThumbnailer
from .views import human_size
from ..categories import CATEGORIES, LABELS as CATEGORY_LABELS
from .uploads import UploadManager
from .views import FileModel, GridDelegate, GridView, ListView, MoreDelegate, ids_from_mime
from .widgets import Breadcrumbs, EmptyState, Sidebar, Toast, TopBar

TITLES = {"recent": "Recent", "starred": "Starred", "offline": "Offline", "trash": "Trash"}


class MainWindow(QMainWindow):
    def __init__(self, bridge: Bridge, webdav, drive, save_settings, share=None):
        super().__init__()
        self.bridge = bridge
        self.engine: Engine = bridge.engine
        self.db = self.engine.db
        self.webdav = webdav
        self.drive = drive
        self.share = share
        self.save_settings = save_settings
        self.section = "drive"
        self.folder_id = ROOT_ID
        self.query = ""
        self.setWindowTitle("TDrive")
        self.setWindowIcon(icons.app_icon())
        self.setMinimumSize(900, 560)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            width = min(1320, int(avail.width() * 0.92))
            height = min(860, int(avail.height() * 0.9))
            self.resize(width, height)
            self.move(avail.x() + (avail.width() - width) // 2, avail.y() + (avail.height() - height) // 2)
        else:
            self.resize(1320, 840)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = Sidebar(self.engine.settings.quota_gb)
        root.addWidget(self.sidebar)
        self.content = QWidget()
        self.content.setObjectName("Content")
        cl = QVBoxLayout(self.content)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.topbar = TopBar()
        self.crumbs = Breadcrumbs()
        cl.addWidget(self.topbar)
        cl.addWidget(self.crumbs)
        self.model = FileModel(self.db.thumbnail, self)
        self.model.location_of = self._location
        self.video_thumbs = VideoThumbnailer(self.db, lambda: self.webdav.url if self.webdav.running else None, self)
        self.video_thumbs.ready.connect(self.model.thumbnail_ready)
        self.grid = GridView()
        self.grid.setModel(self.model)
        self.grid_delegate = GridDelegate(self.grid)
        self.grid.setItemDelegate(self.grid_delegate)
        self.list = ListView()
        self.list.setModel(self.model)
        self.list.configure_header()
        self.more_delegate = MoreDelegate(self.list)
        self.list.setItemDelegateForColumn(3, self.more_delegate)
        self.empty = EmptyState()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.list)
        self.stack.addWidget(self.empty)
        cl.addWidget(self.stack, 1)
        root.addWidget(self.content, 1)
        self.setCentralWidget(central)

        self.uploader = UploadManager(self.content)
        self.toast = Toast(self.content)
        self.content.installEventFilter(self)

        self.sidebar.sectionChanged.connect(self.set_section)
        self.topbar.viewChanged.connect(self.set_view)
        self.topbar.searchChanged.connect(self.set_search)
        self.topbar.uploadFiles.connect(self.upload_files)
        self.topbar.uploadFolder.connect(self.upload_folder)
        self.topbar.newFolder.connect(self.new_folder)
        self.topbar.openSettings.connect(self.open_settings)
        self.topbar.openMount.connect(self.open_mount)
        self.topbar.signOut.connect(self.sign_out)
        self.topbar.checkFiles.connect(self.check_files)
        self.topbar.refreshRequested.connect(self.sync_now)
        self.topbar.moveFromGoogle.connect(self.move_from_google)
        self.sidebar.moveFromGoogle.connect(self.move_from_google)
        self.sidebar.importDriveLink.connect(self.import_drive_link)
        self.topbar.importDriveLink.connect(self.import_drive_link)
        self.topbar.moveFromSynced.connect(self.move_from_synced)
        self.sidebar.moveFromSynced.connect(self.move_from_synced)
        self._google_dialog = None
        self._synced_dialogs = {}
        self._link_dialog = None
        self.topbar.openLinks.connect(self.manage_links)
        self._links_timer = QTimer(self)
        self._links_timer.setInterval(5000)
        self._links_timer.timeout.connect(self._update_links_badge)
        self._links_timer.start()
        self.bridge.run(self.engine.account_profile(), self.topbar.set_profile, lambda e: None)
        self.crumbs.navigate.connect(self.open_folder)
        self.crumbs.itemsDropped.connect(self.move_items)
        self.sidebar.itemsDropped.connect(self._sidebar_drop)
        for view in (self.grid, self.list):
            view.doubleClicked.connect(self.activate)
            view.customContextMenuRequested.connect(lambda pos, v=view: self.context_menu(v, pos))
            view.viewport().setAcceptDrops(True)
            view.viewport().installEventFilter(self)
        self.empty.setAcceptDrops(True)
        self.empty.installEventFilter(self)
        self.grid_delegate.menuRequested.connect(self.item_menu)
        self.more_delegate.menuRequested.connect(self.item_menu)
        self.uploader.pauseToggled.connect(self.engine.pause_job)
        self.uploader.cancelled.connect(self.engine.cancel_job)
        self.uploader.retried.connect(self._retry)
        self.uploader.clearFinished.connect(lambda: self.uploader.remove(self.engine.clear_finished()))
        self.uploader.opened.connect(self.reveal)
        self.uploader.located.connect(self.locate_file)
        self.bridge.job_updated.connect(self.uploader.update_job)
        self.bridge.notice.connect(self.toast.show_message)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(150)
        self._refresh_timer.timeout.connect(self.refresh)
        self.bridge.tree_changed.connect(self._refresh_timer.start)
        self._shortcuts()
        self._setup_tray()
        self.set_view(self.engine.settings.view_mode)
        self.refresh()
        if self.db.usage()[1] == 0 and not self.engine.demo:
            self.bridge.run(self.engine.find_backup(), self._offer_restore, lambda e: None)

    def _offer_restore(self, has_backup) -> None:
        if not has_backup or self.db.usage()[1]:
            return
        pw = TextPrompt.ask(self, "Load your files", "Encryption password", secret=True,
                            text="This drive is empty, but your Telegram has TDrive files from another computer or "
                                 "your phone. Enter the encryption password you use there to load them.")
        if not pw:
            return

        def done(active) -> None:
            if active:
                self.refresh()
                return
            QMessageBox.information(self, "Files found",
                                    "Your files are ready. Quit TDrive from the tray icon and open it again to "
                                    "see them, then sign in with that same password.")

        def failed(e) -> None:
            QMessageBox.warning(self, "Could not load your files", str(e) or e.__class__.__name__)
            self._offer_restore(True)

        self.bridge.run(self.engine.restore_index(pw), done, failed)

    def _shortcuts(self) -> None:
        for seq, fn in ((QKeySequence.Delete, self.trash_selected), (QKeySequence("F2"), self.rename_selected),
                        (QKeySequence("Backspace"), self.go_up), (QKeySequence.Find, self.topbar.search.setFocus),
                        (QKeySequence("Ctrl+Shift+N"), self.new_folder), (QKeySequence("Ctrl+U"), self.upload_files),
                        (QKeySequence("F5"), self.sync_now), (QKeySequence("Return"), self.open_selected)):
            QShortcut(seq, self, activated=fn)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.content and event.type() == QEvent.Resize:
            self.uploader.top_offset = self.topbar.geometry().bottom()
            self.uploader.relayout()
            return False
        if obj in (self.grid.viewport(), self.list.viewport(), self.empty):
            kind = event.type()
            if kind == QEvent.DragLeave:
                self.model.set_drop_row(-1)
                return False
            if kind in (QEvent.DragEnter, QEvent.DragMove, QEvent.Drop):
                return self._handle_drag(obj, event)
        return super().eventFilter(obj, event)

    def _folder_at(self, obj, event) -> tuple[int, Optional[FileRecord]]:
        if obj is self.empty:
            return -1, None
        view = self.grid if obj is self.grid.viewport() else self.list
        index = view.indexAt(event.position().toPoint())
        rec = self.model.record(index)
        if rec is not None and rec.is_dir:
            return index.row(), rec
        return -1, None

    def _handle_drag(self, obj, event) -> bool:
        md = event.mimeData()
        in_drive = self.section == "drive" and not self.query
        ids = ids_from_mime(md)
        row, folder = self._folder_at(obj, event)
        if ids:
            if not in_drive:
                event.ignore()
                return True
            valid = folder is not None and folder.id not in ids and not any(
                self.db.is_descendant(folder.id, i) for i in ids)
            if event.type() == QEvent.DragEnter:
                event.setDropAction(Qt.MoveAction)
                event.accept()
            elif valid:
                event.setDropAction(Qt.MoveAction)
                event.accept()
            else:
                event.ignore()
            self.model.set_drop_row(row if valid else -1)
            if event.type() == QEvent.Drop:
                self.model.set_drop_row(-1)
                if valid:
                    self.move_items(ids, folder.id)
            return True
        if md.hasUrls() and in_drive:
            event.acceptProposedAction()
            self.model.set_drop_row(row)
            if event.type() == QEvent.Drop:
                self.model.set_drop_row(-1)
                paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
                self._upload_paths(paths, folder.id if folder else None)
            return True
        event.ignore()
        return True

    def move_items(self, ids: list[int], dest_id: int) -> None:
        dest = self.db.get(dest_id)
        moved = 0
        for fid in ids:
            rec = self.db.get(fid)
            if rec is None or rec.parent_id == dest_id or fid == dest_id or self.db.is_descendant(dest_id, fid):
                continue
            try:
                self.db.move(fid, dest_id)
                moved += 1
            except NameConflict:
                self.toast.show_message(f'"{rec.name}" already exists in {dest.name or "My Drive"}')
                return
            except ValueError as e:
                self.toast.show_message(str(e))
                return
        if moved:
            label = "1 item" if moved == 1 else f"{moved} items"
            self.toast.show_message(f"Moved {label} to {dest.name or 'My Drive'}")

    def _sidebar_drop(self, section: str, ids: list[int]) -> None:
        if section == "drive":
            self.move_items(ids, ROOT_ID)
        elif section == "trash":
            self.trash_ids(ids)

    def trash_ids(self, ids: list[int]) -> None:
        recs = [r for r in (self.db.get(i) for i in ids) if r is not None]
        if recs:
            self.trash(recs)

    def current_view(self):
        return self.grid if self.view_mode() == "grid" else self.list

    def selected(self) -> list[FileRecord]:
        view = self.current_view()
        rows = sorted({i.row() for i in view.selectionModel().selectedIndexes()})
        return [self.model.records[r] for r in rows if r < len(self.model.records)]

    def set_view(self, mode: str) -> None:
        if self.section == "cat:photos" and not self.query:
            self._photos_mode = mode
            self._show_stack()
            return
        self.engine.settings.view_mode = mode
        self.save_settings()
        self.topbar.set_view(mode)
        self._show_stack()

    def _location(self, rec: FileRecord) -> str:
        folder = self.db.path_of(rec.parent_id) if rec.parent_id else "/"
        return "My Drive" if folder == "/" else "My Drive" + folder.replace("/", " / ")

    def view_mode(self) -> str:
        if self.section == "cat:photos" and not self.query:
            return getattr(self, "_photos_mode", "grid")
        return self.engine.settings.view_mode

    def _show_stack(self) -> None:
        self.topbar.set_view(self.view_mode())
        if not self.model.records:
            self.stack.setCurrentWidget(self.empty)
        else:
            self.stack.setCurrentWidget(self.grid if self.view_mode() == "grid" else self.list)

    def set_section(self, section: str) -> None:
        self.section = section
        self.sidebar.select(section)
        self.query = ""
        self.topbar.search.blockSignals(True)
        self.topbar.search.clear()
        self.topbar.search.blockSignals(False)
        if section == "drive":
            self.folder_id = ROOT_ID
        self.refresh()

    def set_search(self, text: str) -> None:
        self.query = text
        if text:
            self.sidebar.select("")
        else:
            self.sidebar.select(self.section)
        self.refresh()

    def open_folder(self, folder_id: int) -> None:
        self.section = "drive"
        self.query = ""
        self.topbar.search.blockSignals(True)
        self.topbar.search.clear()
        self.topbar.search.blockSignals(False)
        self.sidebar.select("drive")
        self.folder_id = folder_id
        self.refresh()

    def go_up(self) -> None:
        if self.section == "drive" and not self.query and self.folder_id != ROOT_ID:
            rec = self.db.get(self.folder_id)
            self.open_folder(rec.parent_id or ROOT_ID)

    def sync_now(self) -> None:
        """Fetches files added from the phone right away and redraws the current view."""
        btn = self.topbar.refresh_btn
        if not btn.isEnabled():
            return
        btn.setEnabled(False)

        def ok(added):
            btn.setEnabled(True)
            self.refresh()
            text = (f"Added {added} item{'s' if added != 1 else ''} from your other devices" if added
                    else "Up to date")
            skipped = getattr(self.engine, "journal_skipped", 0)
            if skipped:
                text += (f". {skipped} update{'s' if skipped != 1 else ''} from another device couldn't be read: "
                         "that device may use a different TDrive password")
            self.toast.show_message(text)

        def err(e):
            btn.setEnabled(True)
            self.refresh()
            self.toast.show_message(f"Could not refresh: {e}")

        self.bridge.run(self.engine.import_journal(), ok, err)

    def refresh(self) -> None:
        self.model.show_location = bool(self.query) or self.section in ("recent", "offline", "starred") or self.section.startswith("cat:")
        if self.query:
            records = self.db.search(self.query)
            self.crumbs.set_title(f'Results for "{self.query}"')
            empty = ("search", "No matches", "Try a different name.")
        elif self.section == "drive":
            folder = self.db.get(self.folder_id)
            if folder is None or folder.trashed_at is not None:
                self.folder_id = ROOT_ID
            records = self.db.children(self.folder_id)
            chain = [(a.id, a.name or "My Drive") for a in self.db.ancestors(self.folder_id)]
            self.crumbs.set_path(chain)
            empty = ("upload", "Drop files here", "Or use the New button to upload files and create folders.")
        elif self.section.startswith("cat:"):
            key = self.section[4:]
            records = self.db.list_category(key)
            label = CATEGORY_LABELS.get(key, key.title())
            total = sum(r.size for r in records)
            count = len(records)
            self.crumbs.set_title(label, f"{count:,} file{'s' if count != 1 else ''} · {human_size(total)}" if count else "")
            glyph = next(g for k, _, g, _ in CATEGORIES if k == key)
            empty = (glyph, f"No {label.lower()} yet", "Files of this type from every folder show up here.")
        elif self.section == "recent":
            records = self.db.list_recent()
            self.crumbs.set_title(TITLES["recent"])
            empty = ("clock", "No recent files", "Files you upload or open appear here.")
        elif self.section == "starred":
            records = self.db.list_starred()
            self.crumbs.set_title(TITLES["starred"])
            empty = ("star", "Nothing starred yet", "Right-click a file or folder and choose Add to starred to find it here fast.")
        elif self.section == "offline":
            records = self.db.list_offline()
            self.crumbs.set_title(TITLES["offline"])
            empty = ("offline", "Nothing available offline",
                     "Right-click a file and choose Make available offline to keep a local copy.")
        else:
            records = self.db.list_trash()
            self.crumbs.set_title(TITLES["trash"])
            empty = ("trash", "Trash is empty",
                     f"Items in trash are deleted forever after {self.engine.settings.trash_retention_days} days.")
        self.model.drag_enabled = self.section == "drive" and not self.query
        keep = (self.section in ("recent", "trash") or self.section.startswith("cat:")) and not self.query
        self.model.set_records(records, keep_order=keep)
        if self.section != "trash":
            self.video_thumbs.add(records)
        self.empty.show_state(*empty)
        self._show_stack()
        used, count = self.db.usage()
        self.sidebar.set_usage(used, count)
        self.sidebar.set_category_usage(self.db.category_usage())

    def activate(self, index: QModelIndex) -> None:
        rec = self.model.record(index)
        if rec is None:
            return
        if self.section == "trash" and not self.query:
            self.toast.show_message("Restore this item to open it")
            return
        if rec.is_dir:
            self.open_folder(rec.id)
        else:
            self.preview(rec)

    def open_selected(self) -> None:
        items = self.selected()
        if len(items) == 1:
            view = self.current_view()
            self.activate(view.currentIndex())

    def open_file(self, rec: FileRecord) -> None:
        if rec.broken and not self.engine.local_copy(rec):
            self.toast.show_message(f'"{rec.name}" is damaged: some of its data was deleted from Telegram')
            return
        local = self.engine.local_copy(rec)
        if local:
            self.db.touch(rec.id)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(local)))
            return
        self.toast.show_message(f"Downloading {rec.name}...")
        dest = self.engine.cache_path(rec)
        self.engine.enqueue_download(rec.id, str(dest), lambda p: self.bridge.call_main(
            QDesktopServices.openUrl, QUrl.fromLocalFile(p)))

    def locate_file(self, file_id: int) -> None:
        rec = self.db.get(file_id)
        if rec is None or rec.status != "ready":
            self.toast.show_message("That file no longer exists")
            return
        if rec.trashed_at is not None:
            self.set_section("trash")
            target = next((r.id for r in self.db.ancestors(rec.id) if r.trash_root), rec.id)
        else:
            self.open_folder(rec.parent_id or ROOT_ID)
            target = rec.id
        for row, r in enumerate(self.model.records):
            if r.id == target:
                view = self.current_view()
                index = self.model.index(row, 0)
                view.clearSelection()
                view.setCurrentIndex(index)
                view.selectionModel().select(index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
                view.scrollTo(index)
                break

    def reveal(self, path: str) -> None:
        target = path if os.path.isdir(path) else os.path.dirname(path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(target))

    def context_menu(self, view, pos: QPoint) -> None:
        index = view.indexAt(pos)
        global_pos = view.viewport().mapToGlobal(pos)
        if index.isValid():
            self.item_menu(index, global_pos)
        else:
            view.clearSelection()
            self.background_menu(global_pos)

    def item_menu(self, index: QModelIndex, global_pos: QPoint) -> None:
        view = self.current_view()
        if not view.selectionModel().isRowSelected(index.row(), QModelIndex()) or len(self.selected()) == 0:
            view.selectionModel().clearSelection()
            view.setCurrentIndex(index)
            view.selectionModel().select(index, QItemSelectionModel.Select | QItemSelectionModel.Rows)
        items = self.selected()
        if not items:
            return
        menu = QMenu(self)
        ic = lambda n: icons.glyph(n, theme.TEXT, 18)
        if self.section == "trash" and not self.query:
            menu.addAction(ic("restore"), "Restore", lambda: self.restore(items))
            menu.addSeparator()
            menu.addAction(ic("trash"), "Delete forever", lambda: self.delete_forever(items))
        else:
            single = items[0] if len(items) == 1 else None
            if single:
                if single.is_dir:
                    menu.addAction(ic("open"), "Open", lambda: self.activate(index))
                else:
                    menu.addAction(ic("search"), "Preview", lambda: self.preview(single))
                    menu.addAction(ic("open"), "Open with app", lambda: self.open_file(single))
                if self.query or self.section != "drive":
                    menu.addAction(ic("drive"), "Show in folder", lambda: self.open_folder(single.parent_id))
            menu.addAction(ic("download"), "Download", lambda: self.download(items))
            if single:
                menu.addAction(ic("edit"), "Rename", lambda: self.rename(single))
            if all(r.starred for r in items):
                menu.addAction(ic("star"), "Remove from starred", lambda: self.star(items, False))
            else:
                menu.addAction(ic("star"), "Add to starred", lambda: self.star(items, True))
            menu.addAction(ic("move"), "Move to...", lambda: self.move_to(items))
            menu.addAction(ic("copy"), "Make a copy", lambda: self.make_copy(items))
            files = [r for r in items if not r.is_dir]
            if files and all(r.offline_path for r in files):
                menu.addAction(ic("offline"), "Remove offline copy", lambda: self.remove_offline(files))
            elif files:
                menu.addAction(ic("offline"), "Make available offline", lambda: self.make_offline(files))
            if single:
                if self.share is not None and not single.broken:
                    active = [l for l, _ in self.share.active_links() if l.file_id == single.id]
                    if active:
                        menu.addAction(ic("link"), "Stop sharing link", lambda: self._stop_item_links(single.id))
                    menu.addAction(ic("upload"), "Share link...", lambda: self.share_file(single))
                menu.addAction(ic("link"), "Copy WebDAV Link", lambda: self.copy_link(single))
                if self.drive.running:
                    menu.addAction(ic("mount"), "Show in File Explorer", lambda: self.show_in_explorer(single))
            if single:
                menu.addAction(ic("info"), "View information", lambda: DetailsDialog(self, single).exec())
            menu.addSeparator()
            menu.addAction(ic("trash"), "Move to Trash", lambda: self.trash(items))
        menu.exec(global_pos)

    def background_menu(self, global_pos: QPoint) -> None:
        menu = QMenu(self)
        ic = lambda n: icons.glyph(n, theme.TEXT, 18)
        if self.section == "trash" and not self.query:
            act = menu.addAction(ic("trash"), "Empty Trash", self.empty_trash)
            act.setEnabled(bool(self.model.records))
        elif self.section == "drive" and not self.query:
            menu.addAction(ic("folder-plus"), "New Folder", self.new_folder)
            menu.addAction(ic("upload"), "Upload Files...", self.upload_files)
            menu.addAction(ic("folder-upload"), "Upload Folder...", self.upload_folder)
            if self.folder_id != ROOT_ID:
                menu.addAction(ic("link"), "Copy WebDAV Link", lambda: self.copy_link(self.db.get(self.folder_id)))
        menu.addSeparator()
        menu.addAction(ic("refresh"), "Refresh", self.refresh)
        menu.exec(global_pos)

    def _target_folder(self) -> int:
        return self.folder_id if self.section == "drive" and not self.query else ROOT_ID

    def upload_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Upload files")
        self._upload_paths(paths)

    def upload_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Upload folder")
        if path:
            self._upload_paths([path])

    def _upload_paths(self, paths: list[str], parent: Optional[int] = None) -> None:
        parent = parent or self._target_folder()
        for p in paths:
            if os.path.isdir(p):
                self.engine.enqueue_upload_folder(p, parent)
            elif os.path.isfile(p):
                self.engine.enqueue_upload(p, parent)

    def import_drive_link(self) -> None:
        from ..links import link_service
        from .google import GoogleMoveDialog

        if self._link_dialog is None:
            self._link_dialog = GoogleMoveDialog(self.bridge, self, link_mode=True)
            self._link_dialog.ended.connect(self._import_ended)
        dialog = self._link_dialog
        dialog.bring_up()
        clip = QGuiApplication.clipboard().text().strip()
        try:
            link_service(clip)
            if not dialog.link.text().strip():
                dialog.link.setText(clip)
        except ValueError:
            pass
        dialog.link.setFocus()
        dialog.link.selectAll()

    def move_from_google(self) -> None:
        from .google import GoogleMoveDialog

        if self._google_dialog is None:
            self._google_dialog = GoogleMoveDialog(self.bridge, self)
            self._google_dialog.ended.connect(self._import_ended)
        self._google_dialog.bring_up()

    def _import_ended(self, text: str) -> None:
        """An import or move finished in the background."""
        if self.isVisible() and not self.isMinimized() or self.tray is None:
            self.toast.show_message(text)
        else:
            self.tray.showMessage("TDrive", text, icons.app_icon(), 8000)

    def move_from_synced(self, service: str) -> None:
        from .cloudmove import SyncedMoveDialog

        dialog = self._synced_dialogs.get(service)
        if dialog is None:
            dialog = self._synced_dialogs[service] = SyncedMoveDialog(self.bridge, self, service)
            dialog.ended.connect(self._import_ended)
        dialog.bring_up()

    def new_folder(self) -> None:
        if self.section != "drive" or self.query:
            self.set_section("drive")
            self.sidebar.select("drive")
        name = TextPrompt.ask(self, "New folder", "Folder name", self.db.unique_name(self.folder_id, "Untitled folder"))
        if not name:
            return
        try:
            self.db.mkdir(self.folder_id, name)
        except NameConflict:
            self.toast.show_message(f'"{name}" already exists here')
        except ValueError as e:
            self.toast.show_message(str(e))

    def rename_selected(self) -> None:
        items = self.selected()
        if len(items) == 1 and self.section != "trash":
            self.rename(items[0])

    def rename(self, rec: FileRecord) -> None:
        name = TextPrompt.ask(self, "Rename", "New name", rec.name, select_stem=not rec.is_dir)
        if not name or name == rec.name:
            return
        try:
            self.db.rename(rec.id, name)
        except NameConflict:
            self.toast.show_message(f'"{name}" already exists here')
        except ValueError as e:
            self.toast.show_message(str(e))

    def trash_selected(self) -> None:
        items = self.selected()
        if not items:
            return
        if self.section == "trash" and not self.query:
            self.delete_forever(items)
        else:
            self.trash(items)

    def trash(self, items: list[FileRecord]) -> None:
        for rec in items:
            self.db.trash(rec.id)
        label = f'"{items[0].name}"' if len(items) == 1 else f"{len(items)} items"
        self.toast.show_message(f"{label} moved to Trash")

    def restore(self, items: list[FileRecord]) -> None:
        for rec in items:
            self.db.restore(rec.id)
        self.toast.show_message("Restored")

    def delete_forever(self, items: list[FileRecord]) -> None:
        label = f'"{items[0].name}"' if len(items) == 1 else f"{len(items)} items"
        if not confirm(self, f"Delete {label} forever?",
                       "The encrypted chunks are deleted from Telegram. This cannot be undone.", "Delete forever",
                       danger=True):
            return
        for rec in items:
            self.db.purge(rec.id)
        self.engine.kick()

    def empty_trash(self) -> None:
        if confirm(self, "Empty Trash?", "All items in Trash are deleted forever, including their chunks on "
                   "Telegram. This cannot be undone.", "Empty Trash", danger=True):
            self.bridge.run(self.engine.empty_trash(), lambda n: self.toast.show_message(f"Deleted {n} items"))

    def download(self, items: list[FileRecord]) -> None:
        if len(items) == 1 and not items[0].is_dir:
            dest, _ = QFileDialog.getSaveFileName(self, "Download", str(Path.home() / "Downloads" / items[0].name))
            if dest:
                self.engine.enqueue_download(items[0].id, dest)
            return
        folder = QFileDialog.getExistingDirectory(self, "Download to folder", str(Path.home() / "Downloads"))
        if not folder:
            return
        for rec in items:
            self.engine.enqueue_download(rec.id, os.path.join(folder, rec.name))

    def make_offline(self, items: list[FileRecord]) -> None:
        for rec in items:
            self.engine.make_offline(rec.id)
        self.toast.show_message("Downloading for offline use")

    def remove_offline(self, items: list[FileRecord]) -> None:
        for rec in items:
            self.engine.remove_offline(rec.id)

    def preview(self, rec: FileRecord) -> None:
        files = [r for r in self.model.records if not r.is_dir]
        index = next((i for i, r in enumerate(files) if r.id == rec.id), 0)
        self.video_thumbs.set_paused(True)
        try:
            PreviewDialog(self, files or [rec], index).exec()
        finally:
            self.video_thumbs.set_paused(False)

    def share_file(self, rec: FileRecord) -> None:
        if not self.share.can_share:
            if confirm(self, "Set up sharing first", NEED_RELAY + " It takes a few minutes and is free.", "Set up sharing"):
                self.open_settings(1)
            if not self.share.can_share:
                return
        ShareDialog(self.share, rec, self).exec()
        self._update_links_badge()

    def manage_links(self) -> None:
        if self.share is not None:
            def _open_shared(link) -> None:
                if link.is_dir:
                    self.open_folder(link.file_id)
                else:
                    rec = self.engine.db.get(link.file_id)
                    if rec is not None:
                        self.open_folder(rec.parent_id or ROOT_ID)
            ActiveLinksDialog(self.share, self, on_open=_open_shared).exec()
            self._update_links_badge()

    def _stop_item_links(self, file_id: int) -> None:
        if self.share is None:
            return
        for link, _ in self.share.active_links():
            if link.file_id == file_id:
                self.share.revoke(link.token)
        self._update_links_badge()
        self.toast.show_message("Sharing link stopped")

    def _update_links_badge(self) -> None:
        if self.share is not None:
            active = self.share.active_links()
            label = ""
            if len(active) == 1:
                lnk = active[0][0]
                label = ("📁 " if lnk.is_dir else "") + lnk.name
            self.topbar.set_active_links(len(active), label)

    def star(self, items: list[FileRecord], starred: bool) -> None:
        self.db.set_starred([r.id for r in items], starred)
        label = f'"{items[0].name}"' if len(items) == 1 else f"{len(items)} items"
        self.toast.show_message(f"{label} {'added to' if starred else 'removed from'} Starred")

    def move_to(self, items: list[FileRecord]) -> None:
        dlg = MoveDialog(self.db, items, self)
        if dlg.exec() and dlg.chosen is not None:
            self.move_items([r.id for r in items], dlg.chosen)

    def make_copy(self, items: list[FileRecord]) -> None:
        made = 0
        for rec in items:
            stem, ext = split_name(rec.name)
            name = self.db.unique_name(rec.parent_id, f"Copy of {stem}{ext}" if not rec.is_dir else f"Copy of {rec.name}")
            try:
                self.db.copy(rec.id, rec.parent_id, name)
                made += 1
            except (ValueError, NameConflict) as e:
                self.toast.show_message(str(e))
        if made:
            self.toast.show_message("Copy made" if made == 1 else f"{made} copies made")

    def copy_link(self, rec: FileRecord) -> None:
        path = self.db.path_of(rec.id) + ("/" if rec.is_dir else "")
        QGuiApplication.clipboard().setText(self.webdav.url + quote(path))
        self.toast.show_message("WebDAV link copied")

    def show_in_explorer(self, rec: FileRecord) -> None:
        target = self.drive.letter + self.db.path_of(rec.id).replace("/", "\\")
        if rec.is_dir:
            subprocess.Popen(["explorer", target])
        else:
            subprocess.Popen(["explorer", "/select,", target])

    def check_files(self) -> None:
        self.toast.show_message("Checking that every file's data is still in Telegram...", 60000)

        def progress(done: int, total: int) -> None:
            self.bridge.call_main(self.toast.show_message, f"Checking files... {done:,} of {total:,} pieces", 60000)

        def finished(result: dict) -> None:
            self.toast.hide()
            broken = result["broken"]
            if not broken:
                QMessageBox.information(self, "Check files", f"All {result['checked']:,} files are intact. "
                                        f"{result['pieces']:,} pieces checked.")
                return
            names = "\n".join(broken[:12]) + ("\n..." if len(broken) > 12 else "")
            QMessageBox.warning(self, "Check files",
                                f"{len(broken)} file(s) are damaged because some of their data was deleted from "
                                f"Saved Messages. They are marked in red and cannot be recovered; you can move "
                                f"them to Trash and upload them again.\n\n{names}")

        def failed(e: Exception) -> None:
            self.toast.show_message(f"Check failed: {e}")
        self.bridge.run(self.engine.check_files(progress), finished, failed)

    def sign_out(self) -> None:
        if not confirm(self, "Sign out of Telegram?", "TDrive will close. Your files stay in your Telegram and "
                       "the local index is kept, so signing back in restores everything.", "Sign out", danger=True):
            return
        if self.engine.demo:
            self.quit_app()
            return
        self.bridge.run(self.engine.log_out(), lambda _: self.quit_app())

    def _setup_tray(self) -> None:
        self._quitting = False
        self._tray_hint_shown = False
        self.tray: Optional[QSystemTrayIcon] = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(icons.app_icon(), self)
        self.tray.setToolTip("TDrive")
        menu = QMenu()
        menu.addAction(icons.glyph("drive", theme.TEXT, 18), "Open TDrive", self.show_window)
        menu.addAction(icons.glyph("mount", theme.TEXT, 18), "Open drive in File Explorer", self.open_drive)
        if autostart_supported():
            self._autostart_action = menu.addAction("Start with Windows")
            self._autostart_action.setCheckable(True)
            self._autostart_action.setChecked(autostart_enabled())
            self._autostart_action.toggled.connect(set_autostart)
        menu.addSeparator()
        menu.addAction(icons.glyph("close", theme.TEXT, 18), "Quit TDrive", self.quit_app)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def open_drive(self) -> None:
        if self.drive.running:
            os.startfile(self.drive.letter + "\\")
        else:
            self.show_window()
            self.open_mount()

    def quit_app(self) -> None:
        self._quitting = True
        if not self.close():
            self._quitting = False

    def closeEvent(self, event) -> None:
        if self.tray is not None and not self._quitting:
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                where = f"Your drive {self.drive.letter} stays available." if self.drive.running else "Uploads keep running."
                self.tray.showMessage("TDrive is still running", f"{where} Right-click the TDrive icon in the tray to quit.",
                                      icons.app_icon(), 6000)
            return
        active = sum(1 for j in self.engine.jobs.values() if not j.finished)
        staged = self.drive.busy()
        if active or staged:
            text = (f"{max(active, staged)} transfer(s) are still running. Uploads pick up from their last finished "
                    "20 MB piece the next time you open TDrive; downloads start again.")
            if not confirm(self, "Quit TDrive?", text, "Quit"):
                event.ignore()
                return
        if self.tray is not None:
            self.tray.hide()
        event.accept()
        QApplication.quit()

    def _retry(self, job_id: int) -> None:
        self.uploader.remove([job_id])
        self.engine.retry_job(job_id)

    def open_settings(self, page: int = 0) -> None:
        SettingsDialog(self.bridge, self.webdav, self.save_settings, self, self.share, page).exec()
        self.sidebar.set_quota(self.engine.settings.quota_gb)
        self.refresh()

    def open_mount(self) -> None:
        MountDialog(self.webdav, self.drive, self.engine.settings, self.save_settings, self).exec()
        self.refresh()

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_supported() -> bool:
    import sys

    return sys.platform == "win32" and getattr(sys, "frozen", False)


def autostart_enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, "TDrive")
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    import sys
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "TDrive", 0, winreg.REG_SZ, f'"{sys.executable}" --minimized')
        else:
            try:
                winreg.DeleteValue(key, "TDrive")
            except OSError:
                pass
