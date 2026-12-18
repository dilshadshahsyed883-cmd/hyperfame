"""B-roll clips extractor workspace."""
from __future__ import annotations
from pathlib import Path
import threading
from PySide6.QtCore import QThread,Signal
from PySide6.QtWidgets import (QFileDialog,QFormLayout,QFrame,QHBoxLayout,QLabel,QLineEdit,
 QListWidget,QMessageBox,QProgressBar,QPushButton,QSpinBox,QTextEdit,QVBoxLayout,QWidget)
from hyperfame.modules.b_roll_extractor import extract_segment,keep_file,recycle_file
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.mov', '.webm', '.avi', '.m4v'}

class _Worker(QThread):
 done=Signal(str);failed=Signal(str)
 def __init__(self,kwargs,parent=None):
  super().__init__(parent);self.kwargs=kwargs;self.cancel_event=threading.Event()
 def run(self):
  try:self.done.emit(str(extract_segment(**self.kwargs,cancel_event=self.cancel_event)))
  except Exception as exc:self.failed.emit(str(exc))
 def cancel(self):self.cancel_event.set()

class BRollExtractorWorkspace(QWidget):
 def __init__(self,project_context,parent=None):
  super().__init__(parent);self.folder=None;self.worker=None;self.project_context=project_context
  root=QVBoxLayout(self);root.setContentsMargins(8,8,8,8)
  panel=QFrame();panel.setObjectName("Panel");form=QFormLayout(panel);form.setContentsMargins(16,14,16,14)
  self.folder_label=QLabel("No source folder selected")
  browse=QPushButton("Choose folder");browse.clicked.connect(self._choose_folder)
  row=QHBoxLayout();row.addWidget(self.folder_label,1);row.addWidget(browse);form.addRow("Source folder",row)
  self.scan=QPushButton("Scan videos");self.scan.clicked.connect(self._scan);form.addRow("",self.scan)
  self.files=QListWidget();self.files.setMinimumHeight(120);form.addRow("Video files",self.files)
  self.keyword=QLineEdit("B-roll");form.addRow("Clip name",self.keyword)
  self.start=QSpinBox();self.start.setRange(0,86400000);self.start.setSuffix(" ms");form.addRow("Start time",self.start)
  self.duration=QSpinBox();self.duration.setRange(250,3600000);self.duration.setValue(3000);self.duration.setSuffix(" ms");form.addRow("Duration",self.duration)
  self.project_context=parent.project_context if hasattr(parent,"project_context") else None
  self.output_dir=Path(self.project_context.root).resolve() if self.project_context and self.project_context.root else None
  self.output_label=QLabel(str(self.output_dir) if self.output_dir else "Open a project to set the output folder");self.output_label.setWordWrap(True)
  form.addRow("Save clips to project folder",self.output_label)
  if self.project_context:
   self.project_context.projectChanged.connect(self._project_changed);self.project_context.projectUpdated.connect(self._project_changed)
  self.extract=QPushButton("Extract selected segment");self.extract.setObjectName("PrimaryButton");self.extract.clicked.connect(self._extract)
  self.keep=QPushButton("Keep selected file");self.keep.clicked.connect(self._keep)
  self.recycle=QPushButton("Move selected to Recycle Bin");self.recycle.clicked.connect(self._recycle)
  row=QHBoxLayout();row.addWidget(self.extract);row.addWidget(self.keep);row.addWidget(self.recycle);form.addRow("",row)
  root.addWidget(panel);self.progress=QProgressBar();self.progress.setRange(0,0);self.progress.hide();root.addWidget(self.progress)
  self.status=QLabel("Choose a folder and scan videos.");self.status.setObjectName("Muted");root.addWidget(self.status)
  self.log=QTextEdit();self.log.setReadOnly(True);self.log.setMaximumHeight(100);root.addWidget(self.log)
  root.addStretch(1)
 def _project_changed(self,*_args):
  root=self.project_context.root
  self.output_dir=Path(root).expanduser().resolve() if root else None
  self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project to set the output folder")
  self.extract.setEnabled(bool(self.output_dir))

 def _choose_folder(self):
  folder=QFileDialog.getExistingDirectory(self,"Choose B-roll folder")
  if folder:self.folder=Path(folder);self.folder_label.setText(folder);self._scan()
 def _scan(self):
  if not self.folder:return
  self.files.clear()
  try:items=sorted((p for p in self.folder.iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() in VIDEO_EXTENSIONS),key=lambda p:p.name.casefold())
  except OSError as exc:QMessageBox.warning(self,"B-roll",str(exc));return
  for p in items:self.files.addItem(str(p))
  self.status.setText(f"{len(items)} videos found.")
 def _selected(self):
  item=self.files.currentItem()
  return Path(item.text()) if item else None
 def _extract(self):
  source=self._selected()
  if not self.output_dir:self.status.setText("Open a project first.");return
  if not source:self.status.setText("Select a video first.");return
  if self.worker and self.worker.isRunning():return
  self.progress.show();self.extract.setEnabled(False)
  self.worker=_Worker(dict(source=str(source),output_dir=str(self.output_dir),keyword=self.keyword.text(),
   start_ms=self.start.value(),duration_ms=self.duration.value()),self)
  self.worker.done.connect(self._done);self.worker.failed.connect(self._failed);self.worker.finished.connect(self._finished);self.worker.start()
 def _done(self,path):self.status.setText("B-roll clip extracted.");self.log.append(path)
 def _failed(self,message):self.status.setText("Extraction failed.");self.log.append(message)
 def _finished(self):self.progress.hide();self.extract.setEnabled(True)
 def _keep(self):
  source=self._selected()
  if not source:return
  try:
   target=keep_file(source);self.status.setText(f"Moved to Kept: {target.name}");self._scan()
  except Exception as exc:QMessageBox.warning(self,"Keep video",str(exc))
 def _recycle(self):
  source=self._selected()
  if not source:return
  answer=QMessageBox.question(self,"Recycle video",f"Move {source.name} to the system Recycle Bin?")
  if answer!=QMessageBox.StandardButton.Yes:return
  try:recycle_file(source);self.status.setText(f"Moved to Recycle Bin: {source.name}");self._scan()
  except Exception as exc:QMessageBox.warning(self,"Recycle video",str(exc))
