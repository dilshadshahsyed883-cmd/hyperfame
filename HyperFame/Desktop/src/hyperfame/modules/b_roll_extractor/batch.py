"""General Media batch preparation and queue adapter for the shared clip engine."""
from __future__ import annotations

import json
import os
import random
import re
import tempfile
import threading
import uuid
from pathlib import Path

from hyperfame.modules.ai_video_studio.engines.nfl_clip_extractor import engine
from hyperfame.modules.ai_video_studio.engines.nfl_clip_extractor.batch_json import load_batch, youtube_url
from .engine import _publish, sanitize_keyword

CACHE = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "HyperFame" / "b_roll_cache"


def parse_sources(links, keywords=""):
    """Accept separate keyword rows, inline pairs, or a mix of both."""
    lines = [(number, line.strip()) for number, line in enumerate(links.splitlines(), 1)
             if line.strip()]
    if not 1 <= len(lines) <= 100:
        raise ValueError("Enter 1–100 YouTube video links.")

    parsed = []
    seen = set()
    for number, line in lines:
        raw_url, sep, inline = line.partition("|")
        try:
            url = youtube_url(raw_url.strip())
        except ValueError as exc:
            raise ValueError(f"URL line {number}: {exc}") from exc
        if url in seen:
            raise ValueError(f"Duplicate source on URL line {number}.")
        seen.add(url)
        parsed.append((number, url, inline.strip() if sep else ""))

    key_lines = [line.strip() for line in keywords.splitlines()]
    nonempty = [key for key in key_lines if key]
    missing = [i for i, (_, _, inline) in enumerate(parsed) if not inline]
    separate = [""] * len(parsed)
    if nonempty:
        if len(key_lines) == len(parsed):
            # Explicit positional mapping, including blank rows for inline keywords.
            separate = key_lines
        elif len(nonempty) == len(missing):
            # Compact mixed input: one separate keyword for each URL without an inline keyword.
            for index, key in zip(missing, nonempty):
                separate[index] = key
        else:
            raise ValueError("Enter one keyword per URL, or only for URLs without an inline keyword.")

    rows = []
    for (number, url, inline), keyword in zip(parsed, separate):
        if inline and keyword and inline != keyword:
            raise ValueError(f"Conflicting keywords on URL line {number}; use one keyword source.")
        name = inline or keyword
        if not name:
            raise ValueError(f"Missing keyword on URL line {number}.")
        rows.append((url, sanitize_keyword(name)[:100]))
    return rows


def build_batch(rows, total, low, high, rng=None):
    if not 2 <= low <= high <= 6 or not 1 <= total <= 10000:
        raise ValueError("Use 2–6 seconds and 1–10,000 clips.")
    if not rows or total < len(rows):
        raise ValueError("Request at least one clip per usable source.")
    caps = [min(1000, d // low) for _, _, d in rows]
    if min(caps) < 1 or sum(caps) < total:
        raise ValueError("Not enough usable source duration for the requested number of clips.")
    counts = [1] * len(rows)
    for _ in range(total - len(rows)):
        i = min((i for i in range(len(rows)) if counts[i] < caps[i]), key=lambda i: (counts[i], i))
        counts[i] += 1
    rng = rng or random.Random()
    videos = []
    numbering = {}
    for (url, keyword, duration), count in zip(rows, counts):
        segments = []
        for i in range(count):
            a, b = duration*i//count, duration*(i+1)//count
            length = rng.randint(low, min(high, b-a))
            start = rng.randint(a, b-length)
            numbering[keyword] = numbering.get(keyword, 0) + 1
            segments.append({"name": f"{keyword} {numbering[keyword]}", "start": start, "end": start+length})
        videos.append({"url": url, "segments": segments})
    return {"version": 1, "videos": videos}


def prepare_batch(job, rows, total, low, high, progress=lambda event: None):
    usable, failures = [], []
    for i, (url, keyword) in enumerate(rows, 1):
        job.check()
        try:
            data, _ = engine.youtube_metadata(job, url)
            duration = min(86400, int(data.get("duration") or 0))
            if duration < low or data.get("is_live"):
                raise ValueError("No usable finite video duration.")
            usable.append((url, keyword, duration))
        except Exception as exc:
            job.check()
            failures.append({"source": url, "keyword": keyword, "error": str(exc)})
        progress({"stage": "Metadata", "done": i, "total": len(rows)})
    return usable, failures


class BatchRunner:
    """One source at a time, optional parallel clips within a source."""
    def __init__(self, log=lambda message: None, progress=lambda event: None):
        self.log, self.progress = log, progress
        self.job = engine.Job(log, progress)
        self.paused = threading.Event()

    def cancel(self):
        self.job.stop()

    def pause(self, value):
        if value:
            self.paused.set()
        else:
            self.paused.clear()

    def _wait(self):
        while self.paused.is_set():
            self.job.check()
            self.job.cancel.wait(.15)
        self.job.check()

    def run(self, jobs, output, *, failures=(), cut_mode="fast", include_audio=False,
            parallel=1, retries=2, max_height=1080, cache=True, encoder="auto"):
        output = Path(output).resolve()
        output.mkdir(parents=True, exist_ok=True)
        report = {"sources": [], "source_failures": list(failures), "status": "failed",
                  "requested": sum(len(j["scan"]["ranges"]) for j in jobs), "completed": 0}
        report_path = output / f"broll_batch_{uuid.uuid4().hex[:12]}.json"
        resolved = 0
        try:
            for i, item in enumerate(jobs, 1):
                self._wait()
                scan = item["scan"]
                count = len(scan["ranges"])
                source_done = 0
                def relay(event):
                    nonlocal source_done
                    source_done = max(source_done, event.get("done", 0))
                    self.progress(dict(event, source=i, sources=len(jobs),
                                       batch_done=resolved+source_done,
                                       batch_total=report["requested"]))
                self.job.progress = relay
                self.log(f"Source {i}/{len(jobs)}: {item['source']}")
                try:
                    # Staging avoids changing Studio's scene-ID naming contract, and
                    # keeps unfinished media out of the active project's inventory.
                    with tempfile.TemporaryDirectory(prefix=".broll-", dir=output) as tmp:
                        tmp = Path(tmp)
                        scan_path = tmp / "scan.json"
                        scan_path.write_text(json.dumps(scan), encoding="utf-8")
                        result, folder = engine.extract(
                            self.job, item["source"], scan_path, tmp,
                            mode=item.get("mode", "youtube"), parallel=parallel,
                            cache_dir=CACHE if cache else None, retries=retries,
                            cut_mode=cut_mode, include_audio=include_audio,
                            max_height=max_height, encoder_preference=encoder,
                            scene_index=i)
                        for clip in result.get("clips", []):
                            if clip["status"] != "completed":
                                continue
                            label = clip.get("label") or "B-roll"
                            keyword = re.sub(r"\s+\d+$", "", label).strip() or "B-roll"
                            try:
                                published = _publish(folder / clip["name"], output, keyword, ".mp4")
                                clip["name"] = published.name
                                report["completed"] += 1
                            except Exception as exc:
                                clip.update(status="failed", error=str(exc))
                        result["completed"] = sum(c["status"] == "completed" for c in result.get("clips", []))
                        if result["status"] != "cancelled":
                            result["status"] = ("completed" if result["completed"] == count else
                                                "partial" if result["completed"] else "failed")
                        report["sources"].append(dict(result, source=item["source"]))
                except Exception as exc:
                    report["sources"].append({"source": item["source"], "status": "failed", "error": str(exc)})
                    self.log(str(exc))
                resolved += count
                self.progress({"stage": "Queue", "batch_done": resolved, "batch_total": report["requested"]})
                self.job.check()
            report["status"] = ("completed" if report["requested"] > 0 and report["completed"] == report["requested"] and not failures
                                else "partial" if report["completed"] else "failed")
        except InterruptedError:
            report["status"] = "cancelled"
        finally:
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report, report_path


def local_job(job, source, keyword, start, duration):
    source = Path(source)
    if source.is_symlink() or not source.is_file():
        raise ValueError("Select a regular video file.")
    source = source.resolve(strict=True)
    info = engine.probe(job, source)
    if start < 0 or duration <= 0 or start+duration > info["duration_ms"]:
        raise ValueError("Selected segment extends outside the video duration.")
    return {"source": str(source), "mode": "local", "scan": {
        "state": "review", "source_sha256": engine.sha256(job, source),
        "duration_ms": info["duration_ms"], "ranges": [
            {"start_ms": start, "end_ms": start+duration, "name": keyword+" 1", "origin": "manual"}]}}
