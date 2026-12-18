"""Local preview and range selection shared by preprocessing extractors."""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QDialogButtonBox)


def review_video(parent, path):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Review video")
    dialog.resize(760, 530)
    layout = QVBoxLayout(dialog)
    screen = QVideoWidget(dialog)
    layout.addWidget(screen, 1)
    player = QMediaPlayer(dialog)
    audio = QAudioOutput(dialog)
    player.setAudioOutput(audio)
    player.setVideoOutput(screen)
    seek = QSlider(Qt.Orientation.Horizontal)
    layout.addWidget(seek)
    status = QLabel("Loading video…")
    layout.addWidget(status)
    controls = QHBoxLayout()
    start, end = [None], [None]
    play = QPushButton("Play / pause")
    mark_start, mark_end = QPushButton("Mark start"), QPushButton("Mark end")
    for control in (play, mark_start, mark_end):
        controls.addWidget(control)
    layout.addLayout(controls)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
    layout.addWidget(buttons)

    def changed():
        valid = start[0] is not None and end[0] is not None and start[0] < end[0] <= player.duration()
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
        status.setText(f"Position {player.position()/1000:.3f}s · range {start[0]}–{end[0]} ms")
    def mark(target):
        target[0] = player.position()
        changed()
    player.durationChanged.connect(seek.setMaximum)
    player.positionChanged.connect(lambda position: (seek.setValue(position) if not seek.isSliderDown() else None, changed()))
    seek.sliderMoved.connect(player.setPosition)
    play.clicked.connect(lambda: player.pause() if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState else player.play())
    mark_start.clicked.connect(lambda: mark(start))
    mark_end.clicked.connect(lambda: mark(end))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    player.errorOccurred.connect(lambda *_: status.setText(player.errorString()))
    player.setSource(QUrl.fromLocalFile(str(path)))
    player.play()
    result = dialog.exec()
    player.stop()
    player.setSource(QUrl())
    return (start[0], end[0]) if result == QDialog.DialogCode.Accepted else None
