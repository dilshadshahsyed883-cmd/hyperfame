"""Timestamp parser shared with the supplied NFL Clip Extractor batch contract."""
import re

MAX_DURATION = 86400000


def parse_time(value):
    value = value.strip()
    if not re.fullmatch(r'\d+(?::\d{1,2}){0,2}(?:\.\d{1,3})?', value):
        raise ValueError('Use seconds or HH:MM:SS.mmm')
    parts = value.split(':')
    whole, _, frac = parts[-1].partition('.')
    secs = int(whole)
    if len(parts) > 1:
        if secs >= 60 or (len(parts) == 3 and int(parts[1]) >= 60):
            raise ValueError('Minutes and seconds must be below 60 in HH:MM:SS')
        secs += int(parts[-2]) * 60
    if len(parts) == 3:
        secs += int(parts[0]) * 3600
    return secs * 1000 + int(frac.ljust(3, '0') or '0')
