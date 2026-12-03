from pathlib import Path
from typing import Any, Dict

from core.resolve_integration.resolve_task_manager import _atomic_write_json


def save_resolve_report(report_data: Dict[str, Any], report_path: Path) -> Path:
    """Save a Resolve validation or render report atomically."""
    _atomic_write_json(Path(report_path), report_data)
    return Path(report_path)
