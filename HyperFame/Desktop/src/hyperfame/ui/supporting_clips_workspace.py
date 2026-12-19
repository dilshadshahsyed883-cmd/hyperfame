"""Supporting Clips extraction workspace."""
from __future__ import annotations
from pathlib import Path
from hyperfame.core.diagnostic_logs import event as diagnostic_event
import threading
from PySide6.QtCore import QThread, Signal
from hyperfame.ui.preprocess_preview import review_video
from PySide6.QtWidgets import (QCheckBox,QComboBox,QFileDialog,QFormLayout,QFrame,QHBoxLayout,
 QLabel,QLineEdit,QMessageBox,QProgressBar,QPushButton,QSpinBox,QTextEdit,QVBoxLayout,QWidget)
from hyperfame.modules.supporting_clips_extractor import (
 build_local_manual_scan, extract_supporting_clips, load_scan_result, parse_timestamp, load_batch_json
)

class _Worker(QThread):
 progress=Signal(dict); done=Signal(dict); failed=Signal(str)
 def __init__(self,kwargs,parent=None):
  super().__init__(parent); self.kwargs=kwargs; self.cancel_event=threading.Event()
 def run(self):
  try:
   kwargs=dict(self.kwargs)
   batch=kwargs.pop("batch",None)
   if batch:
    results=[]
    for job in batch:
     if self.cancel_event.is_set():break
     results.append(extract_supporting_clips(**kwargs,**job,source_type="youtube",authorized_youtube=True,
       cancel_event=self.cancel_event,progress=self.progress.emit))
    self.done.emit(dict(status="cancelled" if self.cancel_event.is_set() else "completed" if all(r["status"]=="completed" for r in results) else "partial",
      completed=sum(r["completed"] for r in results),clips=[c for r in results for c in r["clips"]]))
   else:
    ranges=kwargs.pop("manual_ranges",None)
    if ranges is not None:
     self.progress.emit({"stage":"Probing and hashing source"})
     kwargs["scan"]=build_local_manual_scan(kwargs["source"],ranges,cancel_event=self.cancel_event)
    result=extract_supporting_clips(**kwargs,cancel_event=self.cancel_event,progress=self.progress.emit)
    self.done.emit(result)
  except InterruptedError:self.done.emit({"status":"cancelled","completed":0})
  except Exception as exc:self.failed.emit(str(exc))
 def cancel(self):self.cancel_event.set()

class SupportingClipsWorkspace(QWidget):
 def __init__(self,project_context,parent=None):
  super().__init__(parent); self.project_context=project_context; self.worker=None; self.source=None; self.output_dir=Path(project_context.root).resolve() if project_context.root else None
  root=QVBoxLayout(self); root.setContentsMargins(8,8,8,8)
  panel=QFrame();panel.setObjectName("Panel");form=QFormLayout(panel);form.setContentsMargins(16,14,16,14)
  self.source_label=QLabel("No source selected");self.source_label.setWordWrap(True)
  choose=QPushButton("Choose video");choose.clicked.connect(self._choose_source)
  row=QHBoxLayout();row.addWidget(self.source_label,1);row.addWidget(choose);preview=QPushButton("Preview");preview.clicked.connect(self._review_video);row.addWidget(preview);form.addRow("Source video",row)
  self.scan_path=QLineEdit();self.scan_path.setPlaceholderText("Optional reviewed GPU scan JSON")
  scan_btn=QPushButton("Browse");scan_btn.clicked.connect(self._choose_scan)
  row=QHBoxLayout();row.addWidget(self.scan_path,1);row.addWidget(scan_btn);form.addRow("GPU scan JSON",row)
  form.setRowVisible(row,False)
  self.ranges=QTextEdit();self.ranges.setPlaceholderText("Manual ranges, one per line: 00:00:12.000,00:00:18.000")
  self.ranges.setMaximumHeight(90);form.addRow("Manual ranges",self.ranges)
  form.setRowVisible(self.ranges,False)
  self.batch_path=QLineEdit();self.batch_path.setPlaceholderText("Optional authorized YouTube batch JSON");batch_btn=QPushButton("Browse");batch_btn.clicked.connect(self._choose_batch);row=QHBoxLayout();row.addWidget(self.batch_path,1);row.addWidget(batch_btn);form.addRow("Batch JSON",row)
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
  self.status=QLabel("Ready · choose a video and mark ranges in Preview, or import Batch JSON");self.status.setObjectName("Muted");root.addWidget(self.status)
  self.log=QTextEdit();self.log.setReadOnly(True);root.addWidget(self.log,1)
  self.project_context.projectChanged.connect(self._project_changed);self.project_context.projectUpdated.connect(self._project_changed);self._project_changed()
 def _project_changed(self,*_args):
  root=self.project_context.root;self.output_dir=Path(root).expanduser().resolve() if root else None
  self.output_label.setText(str(self.output_dir) if self.output_dir else "Open a project to set the output folder");self.start.setEnabled(bool(self.output_dir) and not (self.worker and self.worker.isRunning()))
 def _review_video(self):
  if self.source:
   result=review_video(self,self.source)
   if result:
    self.scan_path.clear();self.batch_path.clear()
    self.ranges.append(f"{result[0]/1000:.3f},{result[1]/1000:.3f}")
    self.status.setText(f"{len(self.ranges.toPlainText().splitlines())} marked range(s) ready")
 def _choose_source(self):
  path,_=QFileDialog.getOpenFileName(self,"Choose source video","","Video files (*.mp4 *.mkv *.mov *.webm *.avi *.m4v *.ts)")
  if path:
   if path!=self.source:self.scan_path.clear();self.ranges.clear()
   self.source=path;self.source_label.setText(path);self.batch_path.clear()
   self.status.setText("Open Preview to mark clip ranges.")
 def _choose_scan(self):
  path,_=QFileDialog.getOpenFileName(self,"Choose GPU scan JSON","","JSON files (*.json)")
  if path:self.scan_path.setText(path)
 def _choose_batch(self):
  path,_=QFileDialog.getOpenFileName(self,"Choose batch JSON","","JSON files (*.json)")
  if path:self.batch_path.setText(path)
 def _start(self):
  if self.worker and self.worker.isRunning():return
  if not self.output_dir:self.status.setText("Open a project first.");return
  batch_path=self.batch_path.text().strip()
  if not self.source and not batch_path:self.status.setText("Choose a source video or batch JSON first.");return
  try:
   scan_path=self.scan_path.text().strip()
   pairs=None;scan=None
   if batch_path:
    if QMessageBox.question(self,"Authorized media","Extract only videos you own or have permission to use. Continue?")!=QMessageBox.StandardButton.Yes:return
    batch=load_batch_json(batch_path)
   elif scan_path:scan=load_scan_result(scan_path)
   else:
    pairs=[]
    if not self.ranges.toPlainText().strip():raise ValueError("Open Preview and mark at least one clip range, or import Batch JSON.")
    for line in self.ranges.toPlainText().splitlines():
     if not line.strip():continue
     parts=[x.strip() for x in line.split(",")]
     if len(parts)!=2:raise ValueError("Each manual range must be start,end.")
     pairs.append((parse_timestamp(parts[0]),parse_timestamp(parts[1])))
    scan=None
   kwargs=dict(source=self.source,scan=scan,output_dir=str(self.output_dir),
    source_type="local",
    project_name=self.output_dir.name,scene_index=self.scene.value(),parallel=self.parallel.value(),
    cut_mode="fast" if self.cut.currentIndex()==1 else "accurate",
    encoder_preference="cpu" if self.encoder.currentIndex()==1 else "auto",include_audio=self.audio.isChecked())
   if batch_path:
    for key in ("source","scan","source_type","scene_index"):kwargs.pop(key)
    kwargs["batch"]=batch
   elif pairs is not None:kwargs["manual_ranges"]=pairs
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
  diagnostic_event("preprocess.supporting-clips", "Extraction output report: %s", result.get("report_path", ""))
  self.log.append(f"Output report: {result.get('report_path','')}")
  for clip in result.get("clips",[]):self.log.append(f"{clip['name']}: {clip['status']} {clip.get('error','')}")
 def _failed(self,message):
  diagnostic_event("preprocess.supporting-clips","%s",message,level=40)
  self.status.setText("Extraction failed.");self.log.append(message)
 def _finished(self):
  self.start.setEnabled(bool(self.output_dir));self.cancel.setEnabled(False)
  if self.worker:self.worker.deleteLater()
  self.worker=None
 def _cancel(self):
  if self.worker and self.worker.isRunning():self.worker.cancel();self.status.setText("Cancelling…")
 def closeEvent(self,event):
  if self.worker and self.worker.isRunning():self.worker.cancel();event.ignore();return
  super().closeEvent(event)
