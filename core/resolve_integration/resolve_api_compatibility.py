import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from core.resolve_integration.resolve_task_manager import _atomic_write_json


def _has_callable(obj: Any, method_name: str) -> bool:
    if obj is None:
        return False
    attr = getattr(obj, method_name, None)
    return callable(attr)


def _safe_call(obj: Any, method_name: str, *args):
    if obj is None:
        return None
    fn = getattr(obj, method_name, None)
    if not callable(fn):
        return None
    try:
        return fn(*args)
    except Exception:
        return None


def inspect_resolve_object(resolve: Any) -> Dict[str, Any]:
    """Safely inspect available DaVinci Resolve scripting API methods without modifying anything."""
    if resolve is None:
        return {
            "resolve_available": False,
            "product_name": None,
            "version": None,
            "capabilities": {
                "project_manager": "UNSUPPORTED",
                "project_creation": "UNSUPPORTED",
                "project_settings": "UNSUPPORTED",
                "timeline_import": "UNSUPPORTED",
                "render_configuration": "UNSUPPORTED",
                "render_submission": "UNSUPPORTED",
                "render_monitoring": "UNSUPPORTED",
            },
            "inspected_at": datetime.now(timezone.utc).isoformat(),
        }

    product_name = _safe_call(resolve, "GetProductName")
    version = _safe_call(resolve, "GetVersionString")
    pm = _safe_call(resolve, "GetProjectManager")
    proj = _safe_call(pm, "GetCurrentProject") if pm is not None else None
    media_pool = _safe_call(proj, "GetMediaPool") if proj is not None else None
    timeline = _safe_call(proj, "GetCurrentTimeline") if proj is not None else None

    pm_methods = [m for m in ("CreateProject", "LoadProject", "GetProjectListInCurrentFolder") if _has_callable(pm, m)]
    proj_setting_methods = [m for m in ("GetSetting", "SetSetting") if _has_callable(proj, m)]
    import_methods = [m for m in ("ImportTimelineFromFile", "ImportMedia") if _has_callable(media_pool, m)]
    render_cfg_methods = [m for m in ("SetRenderSettings", "SetCurrentRenderFormatAndCodec") if _has_callable(proj, m)]
    render_sub_methods = [m for m in ("AddRenderJob", "StartRendering", "StopRendering") if _has_callable(proj, m)]
    render_mon_methods = [m for m in ("IsRenderingInProgress", "GetRenderJobStatus") if _has_callable(proj, m)]

    capabilities = {
        "project_manager": "SUPPORTED" if pm is not None else "UNSUPPORTED",
        "project_creation": "SUPPORTED" if "CreateProject" in pm_methods else "UNSUPPORTED",
        "project_settings": "SUPPORTED" if "SetSetting" in proj_setting_methods else ("NOT_YET_VERIFIED" if proj is None else "UNSUPPORTED"),
        "timeline_import": "SUPPORTED" if "ImportTimelineFromFile" in import_methods else ("NOT_YET_VERIFIED" if (proj is None or media_pool is None) else "UNSUPPORTED"),
        "render_configuration": "SUPPORTED" if "SetRenderSettings" in render_cfg_methods else ("NOT_YET_VERIFIED" if proj is None else "UNSUPPORTED"),
        "render_submission": "SUPPORTED" if ("AddRenderJob" in render_sub_methods and "StartRendering" in render_sub_methods) else ("NOT_YET_VERIFIED" if proj is None else "UNSUPPORTED"),
        "render_monitoring": "SUPPORTED" if "IsRenderingInProgress" in render_mon_methods else ("NOT_YET_VERIFIED" if proj is None else "UNSUPPORTED"),
    }

    return {
        "resolve_available": True,
        "product_name": product_name,
        "version": version,
        "project_manager_available": pm is not None,
        "current_project_available": proj is not None,
        "media_pool_available": media_pool is not None,
        "current_timeline_available": timeline is not None,
        "methods": {
            "project_manager": pm_methods,
            "project_settings": proj_setting_methods,
            "timeline_import": import_methods,
            "render_configuration": render_cfg_methods,
            "render_submission": render_sub_methods,
            "render_monitoring": render_mon_methods,
        },
        "capabilities": capabilities,
        "inspected_at": datetime.now(timezone.utc).isoformat(),
    }


def save_capabilities_report(report: Dict[str, Any], report_path: Path) -> Path:
    _atomic_write_json(Path(report_path), report)
    return Path(report_path)


def load_capabilities_report(report_path: Path) -> Dict[str, Any]:
    path = Path(report_path)
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
