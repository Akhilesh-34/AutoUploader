# AutoUploader — Windows Release & Packaging Guide

## 1. Build `AutoUploader.exe`

From the repository root:

```bat
pip install -r requirements.txt pyinstaller
pyinstaller AutoUploader.spec
```

Output directory: `dist\AutoUploader\` (executable: `dist\AutoUploader\AutoUploader.exe`).

## 2. Portable Windows Distribution

To distribute a portable build without an installer:
1. Zip the entire `dist\AutoUploader\` folder (e.g. `AutoUploader-win64-portable.zip`).
2. Users extract the archive anywhere and run `AutoUploader.exe` directly (no Python installation required).
3. All user-specific config, database, logs, and OAuth credentials are still stored in `%LOCALAPPDATA%\AutoUploader` so the extracted folder remains clean.

## 3. Build Windows Installer

1. Install **Inno Setup** (v6+).
2. Open `installer\AutoUploader.iss` in Inno Setup Compiler and click **Compile** (or run `iscc installer\AutoUploader.iss`).
3. Output installer: `installer\Output\AutoUploaderSetup.exe`.

## 4. Data Storage (Packaged vs Development)

- **Packaged mode**: Application-owned writable data (config, SQLite database, logs, thumbnails, temp files, reset backups, and imported `client_secrets.json`) is stored in `%LOCALAPPDATA%\AutoUploader`.
- **Development mode**: Data remains in the repository directory.
- **Upgrades & Uninstall**: Upgrading or uninstalling removes/updates files in the installation directory without deleting `%LOCALAPPDATA%\AutoUploader` or user-selected media folders.

## 5. External Prerequisites

- **FFmpeg & FFprobe** (required): Must be on `PATH` or configured in **Settings → General**. Install via `winget install Gyan.FFmpeg`.
- **Ollama** (optional): Required only for local AI metadata generation (`http://localhost:11434`).
- **Google OAuth Credentials** (user-provided): Users import their own `client_secrets.json` in **Settings → YouTube Account**. OAuth tokens are stored in Windows Credential Manager (`keyring`).
