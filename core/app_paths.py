import os
import sys
from pathlib import Path


def get_app_data_dir(dev_root: Path) -> Path:
    """Return per-user AppData directory when packaged, or dev_root in development."""
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        app_dir = Path(base) / "AutoUploader"
        app_dir.mkdir(parents=True, exist_ok=True)
        return app_dir
    return Path(dev_root)
