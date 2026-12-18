from __future__ import annotations
import tempfile
import unittest
from hyperfame.modules.youtube_downloader.engine import (
    DownloadOptions, build_ydl_options, normalize_youtube_url, parse_rate_limit, validate_options,
)

class YouTubeDownloaderBackendTests(unittest.TestCase):
    def test_normalize_watch_url(self):
        self.assertEqual(normalize_youtube_url("https://www.youtube.com/watch?v=abcdefghijk"),
                         "https://www.youtube.com/watch?v=abcdefghijk")
    def test_normalize_short_url(self):
        self.assertEqual(normalize_youtube_url("https://youtu.be/abcdefghijk?t=30"),
                         "https://www.youtube.com/watch?v=abcdefghijk")
    def test_reject_non_youtube_hosts(self):
        with self.assertRaises(ValueError):
            normalize_youtube_url("https://example.com/watch?v=abcdefghijk")
    def test_reject_playlist_by_default(self):
        with self.assertRaises(ValueError):
            normalize_youtube_url("https://www.youtube.com/playlist?list=PL1234567890")
    def test_allow_explicit_playlist(self):
        self.assertIn("/playlist?", normalize_youtube_url(
            "https://www.youtube.com/playlist?list=PL1234567890", allow_playlist=True))
    def test_video_options_default_single_video(self):
        with tempfile.TemporaryDirectory() as folder:
            opts = build_ydl_options(DownloadOptions(output_dir=folder))
            self.assertTrue(opts["noplaylist"])
            self.assertIn("bestvideo", opts["format"])
    def test_audio_options(self):
        with tempfile.TemporaryDirectory() as folder:
            opts = build_ydl_options(DownloadOptions(output_dir=folder, mode="audio", audio_format="flac"))
            self.assertEqual(opts["format"], "bestaudio/best")
            self.assertEqual(opts["postprocessors"][0]["preferredcodec"], "flac")
    def test_validation_rejects_invalid_parallelism(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate_options(DownloadOptions(output_dir=folder, concurrent_fragments=99))
    def test_subtitles_require_write_enabled(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate_options(DownloadOptions(output_dir=folder, embed_subtitles=True))
    def test_parse_rate_limit(self):
        self.assertEqual(parse_rate_limit("5M"), 5 * 1024 * 1024)
        self.assertEqual(parse_rate_limit("700K"), 700 * 1024)
        self.assertIsNone(parse_rate_limit(""))
        with self.assertRaises(ValueError):
            parse_rate_limit("unlimited")

    def test_filename_template_cannot_escape_output_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                validate_options(DownloadOptions(output_dir=folder, filename_template="../outside.%(ext)s"))

    def test_format_selection_quality_cap(self):
        with tempfile.TemporaryDirectory() as folder:
            opts = build_ydl_options(DownloadOptions(output_dir=folder, quality="720p"))
            self.assertIn("height<=720", opts["format"])

if __name__ == "__main__":
    unittest.main()
