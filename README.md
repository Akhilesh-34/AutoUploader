# AutoUploader

Windows desktop application (Python + PyQt6) for a streamlined YouTube Shorts watermarking and publishing workflow:

**Scan → Select → Watermark → AI Metadata → Review → YouTube Upload/Schedule → Verify → Safe Cleanup**

## Implemented features

- **Dashboard & Videos**: Scan raw footage (`storage/input`), extract duration/resolution/thumbnails via FFprobe/FFmpeg, and skip duplicate videos using SHA-256 fingerprints in SQLite.
- **Watermark Processing**: Composite transparent PNG/WebP watermarks (`core/watermark_processor.py`) with configurable position, scale %, opacity, and margins while preserving original resolution, frame rate, and audio.
- **Local AI Metadata (Ollama)**: Generate 5 SEO title options, description, keywords, hashtags, YouTube tags, category, and quality assessment locally via Ollama (`core/metadata_generator.py`).
- **YouTube OAuth Account Connection**: Desktop App OAuth 2.0 (`core/youtube_client.py`) with secure token storage in Windows Credential Manager (`keyring`) and channel verification via `channels.list(mine=True)`.
- **Safe Cleanup**: Move raw and edited files to the Windows Recycle Bin (`core/cleanup_manager.py`) only after verified YouTube upload, preserving SQLite records and SHA-256 fingerprints.

## Under development / manual verification pending

- Live end-to-end YouTube upload and scheduled publication verification with user OAuth credentials.

## Requirements

- **Python 3.10+**
- **FFmpeg & FFprobe** on `PATH` (e.g. `winget install Gyan.FFmpeg`)
- **Ollama** running locally at `http://localhost:11434` (for AI metadata generation)
- **Python dependencies**:
  ```bat
  pip install -r requirements.txt
  ```

## Google Cloud OAuth Setup

1. Create a Google Cloud project and enable **YouTube Data API v3**.
2. Configure the OAuth consent screen.
3. Create **OAuth 2.0 Client ID** credentials with application type **Desktop app**.
4. Download the JSON file and save it as:
   `storage/youtube/credentials/client_secrets.json`
5. Open AutoUploader → **Settings** → **Connect YouTube**.
6. Tokens are stored securely in Windows Credential Manager (never in `config.json` or SQLite).
