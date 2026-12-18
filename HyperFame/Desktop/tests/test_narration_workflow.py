from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from hyperfame.modules.ai_video_studio.services import narration_workflow as flow


class NarrationWorkflowTests(unittest.TestCase):
    def test_success_uses_same_project_and_monotonic_progress(self):
        progress = []
        project = Path("project")
        event = threading.Event()

        def generate(*args, **kwargs):
            self.assertEqual(args, (project, "script", "voice"))
            self.assertIs(kwargs["cancel_event"], event)
            self.assertEqual(kwargs["force_sections"], ("section_001",))
            kwargs["progress"]({"stage": "Voice Generation", "done": 2, "total": 2})
            return {"audio_path": "Narration/narration.mp3"}

        def transcribe(*args, **kwargs):
            self.assertEqual(args, (project,))
            self.assertIs(kwargs["cancel_event"], event)
            self.assertEqual(kwargs["api_key"], "test-key")
            kwargs["progress"]({"stage": "Groq Transcription", "done": 0, "total": 2})
            kwargs["progress"]({"stage": "Groq Transcription", "done": 2, "total": 2})
            return {"transcript_file": "Analysis/transcript.json", "transcription_summary": {"failed": 0}}

        with patch.object(flow, "_generate", side_effect=generate), patch.object(flow, "_transcribe", side_effect=transcribe):
            result = flow.generate_and_transcribe(project, "script", "voice", api_key="test-key",
                                                  cancel_event=event, progress=progress.append,
                                                  force_sections=("section_001",))
        self.assertEqual(result["auto_transcription"]["status"], "completed")
        self.assertIn("audio_path", result)
        self.assertIn("transcript_file", result)
        self.assertEqual([p["done"] for p in progress], [50, 50, 100])

    def test_missing_key_preserves_audio_without_call(self):
        with patch.object(flow, "_generate", return_value={"audio_path": "audio.mp3"}), patch.object(flow, "_transcribe") as transcribe:
            result = flow.generate_and_transcribe("project", "script", "voice")
        transcribe.assert_not_called()
        self.assertEqual(result["auto_transcription"]["status"], "missing_key")
        self.assertEqual(result["audio_path"], "audio.mp3")

    def test_generation_failure_does_not_transcribe(self):
        with patch.object(flow, "_generate", side_effect=OSError("generation failed")), patch.object(flow, "_transcribe") as transcribe:
            with self.assertRaises(OSError):
                flow.generate_and_transcribe("project", "script", "voice", api_key="test-key")
        transcribe.assert_not_called()

    def test_cancel_after_generation_does_not_transcribe(self):
        event = threading.Event()
        def generate(*args, **kwargs):
            event.set()
            return {"audio_path": "audio.mp3"}
        with patch.object(flow, "_generate", side_effect=generate), patch.object(flow, "_transcribe") as transcribe:
            result = flow.generate_and_transcribe("project", "script", "voice", api_key="test-key", cancel_event=event)
        transcribe.assert_not_called()
        self.assertEqual(result["auto_transcription"]["status"], "cancelled")
        self.assertEqual(result["audio_path"], "audio.mp3")

    def test_transcription_error_preserves_audio_and_redacts_key(self):
        with patch.object(flow, "_generate", return_value={"audio_path": "audio.mp3"}), patch.object(flow, "_transcribe", side_effect=RuntimeError("error test-key")):
            result = flow.generate_and_transcribe("project", "script", "voice", api_key="test-key")
        self.assertEqual(result["audio_path"], "audio.mp3")
        self.assertEqual(result["auto_transcription"]["status"], "failed")
        self.assertNotIn("test-key", result["auto_transcription"]["error"])

    def test_partial_transcription_preserves_result(self):
        with patch.object(flow, "_generate", return_value={"audio_path": "audio.mp3"}), patch.object(flow, "_transcribe", return_value={"transcript_file": "partial.json", "transcription_summary": {"failed": 1}}):
            result = flow.generate_and_transcribe("project", "script", "voice", api_key="test-key")
        self.assertEqual(result["auto_transcription"]["status"], "partial")
        self.assertEqual(result["transcript_file"], "partial.json")
