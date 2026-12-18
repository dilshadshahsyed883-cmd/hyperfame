# -*- coding: utf-8 -*-
# author: Yabin Zheng
# Email: sczhengyabin@hotmail.com

from __future__ import print_function
import sys
from mainwindow import MainWindow
from PyQt5.Qt import QApplication
from PyQt5.QtCore import Qt


def main():
    # Enable Qt's native high-DPI handling before QApplication is created.
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)

    font = app.font()
    if sys.platform.startswith("win"):
        font.setFamily("Microsoft YaHei")
    else:
        font.setFamily("Ubuntu")
    app.setFont(font)

    main_window = MainWindow()
    main_window.setWindowTitle("Image Downloader")

    # Size and center the window using the current monitor's usable geometry.
    # This avoids a fixed 800x718 window being clipped on smaller displays.
    screen = app.primaryScreen()
    if screen is not None:
        area = screen.availableGeometry()
        minimum_width = min(700, max(320, area.width() - 16))
        minimum_height = min(520, max(280, area.height() - 40))
        main_window.setMinimumSize(minimum_width, minimum_height)
        width = min(area.width(), max(minimum_width, min(1480, int(area.width() * 0.94))))
        height = min(area.height(), max(minimum_height, min(920, int(area.height() * 0.90))))
        main_window.resize(width, height)
        x = area.x() + max(0, (area.width() - width) // 2)
        y = area.y() + max(0, (area.height() - height) // 2)
        main_window.move(x, y)

    main_window.show()

    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
