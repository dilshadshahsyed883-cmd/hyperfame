"""Qt controls; workers never update widgets directly."""
import os
from pathlib import Path
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QLabel, QCheckBox, QPushButton, QFileDialog, QMessageBox
from image_tools import desktop_clips, image_paths, process_paths


class ToolsWorker(QThread):
    message = pyqtSignal(str)
    result = pyqtSignal(str)

    def __init__(self, folder, mode):
        super().__init__()
        self.folder, self.mode = folder, mode

    def run(self):
        try:
            paths = image_paths(self.folder)
            self.result.emit(process_paths(paths, self.mode, log=self.message.emit))
        except Exception as exc:
            self.result.emit(f'Failed: {exc}')


class ImageToolsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = None
        layout = QVBoxLayout(self)
        self.auto = QCheckBox('Automatically finish newly downloaded images')
        self.auto.setChecked(True)
        layout.addWidget(self.auto)
        label = QLabel('Alamy sources: blocked (always on)\n'
                       'Ratio settings: horizontal 50 | vertical 0 (top) | zoom 100%\n'
                       'Landscape/square: 16:9 | Portrait: preserved\n'
                       f'Final output: {desktop_clips()}\n\n'
                       'Automatic mode processes only files saved in the current download.\n'
                       'Manual tools include all subfolders of the folder you choose.\n'
                       'WebP: JPG quality 95, white background, first animation frame.\n'
                       'Verified conversion recycles the WebP. Existing JPG: skip WebP.\n'
                       'Collection copies images; existing output files are never overwritten.')
        label.setWordWrap(True)
        layout.addWidget(label)
        self.buttons = []
        for title, mode in [('Collect images to Desktop/Clips', 'collect'),
                            ('Convert WebP to JPG in selected folder', 'convert'),
                            ('Convert + Ratio + Collect to Desktop/Clips', 'finish')]:
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, mode=mode: self.start(mode))
            layout.addWidget(button)
            self.buttons.append(button)
        open_button = QPushButton('Open Desktop/Clips')
        open_button.clicked.connect(self.open_output)
        layout.addWidget(open_button)
        self.status = QLabel('Ready')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()

    def open_output(self):
        folder = desktop_clips()
        folder.mkdir(parents=True, exist_ok=True)
        from PyQt5.QtCore import QUrl
        from PyQt5.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def start(self, mode):
        if self.window.state == 'run' or (self.worker and self.worker.isRunning()):
            QMessageBox.information(self, 'Busy', 'Wait for the current operation to finish.')
            return
        folder = QFileDialog.getExistingDirectory(self, 'Choose source folder', self.window.lineEdit_output.text())
        if not folder:
            return
        self.window.pushButton_start.setEnabled(False)
        for button in self.buttons:
            button.setEnabled(False)
        self.worker = ToolsWorker(folder, mode)
        self.worker.message.connect(self.report)
        self.worker.result.connect(self.status.setText)
        self.worker.finished.connect(self.finished)
        self.worker.start()

    def report(self, message):
        self.status.setText(message)
        self.window.log(message)

    def finished(self):
        self.window.pushButton_start.setEnabled(True)
        for button in self.buttons:
            button.setEnabled(True)
