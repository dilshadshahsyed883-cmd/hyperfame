"""Small, bounded perceptual fingerprints for near-duplicate image review."""
from __future__ import annotations

from PIL import Image, ImageOps, ImageStat


def fingerprint(source):
    """Return a 64-bit difference hash, mean RGB, and aspect ratio bucket.

    A second colour and aspect test helps avoid matching unrelated flat images.
    The heuristic is advisory; it must never delete original assets.
    """
    with Image.open(source) as raw:
        image = ImageOps.exif_transpose(raw)
        width, height = image.size
        if not width or not height or width * height > 50_000_000:
            raise ValueError("Unsupported image dimensions")
        image.thumbnail((128, 128))
        rgb = image.convert("RGB")
        mean = tuple(round(x) for x in ImageStat.Stat(rgb).mean)
        gray = rgb.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        pixels = list(gray.getdata())
        bits = 0
        for y in range(8):
            for x in range(8):
                bits = (bits << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
        return bits, mean, width / height


def similar(left, right, *, distance=5):
    a, ca, ra = left
    b, cb, rb = right
    return ((a ^ b).bit_count() <= distance and
            max(abs(x - y) for x, y in zip(ca, cb)) <= 20 and
            abs(ra / rb - 1) <= .08)


class SimilarityIndex:
    """Exact candidate lookup by hash bands, with bounded near-match checks."""

    def __init__(self):
        self._bands = {}
        self._values = {}

    @staticmethod
    def _keys(value):
        # Six disjoint bands: <=5 differing bits implies at least one exact band.
        return [(i, (value[0] >> (i * 11)) & 0x7ff) for i in range(6)]

    def add(self, key, value):
        self._values[key] = value
        for band in self._keys(value):
            self._bands.setdefault(band, set()).add(key)

    def remove(self,key):
        value=self._values.pop(key,None)
        if value is not None:
            for band in self._keys(value):
                self._bands[band].discard(key)

    def matches(self, value, *, limit=20):
        candidates = set()
        for band in self._keys(value):
            candidates.update(self._bands.get(band, ()))
        return [key for key in sorted(candidates)
                if similar(self._values[key], value)][:limit]
