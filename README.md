# AutoUploader — Phase 1.1

Windows desktop application for an AI-assisted video transformation and YouTube publishing workflow.

## Phase 1 features

- PyQt6 desktop UI with Dashboard, Folders, AI Models, Basic Settings, YouTube and Cleanup tabs.
- Configurable raw, final, music and assets folders.
- Ollama base URL and separate model names for video analysis, metadata generation and editing decisions.
- Basic video/export, watermark and music settings.
- YouTube visibility defaults to `public`.
- Cleanup preferences for raw and final exports.
- SQLite job database with SHA-256 content fingerprints to skip duplicate videos even if filenames or paths change.
- Cleanup safety gate: only verified uploads can qualify for cleanup.

## Important: not yet implemented

Phase 1 is the configurable UI and queue foundation. It does not yet call Ollama, edit in DaVinci Resolve, select music, create metadata, authenticate with YouTube or delete files. Those features are planned for later phases.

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
