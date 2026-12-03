# AutoUploader

Windows desktop application for an AI-assisted video transformation and YouTube publishing workflow.

## Implemented features

- **Phase 1 / 1.1**: PyQt6 desktop UI, configurable workspace folders, Ollama/video/YouTube/cleanup settings, SHA-256 duplicate-aware SQLite queue.
- **Phase 2**: Local Ollama connection & vision-model verification, FFmpeg/FFprobe video inspection and frame extraction, structured 13-field AI video analysis, diagnostics, and SQLite persistence.
- **Phase 3.1**: Conservative AI editing-plan generation (`core/editing_planner.py`) using the configured Ollama decision model, strict schema/bounds validation, SQLite persistence, and **AI Editing** tab + plan viewer.
- **Phase 3.2A**: Safe FFmpeg rendering engine (`core/renderer.py`, `core/ffmpeg_engine.py`, `core/media_probe.py`, `core/render_validator.py`) supporting `PRESERVE_ORIGINAL`, `TRIM_START`, and `TRIM_END` into `storage/render_tests/`. (Note: DaVinci Resolve 21 Free integration remains pending and separate from the FFmpeg engine.)

## FFmpeg & Rendering (Phase 3.2A)

- **Requirements**: `ffmpeg` and `ffprobe` on `PATH` (e.g. `winget install Gyan.FFmpeg`), or configured via `ffmpeg.ffmpeg_path` / `ffmpeg.ffprobe_path` in `config.json`.
- **Supported operations**: `PRESERVE_ORIGINAL` (byte-for-byte `shutil.copy2` + SHA-256 verification), `TRIM_START`, `TRIM_END`.
- **Unsupported operations** (rejected before rendering): `TRIM_SEGMENT`, `CROP_ASPECT_RATIO`, `SCALE_ASPECT_RATIO`, `BRIGHTNESS_ADJUST`, `CONTRAST_ADJUST`, `SATURATION_ADJUST`.
- **Safe test procedure**: Approve a plan in **AI Editing** and click **Render Approved Plan** (or **Validate Renderer on Copies**). Outputs are written to `storage/render_tests/` and never modify raw sources. Click **View Render Report** to inspect technical validation and raw JSON.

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
