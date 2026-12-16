"""HyperFame Studio light visual system inspired by ChatGPT's clean interface."""

APP_STYLESHEET = """
QWidget {
    background: #ffffff;
    color: #202123;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 10pt;
}
QMainWindow, QDialog { background: #ffffff; }
QWidget#PageStack { background: #ffffff; }
QFrame#Sidebar { background: #f9f9f9; border-right: 1px solid #e5e5e5; }
QFrame#Topbar { background: #ffffff; border-bottom: 1px solid #e5e5e5; }
QFrame#StatusBar { background: #f9f9f9; border-top: 1px solid #e5e5e5; }
QFrame#Panel, QFrame#MetricCard, QFrame#Surface {
    background: #ffffff; border: 1px solid #e5e7eb; border-radius: 12px;
}
QFrame#PanelSubtle { background: #f7f7f8; border: 1px solid #e5e7eb; border-radius: 10px; }
QLabel#PageTitle { font-size: 21pt; font-weight: 700; color: #202123; }
QLabel#SectionTitle { font-size: 11pt; font-weight: 650; color: #202123; }
QLabel#Muted { color: #6b7280; }
QLabel#Eyebrow { color: #6b7280; font-size: 8pt; font-weight: 700; letter-spacing: 1px; }
QLabel#MetricValue { font-size: 22pt; font-weight: 700; color: #202123; }
QLabel#MetricLabel { color: #6b7280; font-size: 9pt; }
QLabel#Pill { background: #eff6ff; color: #1d4ed8; border: 1px solid #dbeafe; border-radius: 9px; padding: 4px 9px; font-size: 8pt; font-weight: 650; }
QLabel#StatusGood { color: #15803d; }
QLabel#StatusWarn { color: #b45309; }
QLabel#StatusBad { color: #b91c1c; }
QPushButton {
    background: #f7f7f8; color: #202123; border: 1px solid #e5e7eb;
    border-radius: 8px; padding: 8px 13px; font-weight: 600;
}
QPushButton:hover { background: #f0f1f3; border-color: #d1d5db; }
QPushButton:pressed { background: #e5e7eb; }
QPushButton:disabled { color: #9ca3af; background: #f9fafb; border-color: #e5e7eb; }
QPushButton#PrimaryButton { background: #2f6fda; border: 1px solid #2f6fda; color: #ffffff; }
QPushButton#PrimaryButton:hover { background: #245fc0; border-color: #245fc0; }
QPushButton#GhostButton { background: transparent; border: 1px solid #e5e7eb; }
QPushButton#GhostButton:hover { background: #f7f7f8; }
QPushButton#DangerButton { background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; }
QPushButton#DangerButton:hover { background: #fee2e2; }
QPushButton#NavButton {
    text-align: left; background: transparent; border: 1px solid transparent;
    border-radius: 8px; color: #5f6368; padding: 10px 12px; font-weight: 550;
}
QPushButton#NavButton:hover { background: #f1f1f1; color: #202123; }
QPushButton#NavButton:checked { background: #ececec; color: #202123; border: 1px solid #e5e5e5; }
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #ffffff; color: #202123; border: 1px solid #d9d9e3;
    border-radius: 8px; padding: 8px; selection-background-color: #2f6fda;
    selection-color: #ffffff;
}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus { border-color: #2f6fda; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox QAbstractItemView { background: #ffffff; color: #202123; selection-background-color: #e8f0fe; selection-color: #1d4ed8; border: 1px solid #e5e7eb; }
QCheckBox { spacing: 8px; color: #374151; }
QCheckBox::indicator { width: 16px; height: 16px; border-radius: 4px; background: #ffffff; border: 1px solid #cbd5e1; }
QCheckBox::indicator:checked { background: #2f6fda; border-color: #2f6fda; }
QSlider::groove:horizontal { height: 5px; background: #e5e7eb; border-radius: 2px; }
QSlider::handle:horizontal { background: #2f6fda; width: 13px; margin: -5px 0; border-radius: 6px; }
QProgressBar { background: #e5e7eb; border: 0; border-radius: 4px; height: 7px; text-align: center; }
QProgressBar::chunk { background: #2f6fda; border-radius: 4px; }
QTabWidget::pane { border: 1px solid #e5e7eb; border-radius: 8px; top: -1px; }
QTabBar::tab { background: #f7f7f8; color: #6b7280; padding: 9px 14px; border: 1px solid #e5e7eb; border-bottom: 0; border-top-left-radius: 7px; border-top-right-radius: 7px; }
QTabBar::tab:selected { background: #ffffff; color: #202123; }
QTableWidget, QTreeWidget, QListWidget { background: #ffffff; alternate-background-color: #f9fafb; border: 1px solid #e5e7eb; border-radius: 8px; gridline-color: #e5e7eb; }
QHeaderView::section { background: #f7f7f8; color: #6b7280; padding: 8px; border: 0; border-bottom: 1px solid #e5e7eb; font-weight: 650; }
QTableWidget::item, QListWidget::item { padding: 7px; border-bottom: 1px solid #f0f0f0; }
QTableWidget::item:selected, QListWidget::item:selected { background: #e8f0fe; color: #1d4ed8; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #c7c7c7; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #e5e7eb; }
QToolTip { background: #202123; color: #ffffff; border: 1px solid #202123; padding: 5px; }
"""
