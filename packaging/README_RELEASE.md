# AutoUploader — Windows Release & Packaging Guide

## Build `AutoUploader.exe`

```bat
pip install -r requirements.txt pyinstaller
pyinstaller packaging/AutoUploader.spec
```

Output: `dist/AutoUploader/AutoUploader.exe`

## Build Windows Installer

Open `packaging/installer/AutoUploader.iss` in **Inno Setup** and compile to generate `AutoUploaderSetup.exe`.

## External Dependencies

- **FFmpeg & FFprobe**: Required on `PATH` (or configured in Settings → General). Install via `winget install Gyan.FFmpeg`.
- **Ollama** (optional): Required only for local AI metadata generation (`http://localhost:11434`).
- **Google OAuth**: Users import their own `client_secrets.json` in Settings → YouTube Account. Tokens are stored in Windows Credential Manager (`keyring`).
