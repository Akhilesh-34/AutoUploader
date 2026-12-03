from pathlib import Path
from typing import Dict, Any

CANARY_SCRIPT = '''"""AutoUploader — DaVinci Resolve 21.0 Free Read-Only Diagnostic Canary.

Run from inside DaVinci Resolve via: Workspace > Scripts
This script does NOT modify projects, timelines, media, or render settings.
"""
import json

def run_canary():
    try:
        resolve = app.GetResolve()  # injected by Resolve when run via Workspace > Scripts
    except NameError:
        resolve = None

    if resolve is None:
        return {"available": False, "reason": "Resolve object not exposed in this environment."}

    pm = resolve.GetProjectManager()
    proj = pm.GetCurrentProject() if pm else None
    return {
        "available": True,
        "product_name": resolve.GetProductName(),
        "version": resolve.GetVersionString(),
        "project_manager_available": pm is not None,
        "current_project_available": proj is not None,
    }

if __name__ == "__main__":
    print(json.dumps(run_canary(), indent=2))
'''


def write_canary_script(target_dir: Path) -> Path:
    """Write the read-only diagnostic canary script for Resolve Workspace > Scripts."""
    target_dir.mkdir(parents=True, exist_ok=True)
    script_path = target_dir / "autouploader_resolve_canary.py"
    script_path.write_text(CANARY_SCRIPT, encoding="utf-8")
    return script_path


def get_bridge_status() -> Dict[str, Any]:
    """Report current experimental bridge status."""
    return {
        "mode": "diagnostic_canary_only",
        "external_scripting_assumed": False,
        "message": (
            "External scriptapp('Resolve') is not assumed in Resolve 21.0 Free. "
            "Use the read-only Workspace > Scripts canary or OTIO timeline export."
        ),
    }
