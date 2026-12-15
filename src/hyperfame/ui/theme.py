"""HyperFame Studio visual system."""

APP_STYLESHEET = """
QWidget {
    background: #0b0d14;
    color: #e9eaf2;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 10pt;
}
QMainWindow, QDialog { background: #0b0d14; }
QFrame#Sidebar { background: #0e111b; border-right: 1px solid #222638; }
QFrame#Topbar { background: #10131e; border-bottom: 1px solid #24283a; }
QFrame#Panel, QFrame#MetricCard, QFrame#Surface {
    background: #131725; border: 1px solid #252b40; border-radius: 12px;
}
QFrame#PanelSubtle { background: #101421; border: 1px solid #22283a; border-radius: 10px; }
QLabel#PageTitle { font-size: 21pt; font-weight: 700; color: #f5f6ff; }
QLabel#SectionTitle { font-size: 11pt; font-weight: 650; color: #f0f1fa; }
QLabel#Muted { color: #8991a8; }
QLabel#Eyebrow { color: #9d8bff; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }
QLabel#MetricValue { font-size: 22pt; font-weight: 700; color: #f4f5ff; }
QLabel#MetricLabel { color: #929ab0; font-size: 9pt; }
QLabel#Pill { background: #22233e; color: #b8aaff; border: 1px solid #3b3565; border-radius: 9px; padding: 4px 9px; font-size: 8pt; font-weight: 650; }
QLabel#StatusGood { color: #56d6a1; }
QLabel#StatusWarn { color: #f0bd67; }
QLabel#StatusBad { color: #f27c91; }
QPushButton {
    background: #20263a; color: #e8eaff; border: 1px solid #303851;
    border-radius: 8px; padding: 8px 13px; font-weight: 600;
}
QPushButton:hover { background: #2a3350; border-color: #59658d; }
QPushButton:pressed { background: #353b60; }
QPushButton:disabled { color: #60687d; background: #171b28; border-color: #252b3a; }
QPushButton#PrimaryButton { background: #7657ed; border: 1px solid #8b72ff; color: white; }
QPushButton#PrimaryButton:hover { background: #896df7; }
QPushButton#GhostButton { background: transparent; border: 1px solid #30364a; }
QPushButton#DangerButton { background: #351e2a; border: 1px solid #613044; color: #ff9aaa; }
QPushButton#NavButton {
    text-align: left; background: transparent; border: 0; border-radius: 8px;
    color: #9da5bb; padding: 10px 12px; font-weight: 550;
}
QPushButton#NavButton:hover { background: #191e2e; color: #f2f3ff; }
QPushButton#NavButton:checked { background: #24213e; color: #c8baff; border: 1px solid #3b3565; }
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #0d111c; color: #e9eaf2; border: 1px solid #2a3043;
    border-radius: 8px; padding: 8px; selection-background-color: #7657ed;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus { border-color: #8068ed; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox QAbstractItemView { background: #171c2a; color: #e9eaf2; selection-background-color: #4d3d91; border: 1px solid #343a50; }
QCheckBox { spacing: 8px; color: #cbd0df; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px; background: #0d111c; border: 1px solid #3a4159; }
QCheckBox::indicator:checked { background: #7657ed; border-color: #927bff; }
QSlider::groove:horizontal { height: 5px; background: #2b3042; border-radius: 2px; }
QSlider::handle:horizontal { background: #9b83ff; width: 13px; margin: -5px 0; border-radius: 6px; }
QProgressBar { background: #202638; border: 0; border-radius: 4px; height: 7px; text-align: center; }
QProgressBar::chunk { background: #8064f0; border-radius: 4px; }
QTabWidget::pane { border: 1px solid #282e42; border-radius: 8px; top: -1px; }
QTabBar::tab { background: #111522; color: #929ab0; padding: 9px 14px; border: 1px solid #252b3c; border-bottom: 0; border-top-left-radius: 7px; border-top-right-radius: 7px; }
QTabBar::tab:selected { background: #20213a; color: #c8baff; }
QTableWidget, QTreeWidget, QListWidget { background: #101421; alternate-background-color: #141a29; border: 1px solid #262d40; border-radius: 8px; gridline-color: #252b3d; }
QHeaderView::section { background: #171d2c; color: #98a1b7; padding: 8px; border: 0; border-bottom: 1px solid #2a3043; font-weight: 650; }
QTableWidget::item, QListWidget::item { padding: 7px; border-bottom: 1px solid #202638; }
QTableWidget::item:selected, QListWidget::item:selected { background: #302953; color: #f5f2ff; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #343b51; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #252b3d; }
QToolTip { background: #20263a; color: #f5f6ff; border: 1px solid #49516b; padding: 5px; }
"""
