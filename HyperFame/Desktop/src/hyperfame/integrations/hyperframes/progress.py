"""Read the official HyperFrames CLI's live machine progress stream."""
from __future__ import annotations

import json
import math
import re
import time


_STAGE_LABELS = {
    "compile": "Compiling", "extract_video": "Extracting video",
    "process_audio": "Processing audio", "start_browsers": "Starting browsers",
    "capture": "Capturing frames", "encode": "Encoding", "assemble": "Assembling",
}


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


class RenderProgress:
    """Track per-stage frame counters and wall time; never confuse output FPS with throughput."""

    def __init__(self, duration: float, output_fps: float, *, now: float | None = None):
        self.duration = max(0.0, float(duration))
        self.output_fps = float(output_fps)
        self.started = time.monotonic() if now is None else now
        self.percent = 0.0
        self.stage = ""
        self.frame = None
        self.frame_total = None
        self._frame_origin = None
        self._fps = None
        self._seen_machine = False
        self._buffers = {}

    def feed(self, chunk: str, channel: str = "stdout", *, now: float | None = None):
        now = time.monotonic() if now is None else now
        lines = re.split(r"[\r\n]", self._buffers.get(channel, "") + chunk)
        self._buffers[channel] = lines.pop()[-16000:]
        for line in lines:
            self._line(line, now)

    def flush(self, *, now: float | None = None):
        now = time.monotonic() if now is None else now
        for line in self._buffers.values():
            self._line(line, now)
        self._buffers.clear()

    def _line(self, line: str, now: float):
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line).strip()
        if line.startswith("@hf-progress "):
            try:
                event = json.loads(line[len("@hf-progress "):])
            except (ValueError, TypeError):
                return
            if not isinstance(event, dict):
                return
            stage = event.get("code")
            if not isinstance(stage, str) or stage not in _STAGE_LABELS:
                return
            self._seen_machine = True
            self._update(stage, event.get("pct"), event.get("done"), event.get("total"), now)
            return
        if self._seen_machine:
            return
        # Older CLI releases only printed a progress bar with a human stage label.
        match = re.match(r"^[█░]+\s+(\d{1,3})%\s*(.*)$", line)
        if not match:
            return
        label = match.group(2)
        frames = re.search(r"(capturing|encoding)\s+frames?\s+(\d+)\s*/\s*(\d+)", label, re.I)
        if frames:
            stage = "capture" if frames.group(1).lower() == "capturing" else "encode"
            self._update(stage, match.group(1), frames.group(2), frames.group(3), now)
        else:
            self._update("", match.group(1), None, None, now)

    def _update(self, stage, percent, done, total, now):
        pct = _number(percent)
        if pct is not None:
            # The CLI may emit 100 before output validation and insertion finish.
            self.percent = max(self.percent, min(99.0, max(0.0, pct)))
        if stage != self.stage:
            self.stage = stage
            self.frame = None
            self._frame_origin = None
            self._fps = None
        if stage not in {"capture", "encode"}:
            return
        completed, count = _number(done), _number(total)
        if completed is None or count is None or count <= 0 or completed < 0:
            return
        completed = min(count, completed)
        self.frame_total = max(int(count), 1)
        if self._frame_origin is None or (self.frame is not None and completed < self.frame):
            self._frame_origin = (completed, now)
            self._fps = None
        else:
            initial_frame, began = self._frame_origin
            elapsed = now - began
            if elapsed >= 0.2 and completed > initial_frame:
                self._fps = (completed - initial_frame) / elapsed
        self.frame = int(completed)

    def metrics(self, *, now: float | None = None, completed: bool = False, terminal: bool = False):
        now = time.monotonic() if now is None else now
        elapsed = max(0.0, now - self.started)
        if completed:
            total = self.frame_total or max(1, round(self.duration * self.output_fps))
            fps = total / elapsed if elapsed > 0 else None
            speed = self.duration / elapsed if elapsed > 0 else None
            return {
                "progress": 100.0, "frame": total, "fps": fps,
                "speed": f"{speed:.2f}x" if speed is not None else "",
                "elapsed_seconds": elapsed, "remaining_seconds": 0.0,
            }
        fps = self._fps
        speed = fps / self.output_fps if fps is not None and self.output_fps > 0 else None
        # Percent is weighted by the CLI's stage estimates. Treat ETA as a rough
        # whole-job estimate, rather than falsely claiming a known finish time.
        remaining = None
        if not terminal and elapsed >= 3 and self.percent >= 5:
            remaining = max(1.0, elapsed * (100.0 - self.percent) / self.percent)
        return {
            "progress": self.percent, "frame": self.frame, "fps": fps,
            "speed": f"{speed:.2f}x" if speed is not None else "",
            "elapsed_seconds": elapsed, "remaining_seconds": remaining,
        }

    @property
    def message(self):
        return _STAGE_LABELS.get(self.stage, "Preparing segment")
