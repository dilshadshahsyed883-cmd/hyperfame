# Studio Adjustments
Studio now has four steps: Timeline Planner, Adjustments, Preview, Export Queue.

Canvas Effects (None, Blur with 0–100% softness, Solid Color) controls the backdrop on the lowest visible picture lane without blurring the original. Overlay, compound and Canvas Preset clips are protected. Transform is a separate row for scale, position, rotation and opacity. All five values are always visible in its compact dialog; editing a value checks that parameter automatically, while untouched values are not applied. Multiple selected Canvas Effects cycle across eligible clips.

The Transitions popup is a checklist with one shared Duration and Intensity; preset-specific parameters use their native defaults. Animations also uses a single shared panel: strength, speed and duration, intensity for Physics/Smart Motion, and optional shared Smart Motion scale controls. The category dropdown filters All, Basic, Physics, Smart Motion or Selected without resetting selections. Visual Adjustments uses Adjust as a master checkbox to select and reveal every parameter; individual controls can still be unchecked. Lift/Gamma/Gain scalar controls map to the GPU's master wheel channels. Typography uses the same master checkbox to reveal and select both font size and weight, in a compact dialog. Canvas Presets has a checklist with shared Scale (40–130%) and Position Y offset (-50–50%, limited by available frame space); owned picture decorations move with the viewport. Other preset popups show only the checked presets’ parameters, with advanced controls collapsed for longer lists. Normalized numeric values display as percentages with 10-point steps where practical; discrete and precision-sensitive parameters retain appropriate native steps. Values are converted back to native units before editing.

Each adjustment row has independent Image/Video targets, a modal preset/control selector, and Apply All. Selected presets cycle through chronological eligible clips; effects stack. Manual controls change only checked parameters. Existing titles/captions are styled only when they overlap selected visual media. Visual rows do not target audio. Audio Adjustments is a separate project-wide row with narration, supporting-video and music gains plus an on/off music ducking control. Supporting MP4 filenames match `SnCn.mp4` (case-insensitive; n is a numeric index), or an existing supporting role. Narration and music use explicit roles or named audio tracks. Apply All writes the gains and splits music at overlapping supporting-video boundaries, preserving source offsets; music returns to its normal gain afterward. Ducking is recalculated on Apply All after timeline edits. Locked and hidden tracks are not modified. Defaults are 100% narration/supporting, 15% music and 5% ducked music. The global volume controls replace existing volume automation; non-volume controls remain untouched.

The UI compiles native batch-edit operations and uses the same revision-bound dry-run/commit transaction as Headless MCP. It refreshes the active project after commit. The bundled GPU catalogue is taken from the SceneBuilder worker pin `c1998ec8d4c0e2a54b310222464d4fc6703bb2ea` (`cloud_render/scenebuilder/hybrid/gpu_ui_capabilities.json`); update it when changing the worker pin.

The native editor now exposes 59 animation presets (11 existing basic motions, 13 ported physics motions, and 35 ported independent Smart Motion paths), 8 active SceneBuilder Canvas factory layouts plus 2 legacy simple layouts, numeric effect controls, LUTs and transforms. The new Python motion and Canvas code is in the headless production package, with no separate SceneBuilder executable required for editing. Canvas companions are deterministic native timeline clips and are excluded from bulk media targets. Reapplying a Canvas cleans up the previous owned layers.

These ports produce the existing native GPU manifest format. Independent Smart Motion uses Auto Fit and its editable relative scale envelope; the complete unified In/Out/Combo timing model, the three additional camera presets, curve editor and expanded typography controls remain separate work. The browser preview and legacy local FFmpeg renderer do not implement every CUDA effect. Render planner validation is not live CUDA execution or pixel-level parity.

Run the standalone integration test from Desktop:
```
PYTHONPATH=src python tests/test_studio_adjustments.py
```

### Captions

Open **Captions** in Studio → Adjustments and select Narration, Supporting Clips,
or both. Supporting videos use the existing role / SnCn.mp4 classifier.
Choose 3–6 words per cue, baseline font size, Groq Whisper model and language,
then click **Generate**. The saved Groq key is reused; confirmation is required
before the selected audible clip audio is uploaded. FFmpeg extracts each source
trim; Groq timestamps are mapped back to the clip's timeline and playback rate.
Captions are editable text on separate narration/supporting tracks. Regenerating
replaces only Studio-generated cues for the selected source clips, not manual
titles or captions. Generation is cancellable, and the project is committed
only if all sources succeed and the revision still matches. Variable-speed
curves require a rendered audio source instead of direct transcription.
