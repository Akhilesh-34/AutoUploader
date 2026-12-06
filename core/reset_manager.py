import copy
import gc
import json
import logging
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from core.youtube_client import YouTubeClient
from database.db import JobDatabase

logger = logging.getLogger("autouploader.reset")


class ResetError(Exception):
    """Raised when a complete application reset cannot be safely performed."""


def get_running_workers(dashboard: Any) -> List[str]:
    """Return names of any background QThread workers currently running."""
    if dashboard is None:
        return []
    candidates = [
        ("Raw Folder Scan", getattr(dashboard, "_scan_worker", None)),
        ("Watermark Processor", getattr(getattr(dashboard, "videos_tab", None), "_wm_worker", None)),
        ("AI Metadata Generator", getattr(getattr(dashboard, "videos_tab", None), "_meta_worker", None)),
        ("YouTube Upload / Schedule", getattr(getattr(dashboard, "videos_tab", None), "_upload_worker", None)),
        ("YouTube Authentication", getattr(getattr(dashboard, "settings_tab", None), "_auth_worker", None)),
    ]
    running: List[str] = []
    for label, worker in candidates:
        if worker is not None:
            try:
                if worker.isRunning():
                    running.append(label)
            except Exception:
                pass
    return running


def create_reset_backup(root_dir: Path, db_path: Path, config_path: Path) -> Path:
    """Create a timestamped backup of app-owned database and config files."""
    backups_root = Path(root_dir) / "storage" / "reset_backups"
    backups_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = backups_root / f"reset_backup_{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    if db_path.is_file():
        shutil.copy2(db_path, backup_dir / db_path.name)
    if config_path.is_file():
        shutil.copy2(config_path, backup_dir / config_path.name)

    logger.info("Created reset backup at %s", backup_dir)
    return backup_dir


def _clear_app_temp_dir(temp_dir: Path) -> int:
    """Safely remove files inside an application-owned temporary/cache directory."""
    if not temp_dir.exists() or not temp_dir.is_dir():
        return 0
    removed = 0
    for item in temp_dir.iterdir():
        if item.is_file() or item.is_symlink():
            item.unlink(missing_ok=True)
            removed += 1
        elif item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
            removed += 1
    return removed


def perform_complete_reset(
    root_dir: Path,
    db_path: Path,
    config_path: Path,
    default_config: Dict[str, Any],
    dashboard: Any = None,
    save_config_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Safely reset AutoUploader to a fresh-installation state.

    Never deletes raw videos, final videos, watermark images, music, or YouTube uploads.
    """
    root_dir = Path(root_dir).resolve()
    db_path = Path(db_path).resolve()
    config_path = Path(config_path).resolve()

    running = get_running_workers(dashboard)
    if running:
        raise ResetError(
            "Cannot reset while background operations are running:\n"
            + ", ".join(running)
            + "\n\nPlease wait for active operations to finish and try again."
        )

    backup_dir = create_reset_backup(root_dir, db_path, config_path)

    try:
        # 1. Reset SQLite database using existing JobDatabase initialization
        gc.collect()
        try:
            for suffix in ("", "-wal", "-shm"):
                target = Path(f"{db_path}{suffix}")
                if target.is_file():
                    target.unlink()
        except PermissionError:
            # Windows file lock fallback: clear all user tables in-place
            con = sqlite3.connect(db_path)
            try:
                tables = [
                    r[0]
                    for r in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                ]
                for tbl in tables:
                    con.execute(f'DELETE FROM "{tbl}"')
                con.commit()
            finally:
                con.close()
        JobDatabase(db_path)
        logger.info("Recreated SQLite database at %s", db_path)

        # 2. Restore default configuration
        fresh_cfg = copy.deepcopy(default_config)
        if save_config_fn is not None:
            save_config_fn(fresh_cfg)
        else:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(json.dumps(fresh_cfg, indent=2), encoding="utf-8")
        logger.info("Restored default configuration at %s", config_path)

        # 3. Disconnect YouTube and remove locally stored OAuth credentials
        client_secrets_path = root_dir / "storage" / "youtube" / "credentials" / "client_secrets.json"
        yt = YouTubeClient(client_secrets_path)
        try:
            yt.disconnect()
        except Exception as exc:
            logger.warning("YouTube token disconnect warning (may already be disconnected): %s", exc)
        YouTubeClient.remove_client_secrets(client_secrets_path)
        logger.info("Cleared local YouTube OAuth credentials")

        # 4. Clear safe application-owned temporary/cache directories only
        thumbs_cleared = _clear_app_temp_dir(root_dir / "storage" / "thumbnails")
        temp_cleared = _clear_app_temp_dir(root_dir / "storage" / "temp")
        logger.info("Cleared app temp/cache items: thumbnails=%d, temp=%d", thumbs_cleared, temp_cleared)

        return {
            "success": True,
            "backup_dir": str(backup_dir),
            "db_path": str(db_path),
            "config_path": str(config_path),
        }
    except Exception as exc:
        logger.exception("Complete reset failed; backup preserved at %s", backup_dir)
        raise ResetError(
            f"Complete reset failed: {exc}\n\nA backup was preserved at:\n{backup_dir}"
        ) from exc
