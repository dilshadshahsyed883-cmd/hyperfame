import logging
from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from hyperfame.core.diagnostic_logs import RedactingFormatter, filter_events, read_events, log_signature


class DiagnosticLogsTests(unittest.TestCase):
    def test_redaction_before_persistence(self):
        formatter = RedactingFormatter("%(message)s")
        record = logging.LogRecord("test", logging.INFO, "", 0,
            'Authorization: Bearer opaque-secret API_KEY="another-secret" gsk_example123 Cookie: session=hidden; id=hidden2', (), None)
        text = formatter.format(record)
        for sensitive in ("opaque-secret", "another-secret", "gsk_example123", "session=hidden", "hidden2"):
            self.assertNotIn(sensitive, text)
        self.assertIn("[REDACTED]", text)

    def test_rotation_filters_and_multiline(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "studio.log.1").write_text("2026-12-19 10:00:00,100 INFO hyperfame.project [pid=1] Opened\n")
            (folder / "studio.log").write_text("2026-12-19 11:00:00,200 ERROR hyperfame.ffmpeg [pid=1] Failed API_KEY=opaque-secret\nTraceback line\n"
                "2026-12-19 11:05:00,300 INFO hyperfame.gpu.zip [pid=1] Ready\n")
            events = read_events(folder)
            self.assertEqual(len(events), 3)
            error, = filter_events(events, source="hyperfame.ffmpeg", level="ERROR", query="traceback", since=datetime(2026,12,19,10,30))
            self.assertNotIn("opaque-secret", error.message)
            self.assertIn("Traceback line", error.message)
            self.assertEqual(len(read_events(folder, limit=1)), 1)
            self.assertEqual(len(log_signature(folder)), 2)


if __name__ == "__main__":
    unittest.main()
