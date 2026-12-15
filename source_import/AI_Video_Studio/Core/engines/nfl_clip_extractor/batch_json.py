"""Offline batch validation; reuse the extractor's existing per-source queue."""
import json
import re
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from .batch_time import parse_time, MAX_DURATION


def youtube_url(value):
    if not isinstance(value, str):
        raise ValueError('url must be a YouTube link')
    value = value.strip()
    p = urlparse(value)
    host = (p.hostname or '').lower()
    if p.scheme not in ('https', 'http') or p.username or p.password:
        raise ValueError('Use an http(s) YouTube video URL')
    if host in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
        if p.path == '/watch':
            video_id = parse_qs(p.query).get('v', [''])[0]
        elif re.fullmatch(r'/(shorts|live|embed)/[^/]+/?', p.path):
            video_id = p.path.rstrip('/').rsplit('/', 1)[-1]
        else:
            video_id = ''
    elif host in ('youtu.be', 'www.youtu.be'):
        video_id = p.path.strip('/')
    else:
        video_id = ''
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
        raise ValueError('Use a YouTube video link, not a playlist or channel')
    return 'https://www.youtube.com/watch?v=' + video_id


def timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError('Timestamp must be seconds or HH:MM:SS.mmm')
    return parse_time(str(value))


def load_batch(path):
    path = Path(path)
    if path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError('Batch JSON exceeds 2 MiB')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict) or type(data.get('version', 1)) is not int or data.get('version', 1) != 1:
        raise ValueError('Expected batch JSON with version 1')
    videos = data.get('videos')
    if not isinstance(videos, list) or not 1 <= len(videos) <= 100:
        raise ValueError('Expected videos list with 1–100 entries')
    result = []
    total = 0
    for index, video in enumerate(videos, 1):
        try:
            if not isinstance(video, dict):
                raise ValueError('Video entry must be an object')
            url = youtube_url(video.get('url'))
            segments = video.get('segments')
            if not isinstance(segments, list) or not 1 <= len(segments) <= 1000:
                raise ValueError('Expected 1–1000 segments')
            ranges = []
            for number, segment in enumerate(segments, 1):
                try:
                    if not isinstance(segment, dict):
                        raise ValueError('Segment must be an object')
                    a, b = timestamp(segment.get('start')), timestamp(segment.get('end'))
                    if not 0 <= a < b <= MAX_DURATION:
                        raise ValueError('Require 0 <= start < end <= 24 hours')
                    name = segment.get('name', '')
                    if not isinstance(name, str) or len(name) > 120:
                        raise ValueError('name must be text up to 120 characters')
                    ranges.append({'start_ms': a, 'end_ms': b, 'origin': 'batch', 'name': name})
                except ValueError as exc:
                    raise ValueError(f'Segment {number}: {exc}') from exc
            total += len(ranges)
            if total > 10000:
                raise ValueError('Batch exceeds 10,000 clips')
            result.append({'source': url, 'scene_index': index, 'scan': {
                'state': 'review', 'source_sha256': '0' * 64,
                'duration_ms': max(r['end_ms'] for r in ranges),
                'duration_source': 'batch_ranges', 'ranges': ranges}})
        except ValueError as exc:
            raise ValueError(f'Video {index}: {exc}') from exc
    return result
