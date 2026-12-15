# AI Video Studio

Windows desktop application with project queue, preview-before-export, and CapCut draft actions.

## Start on Windows
1. Extract the ZIP.
2. Double-click `start.bat` (or the top-level `run.bat`).
3. The launcher creates/reuses `%LOCALAPPDATA%\AI Video Studio\.venv`.

## Connected backend components
- Edge TTS synthesis engine (`engines/tts_engine.py`).
- Groq Whisper transcription engine (`engines/groq_transcriber.py`); the production pipeline uses transcription only.
- Groq API key popup with Windows DPAPI encrypted storage.
- Project Scanner (`engines/project_scanner.py`): recursively scans project image folders, uses each image folder name as its keyword, and copies images into `Scanned_Images/` with sequential names such as `NFL 1.jpg` and `Players 1.jpg`; originals are never renamed or modified.
- Ratio Studio image processor (`engines/ratio_studio.py`): landscape/square images become 16:9; portrait images are copied unchanged; originals are never modified.
- General Media JSON generation logic, adapted from the supplied `Media_JSON_App` without importing its separate Tkinter UI.
- NFL Clip Extractor engine, adapted from the supplied extractor without importing its separate Tkinter UI.
- FFmpeg final video renderer (`engines/video_renderer.py`) with randomized visuals, narration muxing and MP4 export; captions/subtitles are disabled.

## Media JSON + NFL Clip Extractor backend

The production workflow uses these stages:
1. Project Scanner copies and sequentially renames source images into `Scanned_Images/`.
2. Ratio Studio processes the renamed copies into `Ratio_Studio_Images/`.
3. Edge TTS generates narration and saves `Narration/narration.mp3` plus `narration_manifest.json`.
4. Stage 05 (Groq Transcription) transcribes narration only and writes timestamped `Analysis/transcript.json` plus `Analysis/transcript.txt`. It does not create a scene plan.
5. Stage 06 (Clip Extraction) creates a Media JSON batch and extracts the requested YouTube clips into `media_clips/`. If extraction fails, the pipeline surfaces the original exception/report reason.
6. Stage 07 randomly mixes available images and extracted video clips to cover the narration. Each image is shown for a random 2–5 seconds; each video segment is at most 3 seconds. The narration is muxed as the audio track. No captions or subtitles are generated or burned.

Integration defaults are 200 clips, 2–6 seconds, Smart cutting, audio enabled, 1080p maximum source stream, three parallel clip workers, and two retries. The supplied batch validator supports up to 100 YouTube videos and 10,000 total clips, so the integrated generator enforces those limits even though the standalone JSON app permits a larger JSON count.

The engine uses yt-dlp and FFmpeg/FFprobe. yt-dlp is installed from `requirements.txt`. On Windows, if FFmpeg/FFprobe are not already available on PATH, the copied bootstrap provisions them under `%LOCALAPPDATA%\NFLClipExtractor\tools\ffmpeg`. The extractor deliberately does not fall back to downloading entire YouTube videos; protected, live, restricted, or unsupported stream types may fail.

## Background service entry points
Project saving adds the project to the queue; long-running extraction starts only when the queue is started. Project Scanner is included as the first stage of the combined background media workflow, and can also be launched independently. The backend exposes these functions in `services/pipeline.py`:

- `run_project_scanner_stage(project_folder, ...)`
- `start_project_scanner_background(project_folder, ...)`
- `run_media_json_stage(project_folder, youtube_links, ...)`
- `run_nfl_clip_stage(batch_json, output_folder, ...)`
- `run_voice_generation_stage(project_folder, script, voice, ...)`
- `run_groq_analysis_stage(project_folder, script, narration_audio, ...)` — legacy function name; now transcription only.
- `run_media_pipeline(project_folder, youtube_links, ...)` — runs image preparation, Edge TTS, transcription, clip extraction, then random media assembly and MP4 export.
- `start_media_pipeline_background(project_folder, youtube_links, ...)`
- `start_saved_project_media_pipeline_background(project_folder, ...)`
- `run_video_render_stage(project_folder, output_file=None, burn_subtitles=False, ...)` — exports `Exports/final_video.mp4` using FFmpeg.

The `start_*_background` functions return a handle with a `future` for the result and a `cancel()` method. The saved-project helper reads `project.json` and uses its `youtube_links` and `project_name`. A future controller can attach progress/log callbacks without blocking the Qt UI.

## Output locations
- `project.json` — saved project settings.
- `Scanned_Images/` — sequentially renamed image copies plus `scanner_manifest.json`.
- `Narration/narration.mp3` and `Narration/narration_manifest.json` — Edge TTS output and voice/duration metadata.
- `Analysis/transcript.json` and `Analysis/transcript.txt` — Groq transcript with segment and word timestamps.
- No scene plan or media-requirements file is required by the current pipeline.
- `media_batch.json` (or a numbered later run) — generated clip ranges.
- `media_clips/<project-name>/S1C1.mp4`, etc. — extracted media clips.
- `Exports/final_video.mp4` — final H.264/AAC video.
- Captions/subtitles are not generated.
- `Exports/timeline.json` — render timeline and selected media sources.
- `Exports/render_manifest.json` — export metadata.
- `media_clips/<project-name>/performance_S1_run_001.json` — per-scene extraction report.
- `ratio_output/` — Ratio Studio image outputs.
- `%LOCALAPPDATA%\AI Video Studio\media_cache` — reusable media range cache.
- `%LOCALAPPDATA%\NFLClipExtractor\tools\ffmpeg` — Windows FFmpeg/FFprobe tools if provisioned.

## Integration boundary
The production preparation pipeline remains callable through the background service entry points; saving a project does not automatically launch the long-running preparation workflow. The Timeline page provides a preview-before-export action for projects whose narration and visual assets have already been generated. The separate Step 3 Image Renamer remains distinct from the random Stage 07 visual selection. This is a first-pass automated assembly, not a full nonlinear editor: advanced multi-track editing, animated typography, transitions, music beds and manual timeline editing are not included yet.

## Validation notes
Python syntax validation passed. The renderer was syntax-checked; a full end-to-end encode test was not run in this environment. The Qt UI smoke test could not run in this environment because PySide6 is not installed; verify the desktop controls and Windows FFmpeg bootstrap on the target Windows PC. No live Edge TTS request, Groq API request, or YouTube extraction was run in this environment.

## Settings diagnostics and parallel clip workers

The Settings page now checks the actual scanner/ratio/TTS modules, local Groq key presence, clip-extractor worker support, random timeline renderer, and FFmpeg/FFprobe availability. A saved Groq key is reported as saved but not connection-tested; the key is not sent during diagnostics. The Parallel Workers selector configures 1–6 clip-extraction threads and is saved in the local application settings. The full production pipeline reads this value and passes it to the clip extractor. Other pipeline stages remain sequential unless explicitly parallelized in a future version.


## Connected production pipeline


Final artifacts are written to `Exports/final_video.mp4`, `Exports/timeline.json`, and `Exports/render_manifest.json`.

## Clip Extraction speed and quantity

Stage 06 uses the integrated NFL Clip Extractor engine in `fast` cut mode. It uses the engine's partial/range-based YouTube media fetching, reusable media cache, parallel clip jobs, and FFmpeg stream-copy cuts where supported. Fast cuts are keyframe-dependent and are not frame-exact; choose accurate mode only when precise boundaries matter more than speed.

The clip target is estimated from script length (visual scene estimate × three candidate opportunities), then the Settings > Clip selection percentage controls how much of that target is requested. The default is 60%; this percentage controls the requested quantity, not semantic relevance. Current timestamps are sampled across the supplied YouTube source videos.


## Updated production workflow

- Stage 05 (Groq Transcription) only transcribes narration and writes timestamped transcript files. It does not create a scene plan.
- Stage 06 (Clip Extraction) reports the underlying extraction error when it fails.
- Stage 07 randomly assembles available visuals to cover narration: still images use random durations from 2–5 seconds; video clips are limited to 3 seconds per segment. Narration is added as the audio track. Captions and subtitles are disabled.
- The final MP4 mux uses video stream-copy when adding narration.

## Latest desktop workflow updates

- Automatic image download, AI image search/matching, keyword generation, and related controls/settings have been removed. Manual image files already placed in the project are still scanned and used.
- New Project automatically finds a matching project folder in Downloads without case sensitivity, or creates it when saved. Add to Queue saves the project and adds it to the queue without duplicate entries.
- Timeline export first creates a review preview. Play or pause the full video, then confirm export or close without exporting.
- Open Draft in CapCut creates a draft folder with copied project media and a timeline manifest, then attempts to launch CapCut when found. CapCut draft-format compatibility varies by installed version.
