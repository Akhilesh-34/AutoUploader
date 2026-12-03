# AutoUploader — Development Instructions

You are the primary software developer for the **AutoUploader** project.

## Project architecture
- **Platform**: Windows desktop application.
- **UI**: Python and PyQt6 (`app/dashboard.py`).
- **AI**: Ollama (`http://localhost:11434`) for all AI-related operations (no paid AI APIs).
- **Video editing**: DaVinci Resolve 21 Free (no Studio-only external scripting API assumptions; user-assisted handoff or controlled UI automation).
- **Database**: SQLite (`database/autouploader.sqlite3`) via `database/db.py` for persistent processing history and SHA-256 deduplication.
- **Publishing**: YouTube Data API v3.
- **Core modules**: `core/scanner.py` (video discovery & SHA-256 hashing), `core/cleanup.py` (post-upload safety gate).

## Critical development rules
1. Always inspect the existing project before making changes.
2. Preserve the existing application architecture and UI.
3. Never rewrite working modules unnecessarily.
4. Do not remove existing functionality when implementing new features.
5. Implement features in small, independently testable modules.
6. Maintain compatibility with Windows (use `pathlib.Path`, handle `expanduser()`, relative/absolute paths safely).
7. Use local Ollama models rather than paid AI APIs.
8. Keep configuration editable through the application UI (`config.json`).
9. Handle exceptions and provide meaningful error messages in the UI and logs.
10. Test every modified module before considering the task complete.

## Data safety & cleanup rules
- Never delete raw or edited videos before a YouTube upload is verified (`upload_verified == 1` and YouTube video ID recorded).
- Preserve upload records and SHA-256 fingerprints (`content_hash`) even after source/final files are deleted.
- Prevent duplicate uploads using SHA-256 content fingerprints.
- Never delete files outside configured workspace directories (`validate_cleanup_targets`).
- Require confirmation before enabling or executing destructive cleanup operations.

## Development approach
Follow the existing project roadmap. Work only on the requested phase unless a dependency requires an earlier change. Always prioritise stability, modularity, and preservation of existing working functionality.
