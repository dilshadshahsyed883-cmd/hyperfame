# -*- coding: utf-8 -*-
# author: Yabin Zheng
# Email: sczhengyabin@hotmail.com

from ui_mainwindow import Ui_MainWindow
from ui_about import Ui_Dialog_about
import utils

from PyQt5.Qt import *
from PyQt5.QtTest import QTest
from threading import Thread
from collections import deque
import shlex
import os

import image_downloader
from logger import logger


class DialogAbout(QDialog):
    def __init__(self):
        super().__init__()
        # Keep the generated UI helper alive for the lifetime of this dialog.
        self.ui = Ui_Dialog_about()
        self.ui.setupUi(self)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.log_queue = deque(maxlen=1500)
        logger.log_hooks.append(self.log)

        # Use composition instead of PyQt/SIP multiple inheritance. Keep the
        # helper alive and expose its generated widgets on MainWindow because
        # the rest of this customized application uses self.widget_name.
        self.ui = Ui_MainWindow()
        self.ui.setupUi(self)
        for name, value in vars(self.ui).items():
            setattr(self, name, value)
        # Prevent an indefinitely growing GUI log from consuming memory.
        self.plainTextEdit_log.setMaximumBlockCount(1500)

        # Put the full form inside a scroll area so short screens and high-DPI
        # displays can still reach every control.
        self._setup_responsive_shell()
        self._install_queue_tabs()
        # Preferred startup configuration: Bing image search through its API.
        self.radioButton_bing.setChecked(True)
        self.radioButton_api.setChecked(True)

        self.dialog_about = DialogAbout()

        self.state = "stop"
        from tools_ui import ImageToolsPage
        self.image_tools_page = ImageToolsPage(self)
        self.queue_tabs.addTab(self.image_tools_page, "Image Tools")

        self.elapsed_timer = QElapsedTimer()

        self.update_timer = QTimer()
        self.update_timer.setInterval(100)
        self.update_timer.timeout.connect(self.update_elapsed_time)

        self.process_log_timer = QTimer()
        self.process_log_timer.setInterval(100)
        self.process_log_timer.timeout.connect(self.progress_log)
        self.process_log_timer.start()

        self.actionAbout.triggered.connect(self.dialog_about.show)

        self.pushButton_load_file.clicked.connect(
            lambda: self.lineEdit_path2file.setText(QFileDialog.getOpenFileName(
                self, "Load keywords from file", "./", "Text files (*.txt)")[0]))
        from pathlib import Path
        from PyQt5.QtCore import QSettings
        settings_path = Path(os.environ["LOCALAPPDATA"]) / "Image-Downloader" / "config" / "settings.ini"
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        self.output_settings = QSettings(str(settings_path), QSettings.IniFormat)
        self.image_tools_page.auto.setChecked(self.output_settings.value("finish_images", True, type=bool))
        self.image_tools_page.auto.toggled.connect(lambda value: self.output_settings.setValue("finish_images", value))
        default_output = str(Path.home() / "Downloads" / "images downloaded")
        legacy_output = r"C:\Users\Computer Surgeon\Downloads\images downloaded"
        saved_output = self.output_settings.value("output_folder", default_output, type=str)
        if os.path.normcase(os.path.normpath(saved_output)) == os.path.normcase(os.path.normpath(legacy_output)):
            saved_output = default_output
        self.lineEdit_output.setText(saved_output)
        self.pushButton_output.clicked.connect(self.select_output_folder)
        self.lineEdit_output.editingFinished.connect(self.save_output_folder)
        if saved_output:
            try:
                saved_output = os.path.abspath(os.path.expandvars(os.path.expanduser(saved_output)))
                os.makedirs(saved_output, exist_ok=True)
                self.lineEdit_output.setText(saved_output)
                self.output_settings.setValue("output_folder", saved_output)
                self.output_settings.sync()
            except OSError as exc:
                message = str(exc)
                QTimer.singleShot(0, lambda message=message: QMessageBox.warning(self, "Output folder unavailable", message))

        self.pushButton_start.clicked.connect(self.start_download)
        self.pushButton_cancel.clicked.connect(self.cancel_download)
        self.checkBox_from_file.toggled.connect(self.update_file_mode_controls)
        self.update_file_mode_controls(self.checkBox_from_file.isChecked())

    def _setup_responsive_shell(self):
        self._responsive_ready = False
        self._compact_layout = None

        # Preserve the generated central widget and its existing layouts.
        original_central = self.takeCentralWidget()
        self._scroll_area = QScrollArea(self)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.NoFrame)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._scroll_area.setWidget(original_central)
        self.setCentralWidget(self._scroll_area)

        # Keep the form usable on compact laptop displays. On narrower logical
        # screens Qt will provide a horizontal scrollbar rather than clipping
        # fields or buttons.
        self.centralwidget.setMinimumWidth(520)
        # Let the scroll area negotiate the content size; do not freeze the
        # original wide layout's minimum width before the compact reflow.

        for edit in (self.lineEdit_keywords, self.lineEdit_path2file,
                     self.lineEdit_output, self.lineEdit_proxy):
            edit.setMinimumWidth(90)
        self.queue_table_minimum_height = 170

    def _apply_responsive_layout(self, force=False):
        if not hasattr(self, "_scroll_area") or not hasattr(self, "queue_tabs"):
            return

        viewport_width = self._scroll_area.viewport().width()
        # Side-by-side panels are comfortable on desktop-width screens.
        # Stack them on smaller laptops to avoid squeezing the control panel.
        compact = viewport_width < 1120
        if not force and compact == self._compact_layout:
            return

        layout = self.gridLayout_3
        for widget in (self.groupBox_config, self.groupBox_2,
                       self.groupBox_3, self.queue_tabs):
            layout.removeWidget(widget)

        if compact:
            layout.addWidget(self.groupBox_config, 0, 0, 1, 2)
            layout.addWidget(self.groupBox_2, 1, 0, 1, 2)
            layout.addWidget(self.groupBox_3, 2, 0, 1, 2)
            layout.addWidget(self.queue_tabs, 3, 0, 1, 2)
            layout.setColumnStretch(0, 1)
            layout.setColumnStretch(1, 0)
            layout.setRowStretch(0, 0)
            layout.setRowStretch(1, 0)
            layout.setRowStretch(2, 0)
            layout.setRowStretch(3, 1)
        else:
            layout.addWidget(self.groupBox_config, 0, 0, 1, 1)
            layout.addWidget(self.groupBox_2, 0, 1, 1, 1)
            layout.addWidget(self.groupBox_3, 1, 0, 1, 2)
            layout.addWidget(self.queue_tabs, 2, 0, 1, 2)
            layout.setColumnStretch(0, 8)
            layout.setColumnStretch(1, 2)
            layout.setRowStretch(0, 7)
            layout.setRowStretch(1, 3)
            layout.setRowStretch(2, 4)
            layout.setRowStretch(3, 0)

        self._compact_layout = compact
        self.centralwidget.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_responsive_ready", False):
            self._apply_responsive_layout()

    def _install_queue_tabs(self):
        self.queue_items = []
        self.current_queue_row = None

        self.queue_tabs = QTabWidget(self.centralwidget)
        self.queue_page = QWidget(self.queue_tabs)
        queue_layout = QVBoxLayout(self.queue_page)

        self.queue_summary = QLabel("No queue loaded.", self.queue_page)
        self.queue_summary.setWordWrap(True)
        queue_layout.addWidget(self.queue_summary)

        self.queue_table = QTableWidget(self.queue_page)
        self.queue_table.setColumnCount(6)
        self.queue_table.setHorizontalHeaderLabels(
            ["#", "Keyword", "Target", "Downloaded", "Remaining", "Status"])
        self.queue_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.queue_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.queue_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.queue_table.setAlternatingRowColors(True)
        self.queue_table.setMinimumHeight(170)
        self.queue_table.verticalHeader().setVisible(False)
        header = self.queue_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for column in (2, 3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        queue_layout.addWidget(self.queue_table)

        self.gridLayout_3.removeWidget(self.plainTextEdit_log)
        self.queue_tabs.addTab(self.queue_page, "Queue")
        self.queue_tabs.addTab(self.plainTextEdit_log, "Logs")
        self.gridLayout_3.addWidget(self.queue_tabs, 2, 0, 1, 2)
        self.queue_tabs.setCurrentIndex(0)
        self._responsive_ready = True
        self._apply_responsive_layout(force=True)

    def _prepare_queue(self, keywords_list, default_count):
        self.queue_items = []
        for job in keywords_list:
            if isinstance(job, tuple):
                keyword, count = job
                target = count if count is not None else default_count
            else:
                keyword = job.strip()
                target = default_count
            keyword = str(keyword).strip()
            self.queue_items.append({
                "keyword": keyword,
                "target": int(target),
                "downloaded": 0,
                "status": "Pending" if keyword else "Skipped",
            })
        self._refresh_queue()
        self.queue_tabs.setCurrentIndex(0)

    def _refresh_queue(self):
        if not hasattr(self, "queue_table"):
            return
        items = self.queue_items
        total = len(items)
        pending = sum(item["status"] == "Pending" for item in items)
        running = sum(item["status"] == "Running" for item in items)
        completed = sum(item["status"] == "Completed" for item in items)
        partial = sum(item["status"] == "Partial" for item in items)
        failed = sum(item["status"] == "Failed" for item in items)
        stopped = sum(item["status"] == "Stopped" for item in items)
        target_total = sum(item["target"] for item in items)
        downloaded_total = sum(item["downloaded"] for item in items)
        remaining_total = sum(max(0, item["target"] - item["downloaded"]) for item in items)
        self.queue_summary.setText(
            f"Keywords: {total}   |   Pending: {pending}   |   Running: {running}   |   "
            f"Completed: {completed}   |   Partial: {partial}   |   Failed: {failed}   |   "
            f"Stopped: {stopped}\nImages: {downloaded_total:,} / {target_total:,} downloaded   |   "
            f"Remaining: {remaining_total:,}")

        self.queue_table.setRowCount(total)
        for row, item in enumerate(items):
            values = [row + 1, item["keyword"], item["target"], item["downloaded"],
                      max(0, item["target"] - item["downloaded"]), item["status"]]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                if column in (0, 2, 3, 4, 5):
                    cell.setTextAlignment(Qt.AlignCenter)
                self.queue_table.setItem(row, column, cell)

    def _finish_queue_item(self, index, stopped=False):
        if index < 0 or index >= len(self.queue_items):
            return
        item = self.queue_items[index]
        if stopped and item["downloaded"] < item["target"]:
            item["status"] = "Stopped"
        elif item["downloaded"] >= item["target"]:
            item["status"] = "Completed"
        elif item["downloaded"] > 0:
            item["status"] = "Partial"
        else:
            item["status"] = "Failed"
        self._refresh_queue()

    def update_file_mode_controls(self, enabled):
        for widget in (self.spinBox_max_number, self.spinBox_num_threads, self.label_5, self.label_6):
            widget.setDisabled(enabled)

    def save_output_folder(self):
        path = self.lineEdit_output.text().strip()
        if not path:
            return
        try:
            path = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
            os.makedirs(path, exist_ok=True)
            self.lineEdit_output.setText(path)
            self.output_settings.setValue("output_folder", path)
            self.output_settings.sync()
        except OSError as exc:
            QMessageBox.warning(self, "Output folder unavailable", str(exc))

    def select_output_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Set output directory", self.lineEdit_output.text())
        if path:
            self.lineEdit_output.setText(path)
            self.save_output_folder()

    def log(self, text):
        if text.strip(" \n") == "":
            return
        self.log_queue.append(text)

    def progress_log(self):
        # Keep each UI refresh bounded so a burst of worker messages cannot
        # freeze the window while the downloads are still running.
        for _ in range(min(len(self.log_queue), 200)):
            log_str = self.log_queue.popleft()
            if log_str.startswith("## Phase:"):
                self.statusBar().showMessage(log_str[len("## Phase:"):].strip())
            if log_str.startswith("## OK:"):
                self.progressBar_current.setValue(
                    self.progressBar_current.value() + 1)
                if self.current_queue_row is not None and self.current_queue_row < len(self.queue_items):
                    self.queue_items[self.current_queue_row]["downloaded"] += 1
                    self._refresh_queue()
            log_str = "[" + QTime.currentTime().toString() + "]  " + log_str
            self.plainTextEdit_log.appendPlainText(log_str)

    def reset_ui(self):
        self.progressBar_current.setFormat("")
        self.progressBar_current.reset()
        self.progressBar_total.setFormat("")
        self.progressBar_total.reset()
        self.label_time_elapsed.setText("00:00:00")
        self.plainTextEdit_log.clear()

    def update_elapsed_time(self):
        elapsed_total = self.elapsed_timer.elapsed() / 1000
        elapsed_hour = elapsed_total / 3600
        elapsed_minutes = (elapsed_total % 3600) / 60
        elapsed_secs = elapsed_total % 60
        str_elapsed_time = "%02d:%02d:%02d" % (
            elapsed_hour, elapsed_minutes, elapsed_secs)
        self.label_time_elapsed.setText(str_elapsed_time)

    def gen_config_from_ui(self):

        config = utils.AppConfig()

        """ Engine """
        if self.radioButton_google.isChecked():
            config.engine = "Google"
        elif self.radioButton_bing.isChecked():
            config.engine = "Bing"
        elif self.radioButton_baidu.isChecked():
            config.engine = "Baidu"

        """ Driver """
        if self.radioButton_chrome_headless.isChecked():
            config.driver = "chrome_headless"
        elif self.radioButton_chrome.isChecked():
            config.driver = "chrome"
        elif self.radioButton_api.isChecked():
            config.driver = "api"

        """ Output directory """
        config.output_dir = self.lineEdit_output.text()

        """ Switches """
        config.face_only = self.checkBox_face_only.isChecked()
        config.safe_mode = self.checkBox_safe_mode.isChecked()

        """ Numbers """
        config.max_number = self.spinBox_max_number.value()
        config.num_threads = self.spinBox_num_threads.value()

        """ Proxy """
        if self.checkBox_proxy.isChecked():
            if self.radioButton_http.isChecked():
                config.proxy_type = "http"
            elif self.radioButton_socks5.isChecked():
                config.proxy_type = "socks5"
            config.proxy = self.lineEdit_proxy.text()
        else:
            config.proxy_type = None
            config.proxy = None

        """ Keywords List """
        if self.checkBox_from_file.isChecked():
            str_path = self.lineEdit_path2file.text()
            keywords_list = utils.gen_keywords_list_from_file(str_path)
        else:
            str_keywords = self.lineEdit_keywords.text()
            keywords_list = utils.gen_keywords_list_from_str(str_keywords, ",")

        return config, keywords_list

    def start_download(self):
        if self.checkBox_from_file.isChecked() and self.lineEdit_path2file.text() == "" \
                or not self.checkBox_from_file.isChecked() and self.lineEdit_keywords.text() == "":
            print("Keywords is empty!")
            self.lineEdit_keywords.setFocus()
            return

        if self.lineEdit_output.text() == "":
            print("Output directory is empty!")
            self.lineEdit_output.setFocus()
            return

        try:
            output_path = os.path.abspath(os.path.expandvars(os.path.expanduser(self.lineEdit_output.text().strip())))
            os.makedirs(output_path, exist_ok=True)
            self.lineEdit_output.setText(output_path)
            self.output_settings.setValue("output_folder", output_path)
            self.output_settings.sync()
        except OSError as exc:
            QMessageBox.warning(self, "Output folder unavailable", str(exc))
            self.lineEdit_output.setFocus()
            return

        try:
            output_path = os.path.abspath(os.path.expandvars(os.path.expanduser(self.lineEdit_output.text().strip())))
            os.makedirs(output_path, exist_ok=True)
            self.lineEdit_output.setText(output_path)
            self.output_settings.setValue("output_folder", output_path)
            self.output_settings.sync()
        except OSError as exc:
            QMessageBox.warning(self, "Output folder unavailable", f"Could not create the selected output folder:\n{exc}")
            self.lineEdit_output.setFocus()
            return

        try:
            config, keywords_list = self.gen_config_from_ui()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Invalid keyword file", str(exc))
            return
        default_count = config.max_number
        self.state = "run"
        self.pushButton_start.setEnabled(False)
        self.pushButton_cancel.setEnabled(True)

        self.elapsed_timer.restart()
        self.update_timer.start()

        self.reset_ui()
        num_keywords = len(keywords_list)
        self._prepare_queue(keywords_list, default_count)

        self.progressBar_total.setMaximum(num_keywords)
        self.progressBar_total.setFormat("Keywords processed: %v/%m")
        self.progressBar_total.setValue(0)

        for index in range(num_keywords):
            if self.state != "run":
                break
            job = keywords_list[index]
            if isinstance(job, tuple):
                keywords, count = job
                config.max_number = count if count is not None else default_count
            else:
                keywords = job.strip()
                config.max_number = default_count
            if keywords == "":
                if index < len(self.queue_items):
                    self.queue_items[index]["status"] = "Skipped"
                    self._refresh_queue()
                continue

            self.current_queue_row = index
            self.queue_items[index]["status"] = "Running"
            self._refresh_queue()
            config.keywords = keywords
            str_paras = config.to_command_paras()
            if self.image_tools_page.auto.isChecked():
                str_paras += ' --finish-images' 

            print(str_paras)

            self.progressBar_current.setMaximum(config.max_number)
            self.progressBar_current.setValue(0)
            self.progressBar_current.setFormat(keywords + ", %p%, %v/%m")

            thread_download = Thread(target=image_downloader.main, args=[
                                     shlex.split(str_paras)])
            thread_download.start()

            while thread_download.is_alive():
                QTest.qWait(1000)
                if self.isHidden():
                    os._exit(0)

            self.progress_log()
            self._finish_queue_item(index, stopped=self.state != "run")
            self.current_queue_row = None
            self.progressBar_total.setValue(index + 1)

        if self.state == "run":
            self.state = "stop"
        self.pushButton_cancel.setEnabled(False)
        self.pushButton_start.setEnabled(True)
        self.update_timer.stop()
        downloaded = sum(item["downloaded"] for item in self.queue_items)
        requested = sum(item["target"] for item in self.queue_items)
        partial = any(item["status"] in ("Partial", "Failed", "Stopped", "Pending") for item in self.queue_items)
        message = f"Queue finished: {downloaded}/{requested} downloaded. " + ("Target incomplete; see Logs for the search stop reason." if partial else "Download target reached.")
        self.statusBar().showMessage(message)
        self.queue_summary.setText(self.queue_summary.text() + "\n" + message)
        if self.current_queue_row is None and self.progressBar_current.maximum() > 0:
            self.progressBar_current.setFormat("Downloaded: %v/%m — keyword finished")
        print(message)
        pass

    def closeEvent(self, event):
        worker = self.image_tools_page.worker
        if self.state == "run" or (worker and worker.isRunning()):
            QMessageBox.information(self, "Processing", "Wait for processing to finish before closing the app.")
            event.ignore()
        else:
            event.accept()

    def cancel_download(self):
        self.state = "stop"
        self.pushButton_cancel.setEnabled(False)

    pass
