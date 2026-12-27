from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

BG = "#1E1E1E"
SIDEBAR = "#191919"
SURFACE = "#252527"
SURFACE_HI = "#2C2C2E"
HOVER = "#2A2A2D"
BORDER = "#323235"
TEXT = "#FFFFFF"
TEXT_2 = "#A1A1A6"
TEXT_3 = "#6E6E73"
ACCENT = "#0A84FF"
ACCENT_HI = "#409CFF"
DANGER = "#FF453A"
SUCCESS = "#30D158"
WARNING = "#FFD60A"

FONT_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter", "Helvetica Neue", "Arial"]

QSS = f"""
* {{ color: {TEXT}; font-size: 13px; outline: 0; }}
QMainWindow, QDialog, #Content {{ background: {BG}; }}
QToolTip {{ background: {SURFACE_HI}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px 8px; border-radius: 6px; }}

#Sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
#SidebarScroll, #SidebarNav {{ background: transparent; }}
#Brand {{ font-size: 18px; font-weight: 600; }}
#NavButton {{ background: transparent; text-align: left; padding: 8px 14px; border: none; border-radius: 18px; color: {TEXT_2}; font-size: 13.5px; }}
#NavButton:hover {{ background: {HOVER}; color: {TEXT}; }}
#NavButton:checked {{ background: rgba(10, 132, 255, 0.18); color: {ACCENT_HI}; font-weight: 600; }}
#SectionLabel {{ color: {TEXT_3}; font-size: 11.5px; font-weight: 600; padding-left: 14px; }}
#CategorySize {{ color: {TEXT_3}; font-size: 11.5px; background: transparent; }}
#Meter QLabel {{ color: {TEXT_2}; font-size: 12px; }}
#MeterTitle {{ color: {TEXT}; font-weight: 600; font-size: 12.5px; }}
#GoogleCard {{ background: rgba(10, 132, 255, 0.10); border: 1px solid rgba(10, 132, 255, 0.35); border-radius: 12px; }}
#GoogleCard QLabel {{ background: transparent; }}
#GoogleTitle {{ color: {TEXT}; font-weight: 600; font-size: 12.5px; }}
#GoogleHint {{ color: {TEXT_2}; font-size: 11.5px; }}
QPushButton#GoogleMove {{ background: {ACCENT}; border: none; border-radius: 15px; padding: 6px 12px; font-weight: 600; font-size: 12.5px; color: #FFFFFF; }}
QPushButton#GoogleMove:hover {{ background: {ACCENT_HI}; }}
QPushButton#GoogleLink {{ background: transparent; border: 1px solid rgba(10, 132, 255, 0.55); border-radius: 13px; padding: 5px 12px; font-weight: 600; font-size: 12px; color: {ACCENT_HI}; }}
QPushButton#GoogleLink:hover {{ background: rgba(10, 132, 255, 0.16); }}
#DavStatus {{ color: {TEXT_3}; font-size: 11.5px; }}

#TopBar {{ background: {BG}; }}
#Search {{ background: {SURFACE}; border: 1px solid transparent; border-radius: 20px; padding: 9px 16px; font-size: 14px; }}
#Search:focus {{ border: 1px solid {ACCENT}; background: {SURFACE_HI}; }}
#NewButton {{ background: {ACCENT}; border: none; border-radius: 18px; padding: 9px 20px 9px 16px; font-weight: 600; font-size: 13.5px; }}
#NewButton:hover {{ background: {ACCENT_HI}; }}
#NewButton::menu-indicator {{ image: none; width: 0; }}
#IconButton {{ background: transparent; border: none; border-radius: 17px; padding: 6px; }}
#IconButton:hover {{ background: {HOVER}; }}
QDialog#Preview {{ background: #121214; }}
#PreviewTop {{ background: #1A1A1C; border-bottom: 1px solid {BORDER}; }}
#PreviewName {{ font-size: 15px; font-weight: 600; }}
#PreviewMeta {{ color: {TEXT_2}; font-size: 12px; }}
#PreviewText {{ background: #161618; border: none; font-family: Consolas, "Cascadia Mono", monospace; font-size: 13px; padding: 16px; }}
#ZoomBar {{ background: rgba(32, 32, 35, 235); border: 1px solid {BORDER}; border-radius: 20px; }}
#ZoomLevel {{ background: transparent; border: none; border-radius: 14px; padding: 5px 10px; min-width: 44px; font-weight: 600; }}
#ZoomLevel:hover {{ background: {HOVER}; }}
#MediaBar {{ background: #1A1A1C; border-top: 1px solid {BORDER}; }}
#MediaTime {{ color: {TEXT_2}; font-size: 12px; }}
QSlider#Seek::groove:horizontal {{ height: 4px; background: {SURFACE_HI}; border-radius: 2px; }}
QSlider#Seek::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider#Seek::handle:horizontal {{ background: #FFFFFF; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }}
#Avatar {{ background: transparent; border: none; border-radius: 21px; padding: 0; }}
#Avatar:hover {{ background: {HOVER}; }}
#ProfileName {{ font-size: 15px; font-weight: 600; }}
#ProfileSub {{ color: {TEXT_2}; font-size: 12.5px; }}
#ProfileBadge {{ color: {SUCCESS}; font-size: 11.5px; padding-top: 4px; }}
#Segment {{ background: {SURFACE}; border-radius: 17px; }}
#SegmentButton {{ background: transparent; border: none; border-radius: 15px; padding: 5px 10px; }}
#SegmentButton:checked {{ background: {SURFACE_HI}; }}

#Crumb {{ background: transparent; border: none; border-radius: 8px; padding: 4px 8px; font-size: 20px; color: {TEXT_2}; }}
#Crumb:hover {{ background: {HOVER}; color: {TEXT}; }}
#CrumbCurrent {{ font-size: 20px; font-weight: 600; padding: 4px 8px; }}
#CrumbSub {{ color: {TEXT_2}; font-size: 13px; padding: 0 0 9px 6px; }}
#CrumbSep {{ color: {TEXT_3}; font-size: 18px; }}
#EmptyTitle {{ font-size: 17px; font-weight: 600; }}
#EmptyText {{ color: {TEXT_2}; }}

QListView, QTreeView {{ background: {BG}; border: none; }}
QTreeView::item {{ height: 42px; border-bottom: 1px solid #262628; padding-left: 4px; }}
QTreeView::item:hover {{ background: {HOVER}; }}
QTreeView::item:selected {{ background: rgba(10, 132, 255, 0.22); color: {TEXT}; }}
QHeaderView::section {{ background: {BG}; color: {TEXT_2}; border: none; border-bottom: 1px solid {BORDER}; padding: 8px 6px; font-weight: 600; font-size: 12px; }}

QMenu {{ background: {SURFACE_HI}; border: 1px solid {BORDER}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMenu::item:disabled {{ color: {TEXT_3}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}
QMenu::icon {{ padding-left: 8px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #4A4A4E; border-radius: 3px; min-height: 30px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: #5E5E63; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #4A4A4E; border-radius: 3px; min-width: 30px; margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; width: 0; }}

QProgressBar {{ background: {SURFACE_HI}; border: none; border-radius: 2px; max-height: 4px; min-height: 4px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 2px; }}
QProgressBar[state="done"]::chunk {{ background: {SUCCESS}; }}
QProgressBar[state="failed"]::chunk {{ background: {DANGER}; }}
QProgressBar[state="paused"]::chunk, QProgressBar[state="waiting"]::chunk {{ background: {TEXT_3}; }}

#Uploader {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
#UploaderHeader {{ background: {SURFACE_HI}; border-top-left-radius: 14px; border-top-right-radius: 14px; }}
#UploaderTitle {{ font-weight: 600; font-size: 13.5px; }}
#JobName {{ font-size: 12.5px; }}
#JobStatus {{ color: {TEXT_2}; font-size: 11.5px; }}
#TextLink {{ background: transparent; border: none; color: {ACCENT_HI}; font-size: 12px; padding: 2px 4px; }}
#TextLink:hover {{ text-decoration: underline; }}

QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 10px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {SURFACE_HI}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}
QPushButton {{ background: {SURFACE_HI}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 16px; }}
QPushButton:hover {{ background: #3A3A3D; }}
QPushButton:disabled {{ color: {TEXT_3}; }}
QPushButton#Primary {{ background: {ACCENT}; border: none; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {ACCENT_HI}; }}
QPushButton#Primary:disabled {{ background: #1F3A5C; color: {TEXT_3}; }}
QPushButton#Danger {{ background: transparent; border: 1px solid {DANGER}; color: {DANGER}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 10px; top: -1px; background: {BG}; }}
QTabBar::tab {{ background: transparent; color: {TEXT_2}; padding: 8px 16px; border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTableWidget {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; gridline-color: {BORDER}; }}
QTableWidget::item:selected {{ background: rgba(10, 132, 255, 0.3); }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {TEXT_3}; background: {SURFACE}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
#GooglePickTree {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; padding: 4px; }}
#GooglePickTree::item {{ padding: 2px 2px; }}
#GooglePickTree::item:selected {{ background: rgba(10, 132, 255, 0.18); color: {TEXT}; }}
#GooglePickTree::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1.5px solid {TEXT_2}; background: transparent; }}
#GooglePickTree::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
#GooglePickTree::indicator:indeterminate {{ background: rgba(10, 132, 255, 0.35); border-color: {ACCENT}; }}
#GooglePickTree QHeaderView::section {{ background: {SURFACE}; color: {TEXT_2}; border: none; border-bottom: 1px solid {BORDER}; padding: 6px 8px; font-weight: 600; }}
#DialogTitle {{ font-size: 20px; font-weight: 600; }}
#Hint {{ color: {TEXT_2}; }}
#Error {{ color: {DANGER}; }}
#Code {{ font-family: Consolas, "Cascadia Mono", Menlo, monospace; font-size: 13px; background: #141416; }}
#Toast {{ background: {SURFACE_HI}; border: 1px solid {BORDER}; border-radius: 10px; padding: 10px 16px; }}
"""


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPointSizeF(9.75)
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    pal = QPalette()
    for role, color in ((QPalette.Window, BG), (QPalette.Base, BG), (QPalette.AlternateBase, SURFACE),
                        (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.ButtonText, TEXT),
                        (QPalette.Button, SURFACE_HI), (QPalette.Highlight, ACCENT),
                        (QPalette.HighlightedText, TEXT), (QPalette.PlaceholderText, TEXT_3),
                        (QPalette.ToolTipBase, SURFACE_HI), (QPalette.ToolTipText, TEXT)):
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setStyleSheet(QSS)
