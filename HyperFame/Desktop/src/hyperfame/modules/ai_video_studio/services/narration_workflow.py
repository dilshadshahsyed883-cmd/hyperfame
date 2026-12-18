"""Desktop narration generation followed by optional Groq transcription."""
from __future__ import annotations


def _generate(*args, **kwargs):
    from .section_narration import generate_sectioned_narration
    return generate_sectioned_narration(*args, **kwargs)


def _transcribe(*args, **kwargs):
    from .section_narration import transcribe_sectioned_narration
    return transcribe_sectioned_narration(*args, **kwargs)


def generate_and_transcribe(project, script, voice, *, api_key="", model="whisper-large-v3-turbo",
                            language="en", progress=None, cancel_event=None, generate_combined_transcript=True, **options):
    """Keep both phases in one cancellable job; retain published audio on ASR failure."""
    def relay(event, start, span):
        if progress:
            event = dict(event)
            done, total = event.get("done"), event.get("total")
            if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
                event["done"] = start + span * max(0, min(1, done / total))
                event["total"] = 100
            progress(event)

    result = dict(_generate(project, script, voice, **options, cancel_event=cancel_event,
                            progress=lambda event: relay(event, 0, 50 if api_key else 100)))
    if cancel_event is not None and cancel_event.is_set():
        result["auto_transcription"] = {"status": "cancelled"}
        return result
    if not api_key:
        result["auto_transcription"] = {"status": "missing_key"}
        return result
    try:
        transcript = _transcribe(project, api_key=api_key, model=model, language=language,
                                 cancel_event=cancel_event, generate_combined_transcript=generate_combined_transcript,
                                 progress=lambda event: relay(event, 50, 50))
    except Exception as exc:
        cancelled = isinstance(exc, InterruptedError) or bool(cancel_event and cancel_event.is_set())
        result["auto_transcription"] = {
            "status": "cancelled" if cancelled else "failed",
            "error": str(exc).replace(api_key, "[redacted]"),
        }
    else:
        result.update(transcript)
        result["auto_transcription"] = {
            "status": "partial" if transcript.get("transcription_summary", {}).get("failed") else "completed"
        }
    return result
