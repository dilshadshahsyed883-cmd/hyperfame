"""Output selections keep sections and manifests independent of aggregate exports."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from hyperfame.modules.ai_video_studio.services import section_narration as svc
from hyperfame.modules.ai_video_studio.services import narration_workflow as workflow


class NarrationOutputTests(unittest.TestCase):
    def test_optional_audio_and_transcript_exports(self):
        async def synth(text, voice, rate, pitch, volume, path, **kwargs):
            path.write_bytes(b"mock section")
            return {"bytes": path.stat().st_size}

        def assemble(root, sections, output, cancel_event):
            output.write_bytes(b"mock combined audio")
            return [{"start": 0.0, "end": 1.0, "next_start": 1.0}]

        asr = {"text": "Hello", "duration": 1, "model": "whisper-large-v3-turbo", "language": "en",
               "segments": [{"text": "Hello", "start": 0, "end": 1}],
               "words": [{"word": "Hello", "start": 0, "end": 1}]}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(svc, "list_voices", new=AsyncMock(return_value=[{"ShortName": "voice"}])), \
                 patch.object(svc, "synthesize_with_retry", side_effect=synth), \
                 patch.object(svc, "_assemble", side_effect=assemble), \
                 patch.object(svc, "duration_ms", return_value=1000), \
                 patch.object(svc, "transcribe_audio_file", return_value=asr):
                first = svc.generate_sectioned_narration(root, "Hello", "voice")
                self.assertTrue(Path(first["audio_path"]).is_file())
                combined = svc.transcribe_sectioned_narration(root, api_key="mock")
                self.assertTrue(Path(combined["transcript_file"]).is_file())
                second = svc.generate_sectioned_narration(root, "Hello", "voice", generate_combined_audio=False)
                self.assertIsNone(second["audio_path"])
                self.assertFalse((root / "Narration/narration.mp3").exists())
                self.assertTrue((root / "Narration/Sections/section_001.mp3").is_file())
                manifest = json.loads(Path(second["sections_manifest_file"]).read_text())
                self.assertIsNone(manifest["assembled_audio"])
                self.assertEqual(manifest["assembled_duration_ms"], 1000)
                result = svc.transcribe_sectioned_narration(root, api_key="mock", generate_combined_transcript=False)
                self.assertEqual(result["transcription_summary"]["completed"], 1)
                self.assertIsNone(result["transcript_file"])
                self.assertTrue((root / "Analysis/Sections/section_001.json").is_file())
                self.assertFalse((root / "Analysis/transcript.json").exists())
                self.assertFalse((root / "Analysis/transcript.txt").exists())
                manifest = json.loads(Path(second["sections_manifest_file"]).read_text())
                self.assertEqual(manifest["transcription_summary"]["completed"], 1)
                self.assertNotIn("combined_transcript", manifest)
                # The options are independent: enable combined JSON without combined MP3.
                restored = svc.transcribe_sectioned_narration(root, api_key="mock")
                self.assertIsNone(restored["transcript"]["audio_file"])
                self.assertTrue(Path(restored["transcript_file"]).is_file())
                self.assertFalse((root / "Narration/narration.mp3").exists())
                # Manual section-only retry removes stale combined files.
                svc.transcribe_sectioned_narration(root, api_key="mock", generate_combined_transcript=False)
                self.assertFalse((root / "Analysis/transcript.json").exists())

    def test_workflow_passes_independent_flags(self):
        with patch.object(workflow, "_generate", return_value={"audio_path": None}) as generate, \
             patch.object(workflow, "_transcribe", return_value={"transcription_summary": {"failed": 0}}) as transcribe:
            result = workflow.generate_and_transcribe("p", "script", "voice", api_key="mock",
                     generate_combined_audio=False, generate_combined_transcript=False)
        self.assertFalse(generate.call_args.kwargs["generate_combined_audio"])
        self.assertFalse(transcribe.call_args.kwargs["generate_combined_transcript"])
        self.assertEqual(result["auto_transcription"]["status"], "completed")
