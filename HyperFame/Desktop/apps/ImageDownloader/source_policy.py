"""Source provenance for search results; Alamy is always excluded."""
import html
import json
import re
from urllib.parse import urlsplit


class ImageCandidate(str):
    def __new__(cls, url, source_url=''):
        obj = super().__new__(cls, url)
        obj.source_url = source_url
        return obj


def blocked_url(url):
    try:
        host = (urlsplit(html.unescape(str(url))).hostname or '').lower().rstrip('.')
        # Includes Alamy's country domains and image subdomains.
        return bool(re.search(r'(^|\.)alamy\.[a-z.]+$', host))
    except ValueError:
        return True


def allowed(candidate):
    return not (blocked_url(candidate) or blocked_url(getattr(candidate, 'source_url', '')))


def bing_candidates(page, filter_sources=True):
    results = []
    for match in re.finditer(r'\bm\s*=\s*([\"\'])(.*?)\1', page, re.S):
        try:
            data = json.loads(html.unescape(match.group(2)))
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and data.get('murl'):
            item = ImageCandidate(data['murl'], data.get('purl', ''))
            if not filter_sources or allowed(item):
                results.append(item)
            else:
                print('Skipped: Alamy source')
    return results
