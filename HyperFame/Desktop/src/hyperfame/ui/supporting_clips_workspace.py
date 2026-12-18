"""Supporting Clips extraction workspace."""
from __future__ import annotations
from pathlib import Path
import threading
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFileDialog,QFormLayout,QFrame,QHBoxLayout,
 QLabel,QLineEdit,QMessageBox,QProgressBar,QPushButton,QSpinBox,QTextEdit,QVBoxLayout,QWidget)
from hyperfame.modules.supporting_clips_extractor import (
 build_local_manual_scan, extract_supporting_clips, load_scan_result, parse_timestamp
)

class _Worker(QThread):
 progress=Signal(dict); done=Signal(dict); failed=Signal(str)
 def __init__(self,kwargs,parent=None):
  super().__init__(parent); self.kwargs=kwargs; self.cancel_event=threading.Event()
 def run(self):
  try:
   result=extract_supporting_clips(**self.kwargs,cancel_event=self.cancel_event,progress=self.progress.emit)
   self.done.emit(result)
  except Exception as exc:self.failed.emit(str(exc))
 def cancel(self):self.cancel_event.set()

class SupportingClipsWorkspace(QWidget):
 def __init__(self,project_context,parent=None):
  super().__init__(parent); self.project_context=project_context; self.worker=None; self.source=None; self.output_dir=Path(project_context.root).resolve() if project_context.root else None
  root=QVBoxLayout(self); root.setContentsMargins(8,8,8,8)
  panel=QFrame();panel.setObjectName("Panel");form=QFormLayout(panel);form.setContentsMargins(16,14,16,14)
  self.source_label=QLabel("No source selected");self.source_label.setWordWrap(True)
  choose=QPushButton("Choose video");choose.clicked.connect(self._choose_source)
  row=QHBoxLayout();row.addWidget(self.source_label,1);row.addWidget(choose);form.addRow("Source video",row)
  self.scan_path=QLineEdit();self.scan_path.setPlaceholderText("Optional reviewed GPU scan JSON")
  scan_btn=QPushButton("Browse");scan_btn.clicked.connect(self._choose_scan)
  row=QHBoxLayout();row.addWidget(self.scan_path,1);row.addWidget(scan_btn);form.addRow("GPU scan JSON",row)
  self.ranges=QTextEdit();self.ranges.setPlaceholderText("Manual ranges, one per line: 00:00:12.000,00:00:18.000")
  self.ranges.setMaximumHeight(90);form.addRow("Manual ranges",self.ranges)
  self.output_label=QLabel(str(self.output_dir) if self.output_dir else "Open a project to set the output folder");self.output_label.setWordWrap(True)
  form.addRow("Save clips to project folder",self.output_label)
  self.scene=QSpinBox();self.scene.setRange(1,9999);self.scene.setValue(1);form.addRow("Scene number",self.scene)
  self.cut=QComboBox();self.cut.addItems(["Accurate cut (re-encode)","Fast cut (stream copy)"]);form.addRow("Cut mode",self.cut)
  self.encoder=QComboBox();self.encoder.addItems(["Auto · NVENC with CPU fallback","CPU · H.264"]);form.addRow("Encoder",self.encoder)
  self.parallel=QSpinBox();self.parallel.setRange(1,6);self.parallel.setValue(2);form.addRow("Parallel clips",self.parallel)
  self.audio=QCheckBox("Include audio");self.audio.setChecked(True);form.addRow("",self.audio)
  self.start=QPushButton("Extract supporting clips");self.start.setObjectName("PrimaryButton");self.start.clicked.connect(self._start)
  self.cancel=QPushButton("Cancel");self.cancel.setEnabled(False);self.cancel.clicked.connect(self._cancel)
  row=QHBoxLayout();row.addWidget(self.start);row.addWidget(self.cancel);row.addStretch(1);form.addRow("",row)
  root.addWidget(panel);self.progress=QProgressBar();root.addWidget(self.progress)
  self.status=QLabel("Ready · GPU scan JSON or manual timestamps");self.status.setObjectName("Muted");root.addWidget(self.status)
  self.log=QTextEdit();self.log.setReadOnly(True);root.addWidget(self.log,1)
  self.project_context.projectChanged.connect(self._project_changed);self.project_context.projectUpdated.connect(self._project_changed);self._project_changed()
 def _project_changed(self,*_args):
  root=self.project_context.root;self.output_dir=Path(root).expanduser().resolve() if root else None
  self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project to set the output folder");self.start.setEnabled(bool(self.output_dir))
 def _choose_source(self):
  path,_=QFileDialog.getOpenFileName(self,"Choose source video","","Video files (*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.ts)")
  if path:self.source=path;self.source_label.setText(path)
 def _choose_scan(self):
  path,_=QFileDialog.getOpenFileName(self,"Choose GPU scan JSON","","JSON files (*.json)")
  if path:self.scan_path.setText(path)
 def _start(self):
  if self.worker and self.worker.isRunning():return
  if not self.output_dir:self.status.setText("Open a project first.");return
  if not self.source:self.status.setText("Choose a source video first.");return
  try:
   scan_path=self.scan_path.text().strip()
   if scan_path:scan=load_scan_result(scan_path)
   else:
    pairs=[]
    for line in self.ranges.toPlainText().splitlines():
     if not line.strip():continue
     parts=[x.strip() for x in line.split(",")]
     if len(parts)!=2:raise ValueError("Each manual range must be start,end.")
     pairs.append((parse_timestamp(parts[0]),parse_timestamp(parts[1])))
    scan=build_local_manual_scan(self.source,pairs)
   kwargs=dict(source=self.source,scan=scan,output_dir=str(self.output_dir),
    source_type="local",
    project_name=self.output_dir.name,scene_index=self.scene.value(),parallel=self.parallel.value(),
    cut_mode="fast" if self.cut.currentIndex()==1 else "accurate",
    encoder_preference="cpu" if self.encoder.currentIndex()==1 else "auto",include_audio=self.audio.isChecked())
  except Exception as exc:QMessageBox.warning(self,"Supporting Clips",str(exc));return
  self.log.clear();self.progress.setValue(0);self.status.setText("Preparing extraction…")
  self.start.setEnabled(False);self.cancel.setEnabled(True)
  self.worker=_Worker(kwargs,self);self.worker.progress.connect(self._on_progress)
  self.worker.done.connect(self._done);self.worker.failed.connect(self._failed);self.worker.finished.connect(self._finished);self.worker.start()
 def _on_progress(self,event):
  total=event.get("total",0);done=event.get("done",0)
  if total:self.progress.setValue(int(done*100/total))
  self.status.setText(str(event.get("stage","Working")).title())
  if event.get("clip"):self.log.append(f"{event.get('clip')} · {event.get('clip_status','processing')}")
 def _done(self,result):
  self.progress.setValue(100 if result.get("status")=="completed" else self.progress.value())
  self.status.setText(f"{result.get('status','finished').title()} · {result.get('completed',0)} clips created")
  self.log.append(f"Output report: {result.get('report_path','')}")
  for clip in result.get("clips",[]):self.log.append(f"{clip['name']}: {clip['status']} {clip.get('error','')}")
 def _failed(self,message):self.status.setText("Extraction failed.");self.log.append(message)
 def _finished(self):self.start.setEnabled(True);self.cancel.setEnabled(False)
 def _cancel(self):
  if self.worker and self.worker.isRunning():self.worker.cancel();self.status.setText("Cancelling…")
 def closeEvent(self,event):
  if self.worker and self.worker.isRunning():self.worker.cancel();self.worker.wait(3000)
  super().closeEvent(event)
