import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def is_frozen() -> bool:
    """Return True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_dir(dev_root: Optional[Path] = None) -> Path:
    """Return the read-only bundle directory (PyInstaller _MEIPASS or dev_root)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    if dev_root is not None:
        return Path(dev_root).resolve()
    return Path(__file__).resolve().parent.parent


def get_app_data_dir(dev_root: Optional[Path] = None) -> Path:
    """Return per-user AppData directory when packaged, or dev_root in development."""
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        app_dir = Path(base) / "AutoUploader"
        app_dir.mkdir(parents=True, exist_ok=True)
        return app_dir
    if dev_root is not None:
        return Path(dev_root).resolve()
    return Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class AppPaths:
    """Centralized application-owned paths for development and packaged modes."""

    app_data_dir: Path
    bundle_dir: Path
    config_path: Path
    db_path: Path
    logs_dir: Path
    log_file: Path
    youtube_credentials_dir: Path
    client_secrets_path: Path
    reset_backups_dir: Path
    temp_dir: Path
    thumbnails_dir: Path
    assets_dir: Path


def get_app_paths(dev_root: Optional[Path] = None) -> AppPaths:
    """Build and return centralized AppPaths."""
    app_data = get_app_data_dir(dev_root)
    bundle = get_bundle_dir(dev_root)
    logs_dir = app_data / "storage" / "logs"
    yt_cred_dir = app_data / "storage" / "youtube" / "credentials"
    return AppPaths(
        app_data_dir=app_data,
        bundle_dir=bundle,
        config_path=app_data / "config.json",
        db_path=app_data / "database" / "autouploader.sqlite3",
        logs_dir=logs_dir,
        log_file=logs_dir / "autouploader.log",
        youtube_credentials_dir=yt_cred_dir,
        client_secrets_path=yt_cred_dir / "client_secrets.json",
        reset_backups_dir=app_data / "storage" / "reset_backups",
        temp_dir=app_data / "storage" / "temp",
        thumbnails_dir=app_data / "storage" / "thumbnails",
        assets_dir=bundle / "assets",
    )


def _copy_if_missing(src: Path, dst: Path) -> bool:
    """Copy src to dst only if src exists and dst does not."""
    if src.is_file() and not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return True
    return False


def migrate_legacy_data(paths: AppPaths) -> None:
    """Safely seed or migrate legacy packaged/install-dir data into AppData without overwriting."""
    if not is_frozen():
        return

    exe_dir = Path(sys.executable).resolve().parent
    candidate_roots = [paths.bundle_dir]
    if exe_dir != paths.bundle_dir:
        candidate_roots.append(exe_dir)

    for root in candidate_roots:
        _copy_if_missing(root / "config.json", paths.config_path)
        _copy_if_missing(root / "database" / "autouploader.sqlite3", paths.db_path)
        _copy_if_missing(
            root / "storage" / "youtube" / "credentials" / "client_secrets.json",
            paths.client_secrets_path,
        )
