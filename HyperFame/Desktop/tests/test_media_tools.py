import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from hyperfame.core import media_tools


class MediaToolTests(unittest.TestCase):
    def test_configured_and_path_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "ffmpeg.exe"
            exe.touch()
            self.assertEqual(media_tools.find_media_tool("ffmpeg", exe), str(exe.resolve()))
        with patch.object(media_tools.shutil, "which", return_value="/tools/ffprobe"):
            self.assertEqual(media_tools.find_media_tool("ffprobe"), "/tools/ffprobe")

    def test_windows_console_hidden(self):
        with patch.object(media_tools.os, "name", "nt"):
            self.assertEqual(media_tools.hidden_subprocess_options()["creationflags"], 0x08000000)
        with patch.object(media_tools.os, "name", "posix"):
            self.assertEqual(media_tools.hidden_subprocess_options(), {})
