# HyperFame Studio UI Shell

## Status

The agent/ui-shell integration contains a modular PySide6 desktop UI shell. The shell is frontend-first and uses sample data for presentation where a backend workflow is not yet connected. The AI Video Studio and PowerShell MCP destinations are wired to the original integrated workspace so existing production and manual MCP controls remain accessible.

## Delivered interface

- Premium dark navy interface with violet/blue accents and reusable visual components.
- Top navigation with HyperFame branding, project selector, API Keys, Extensions, Settings and window controls.
- Twelve navigation destinations: Home, Projects, AI Video Studio, C Builder, HyperFrames, PowerShell MCP, Media Library, Narration & Script, Timeline Editor, Render & Export, Settings and Logs.
- AI Video Studio script, voice, language, style, media collection, caption and typography controls.
- C Builder and Timeline Editor shared workspace.
- Media browser with sample assets and local search/filter.
- Program preview with local transport and scrubber controls.
- Properties panel for position, scale, rotation, opacity and effects.
- Multi-track timeline for video, narration, music and titles.
- Local clip selection, add-track and drag-between-track interactions.
- HyperFrames composition preview, scene list, animation/effect controls and export configuration.
- PowerShell MCP connection dashboard, manual Start/Stop affordances and tool categories. The dedicated navigation entry opens the original integrated Windows MCP controls.
- Settings, logs and project management presentation pages.

## Explicitly not implemented in this phase

- Rendering, export execution or HyperFrames CLI process management from the UI shell.
- AI API calls, text-to-speech execution or media downloading.
- PowerShell execution, MCP server startup or live connections.
- Background workers or autonomous tasks.
- Persistent project editing through the new UI pages.

These capabilities remain for later integration work in the new sample-driven pages. The original AI Video Studio production workflow and PowerShell MCP controls remain available through their embedded workspace; their MCP server and tunnel are not auto-started. Existing backend/domain modules remain separate from local-only UI demonstration interactions.

## Source layout

- src/hyperfame/ui/main_window.py
- src/hyperfame/ui/theme.py
- src/hyperfame/ui/components.py
- src/hyperfame/ui/pages.py
- src/hyperfame/ui/workspace.py

No tests, builds or packaging were run as requested.
