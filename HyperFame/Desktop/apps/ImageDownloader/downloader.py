"""Download and validate images with bounded memory and concurrency."""
from __future__ import print_function

from source_policy import allowed, blocked_url
from urllib.parse import urljoin
from io import BytesIO
import hashlib
import os
import threading
import time
import concurrent.futures

import requests
from PIL import Image, UnidentifiedImageError

headers = {
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

# Keep resource use predictable on ordinary Windows PCs. The downloader may
# accept a higher requested value for compatibility, but it will never exceed
# this worker cap.
DEFAULT_DOWNLOAD_WORKERS = 4
MAX_DOWNLOAD_WORKERS = 4
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
VALIDATION_PREVIEW_SIZE = (512, 512)

FORMAT_EXTENSIONS = {
    "JPEG": "jpg",
    "PNG": "png",
    "BMP": "bmp",
    "WEBP": "webp",
}


class ImageQuality:
    def __init__(self, folder):
        self.lock = threading.Lock()
        self.hashes = set()
        self.saved_paths = []
        # Hash existing files in chunks instead of reading every image into
        # memory at once. This also keeps startup predictable for large folders.
        for entry in os.scandir(folder):
            if entry.is_file() and entry.name.lower().endswith(
                    (".jpg", ".jpeg", ".png", ".bmp", ".webp")):
                try:
                    digest = hashlib.sha256()
                    with open(entry.path, "rb") as source:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            digest.update(chunk)
                    self.hashes.add(digest.digest())
                except OSError:
                    pass

    def inspect(self, data):
        """Validate an image without decoding its full-size pixels into RAM."""
        if not data:
            return None, None, "empty image response"

        try:
            with Image.open(BytesIO(data)) as probe:
                image_format = (probe.format or "").upper()
                width, height = probe.size

                if image_format not in FORMAT_EXTENSIONS:
                    return None, None, f"unsupported image format: {image_format or 'unknown'}"
                if min(width, height) < 450 or max(width, height) < 800:
                    return None, None, f"resolution {width}x{height} below minimum"
                if width * height > MAX_IMAGE_PIXELS:
                    return None, None, f"image exceeds {MAX_IMAGE_PIXELS:,}-pixel safety limit"

                # verify() checks the file structure without retaining a
                # decoded full-resolution image.
                probe.verify()

            # Reopen and force a bounded preview decode. Pillow can use JPEG
            # draft decoding where supported; other formats are bounded by the
            # pixel limit above.
            with Image.open(BytesIO(data)) as image:
                image.thumbnail(VALIDATION_PREVIEW_SIZE)
                image.load()

            return hashlib.sha256(data).digest(), FORMAT_EXTENSIONS[image_format], None
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
            return None, None, f"unreadable image: {exc}"
        except Exception as exc:
            # A malformed image/plugin error should reject that candidate, not
            # terminate the whole download batch.
            return None, None, f"image validation failed: {exc}"


def fetch_allowed(url, **kwargs):
    for _ in range(11):
        if blocked_url(url):
            raise ValueError("Skipped: Alamy source (redirect)")
        response = requests.get(str(url), allow_redirects=False, **kwargs)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("Location")
        response.close()
        if not location:
            raise ValueError("Redirect has no Location")
        url = urljoin(str(url), location)
    raise ValueError("Too many redirects")


def download_image(image_url, dst_dir, file_name, timeout=20,
                   proxy_type=None, proxy=None, quality=None):
    if not allowed(image_url):
        print("Skipped: Alamy source")
        return False

    quality = quality if quality is not None else ImageQuality(dst_dir)
    proxies = None
    if proxy_type and proxy:
        proxies = {key: proxy_type + "://" + proxy for key in ("http", "https")}

    request_timeout = max(1, min(float(timeout or 10), 15))
    deadline = time.monotonic() + max(25, request_timeout * 3)

    for attempt in range(3):
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"## Skip: download time budget exhausted  {image_url}")
                return False

            timeout_pair = (min(request_timeout, remaining), min(request_timeout, remaining))
            with fetch_allowed(
                image_url, headers=headers, timeout=timeout_pair,
                proxies=proxies, stream=True
            ) as response:
                response.raise_for_status()

                content_length = response.headers.get("Content-Length")
                if content_length:
                    try:
                        if int(content_length) > MAX_IMAGE_BYTES:
                            print(f"## Skip: image exceeds {MAX_IMAGE_BYTES // (1024 * 1024)} MiB  {image_url}")
                            return False
                    except (TypeError, ValueError):
                        pass

                # Keep the response in chunks and enforce the byte limit before
                # extending the buffer. No unbounded response.content allocation.
                data = bytearray()
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    if time.monotonic() >= deadline:
                        print(f"## Skip: download time budget exhausted  {image_url}")
                        return False
                    if len(data) + len(chunk) > MAX_IMAGE_BYTES:
                        print(f"## Skip: image exceeds {MAX_IMAGE_BYTES // (1024 * 1024)} MiB  {image_url}")
                        return False
                    data.extend(chunk)

            digest, file_type, reason = quality.inspect(data)
            if reason:
                print(f"## Skip: {reason}  {image_url}")
                return False

            with quality.lock:
                if digest in quality.hashes:
                    print(f"## Skip: duplicate image  {image_url}")
                    return False
                quality.hashes.add(digest)

            # Exclusive creation prevents overwriting if another app instance
            # is writing to the same destination.
            suffix = 0
            while True:
                stem = file_name if suffix == 0 else f"{file_name}_{suffix}"
                path = os.path.join(dst_dir, f"{stem}.{file_type}")
                try:
                    output = open(path, "xb")
                    break
                except FileExistsError:
                    suffix += 1

            try:
                with output:
                    output.write(data)
            except Exception:
                try:
                    os.remove(path)
                finally:
                    with quality.lock:
                        quality.hashes.discard(digest)
                raise

            with quality.lock:
                quality.saved_paths.append(path)

            print(f"## OK:  {os.path.basename(path)}  {image_url}")
            return True

        except Exception as exc:
            if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
                if exc.response.status_code == 403:
                    print(f"## Skip: HTTP 403 Forbidden (no retry)  {image_url}")
                    return False
            if attempt == 2:
                print(f"## Fail:  {image_url}  {exc}")
            else:
                time.sleep(0.25 * (attempt + 1))

    return False


def download_images(image_urls, dst_dir, file_prefix="img", concurrency=DEFAULT_DOWNLOAD_WORKERS,
                    timeout=20, proxy_type=None, proxy=None, target=None, saved_paths=None):
    urls = list(dict.fromkeys(url for url in image_urls if url))
    target = len(urls) if target is None else max(0, target)
    os.makedirs(dst_dir, exist_ok=True)
    quality = ImageQuality(dst_dir)

    try:
        requested_workers = int(concurrency)
    except (TypeError, ValueError):
        requested_workers = DEFAULT_DOWNLOAD_WORKERS
    workers = min(MAX_DOWNLOAD_WORKERS, max(1, requested_workers))
    if requested_workers > MAX_DOWNLOAD_WORKERS:
        print(f"Download concurrency limited to {MAX_DOWNLOAD_WORKERS} workers for stability.")

    successes = attempted = 0
    # Submit only one bounded group at a time. The executor never accumulates
    # thousands of pending futures or image buffers.
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        while successes < target and attempted < len(urls):
            size = min(workers, target - successes, len(urls) - attempted)
            jobs = []
            for index in range(attempted, attempted + size):
                name = f"{file_prefix}_{index:04d}"
                jobs.append(executor.submit(
                    download_image, urls[index], dst_dir, name, timeout,
                    proxy_type, proxy, quality
                ))
            attempted += size

            for job in concurrent.futures.as_completed(jobs):
                try:
                    if job.result():
                        successes += 1
                except Exception as exc:
                    print(f"Download worker failed safely: {exc}")

    print(
        f"Download summary: {successes}/{target} successful; "
        f"{attempted-successes} failed attempts; {max(0, target-successes)} shortfall."
    )
    if saved_paths is not None:
        saved_paths.extend(quality.saved_paths)
    return successes
