"""Read and redact the bounded, rotating desktop diagnostics stream."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
import re

MAX_EVENTS = 3000
HEADER = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:,\d+)?) (DEBUG|INFO|WARNING|ERROR|CRITICAL) (\S+) \[pid=\d+\] (.*)$")
SECRETS = (
    (re.compile(r"(?im)(\b(?:set-cookie|cookie)\s*:\s*)[^\r\n]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[a-z0-9._~+/=-]+"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)(\b(?:[\w-]*api[-_ ]?key|[\w-]*access[-_ ]?token|[\w-]*auth[-_ ]?token|token|password|secret|authorization|cookie)\b[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(?:gsk_|sk-|ghp_|gho_|github_pat_)[a-z0-9_-]+"), "[REDACTED]"),
    (re.compile(r"(?i)([?&](?:key|sig|signature|token|code|credential)=)[^&#\s]+"), r"\1[REDACTED]"),
)


def redact(value: str) -> str:
    for pattern, replacement in SECRETS:
        value = pattern.sub(replacement, value)
    return value


class RedactingFormatter(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))


@dataclass(frozen=True)
class LogEvent:
    timestamp: str
    level: str
    source: str
    message: str

    def text(self):
        return f"{self.timestamp}  {self.level:<8}  {self.source}  {self.message}"


def log_files(folder: Path):
    return [folder / f"studio.log.{i}" for i in range(5, 0, -1)] + [folder / "studio.log"]


def log_signature(folder: Path):
    result = []
    for file in log_files(folder):
        try:
            info = file.stat()
            result.append((file.name, info.st_size, info.st_mtime_ns))
        except OSError:
            continue
    return tuple(result)


def read_events(folder: Path, limit: int = MAX_EVENTS):
    events = deque(maxlen=limit)
    for file in log_files(folder):
        try:
            with file.open(encoding="utf-8", errors="replace") as stream:
                current = None
                for line in stream:
                    line = redact(line.rstrip("\r\n"))
                    match = HEADER.match(line)
                    if match:
                        if current:
                            events.append(LogEvent(*current))
                        current = list(match.groups())
                    elif current:
                        current[3] += "\n" + line
                if current:
                    events.append(LogEvent(*current))
        except OSError:
            continue
    return list(events)


def _is_recent(timestamp: str, since: datetime):
    try:
        return datetime.fromisoformat(timestamp.replace(",", ".")) >= since
    except ValueError:
        return False


def filter_events(events, *, source="", level="", query="", since: datetime | None = None):
    query = query.casefold().strip()
    return [event for event in events
            if (not source or event.source == source)
            and (not level or event.level == level)
            and (not query or query in event.text().casefold())
            and (since is None or _is_recent(event.timestamp, since))]


def event(source, message, *args, level=logging.INFO):
    logging.getLogger(f"hyperfame.{source}").log(level, message, *args)
