import sys
import tempfile
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch, MagicMock
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import crawler
import downloader


def image_bytes(color):
    buffer = BytesIO()
    Image.new("RGB", (800, 450), color).save(buffer, "PNG")
    return buffer.getvalue()


def response(data):
    result = MagicMock()
    result.status_code = 200
    result.headers = {}
    result.__enter__.return_value = result
    result.iter_content.return_value = [data]
    return result


class DownloadTests(unittest.TestCase):
    def test_refill_and_shared_deduplication(self):
        with tempfile.TemporaryDirectory() as folder:
            quality = downloader.ImageQuality(folder)
            log = lambda _: None
            results, saved = [], []
            with patch.object(downloader, 'fetch_allowed',
                              side_effect=[response(image_bytes('red')),
                                           response(image_bytes('red')),
                                           response(image_bytes('blue'))]):
                count = downloader.download_images(['https://example.org/a'], folder,
                          target=1, quality=quality, saved_paths=saved,
                          on_result=results.append, log=log)
                self.assertEqual(count, 1)
                count = downloader.download_images(['https://example.org/b', 'https://example.org/c'],
                          folder, target=1, quality=quality, saved_paths=saved,
                          on_result=results.append, log=log)
                self.assertEqual(count, 1)
            self.assertEqual(results, [True, False, True])
            self.assertEqual(len(set(saved)), 2)
            self.assertEqual(len(list(Path(folder).iterdir())), 2)

    def test_cancel_before_more_requests(self):
        with tempfile.TemporaryDirectory() as folder:
            stop = threading.Event()
            with patch.object(downloader, 'fetch_allowed', return_value=response(image_bytes('red'))) as fetch:
                count = downloader.download_images(['https://example.org/a', 'https://example.org/b'],
                          folder, target=2, concurrency=1, cancel_event=stop,
                          on_result=lambda _: stop.set(), log=lambda _: None)
            self.assertEqual(count, 1)
            self.assertEqual(fetch.call_count, 1)

    def test_cancel_during_stream(self):
        with tempfile.TemporaryDirectory() as folder:
            stop = threading.Event()
            reply = response(b'')
            def chunks():
                stop.set()
                yield image_bytes('red')
            reply.iter_content.return_value = chunks()
            with patch.object(downloader, 'fetch_allowed', return_value=reply):
                self.assertFalse(downloader.download_image('https://example.org/a', folder,
                            'file', cancel_event=stop, log=lambda _: None))
            self.assertFalse(list(Path(folder).iterdir()))

    def test_search_filters_and_cancel(self):
        stop = threading.Event()
        reply = MagicMock()
        reply.text = """<a m='{"murl":"https://example.org/a","purl":"https://example.org"}'></a>"""
        with patch.object(crawler.requests, 'get', return_value=reply) as get:
            pages = crawler.iter_bing_image_batches('sports', safe_mode=True, color='blue',
                      image_type='photo', face_only=True, cancel_event=stop, log=lambda _: None)
            self.assertEqual(len(next(pages)), 1)
            stop.set()
            self.assertEqual(list(pages), [])
        params = get.call_args.kwargs['params']
        self.assertEqual(params['adlt'], 'strict')
        self.assertIn('photo-photo', params['qft'])
        self.assertIn('face-face', params['qft'])
        self.assertEqual(get.call_count, 1)


if __name__ == '__main__':
    unittest.main()
