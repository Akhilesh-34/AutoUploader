# AutoUploader — Phase 1.1

Windows desktop application for an AI-assisted video transformation and YouTube publishing workflow.

## Implemented features

- **Phase 1 / 1.1**: PyQt6 desktop UI, configurable workspace folders, Ollama/video/YouTube/cleanup settings, SHA-256 duplicate-aware SQLite queue.
- **Phase 2**: Local Ollama connection & vision-model verification, FFmpeg/FFprobe video inspection and frame extraction, structured 13-field AI video analysis, diagnostics, and SQLite persistence.
- **Phase 3 (Iteration 1)**: Conservative AI editing-plan generation (`core/editing_planner.py`) using the configured Ollama decision model, strict schema/bounds validation, SQLite persistence, and **AI Editing** tab + plan viewer.

## Pending features (future phases)

Actual video rendering (DaVinci Resolve 21 Free), background music selection/mixing, YouTube metadata generation, YouTube OAuth/uploading, and post-upload file cleanup are not yet implemented.

## Install

1. Extract this folder.
2. Open Command Prompt in the extracted folder.
3. Run:

   ```bat
   py -3 -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   python main.py
   ```

## Configure

- Folders tab: select Raw, Final, Music and Assets folders.
- AI Models tab: set your Ollama URL and installed model names.
- Basic Settings: set target aspect ratio, duration, watermark and music defaults.
- YouTube: public is selected by default.
- Cleanup: configure raw/final cleanup preferences.

## Cleanup design

The intended future sequence is:
1. Upload the final export.
2. Verify YouTube returned a successful video ID.
3. Save video ID, URL and upload state to SQLite.
4. Confirm cleanup if enabled.
5. Move files to Recycle Bin where supported, or use the configured safe deletion method.
6. Preserve SHA-256 fingerprint and upload manifest so a rescan cannot enqueue the same content again.

A failed, interrupted, pending or unverified upload must never trigger deletion.

## DaVinci Resolve Free 21

The project will not assume the Studio-only external scripting API is available. The Resolve integration will be validated separately and may use a user-assisted project handoff or controlled UI automation.

## Ollama

Ollama is configured as the AI provider. Model selection is configurable per task. A vision-capable model is needed for visual frame analysis. The exact models will be selected and tested in Phase 2.
