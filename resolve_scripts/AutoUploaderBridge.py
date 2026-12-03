"""AutoUploaderBridge.py — DaVinci Resolve 21.0 Free Workspace > Scripts Bridge.

Reads pending task JSON files from storage/resolve_projects/tasks/,
executes only allowlisted Resolve operations, and writes atomic response JSONs.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.resolve_integration.resolve_api_compatibility import inspect_resolve_object
from core.resolve_integration.resolve_task_manager import ResolveTaskManager


def _get_resolve():
    try:
        return app.GetResolve()  # type: ignore[name-defined]
    except NameError:
        return None


def process_pending_tasks(tasks_dir: Path, resolve=None) -> int:
    mgr = ResolveTaskManager(tasks_dir)
    processed = 0
    for task_file in sorted(tasks_dir.glob("*.task.json")):
        task_data = json.loads(task_file.read_text(encoding="utf-8"))
        task_id = task_data["task_id"]
        if (tasks_dir / f"{task_id}.response.json").exists():
            continue

        op = task_data.get("operation")
        params = task_data.get("parameters") or {}
        version = resolve.GetVersionString() if (resolve and hasattr(resolve, "GetVersionString")) else None

        try:
            if op == "DIAGNOSE_CAPABILITIES":
                res = inspect_resolve_object(resolve)
                mgr.write_response(task_id, True, result=res, resolve_version=version)
            elif resolve is None:
                mgr.write_response(task_id, False, error="Resolve object not available.", resolve_version=version)
            elif op == "CONFIGURE_PROJECT":
                pm = resolve.GetProjectManager()
                name = params.get("project_name", "AutoUploader_Project")
                proj = pm.LoadProject(name) or pm.CreateProject(name)
                if not proj:
                    mgr.write_response(task_id, False, error=f"Could not load or create project '{name}'.", resolve_version=version)
                else:
                    proj.SetSetting("timelineResolutionWidth", str(params.get("timeline_width", 1080)))
                    proj.SetSetting("timelineResolutionHeight", str(params.get("timeline_height", 1920)))
                    proj.SetSetting("timelineFrameRate", str(params.get("frame_rate", 29.97)))
                    mgr.write_response(task_id, True, result={"project_name": name}, resolve_version=version)
            elif op == "IMPORT_OTIO":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject()
                mp = proj.GetMediaPool() if proj else None
                otio_path = params.get("otio_path", "")
                tl = mp.ImportTimelineFromFile(otio_path) if mp else None
                if tl:
                    mgr.write_response(task_id, True, result={"timeline_name": tl.GetName()}, resolve_version=version)
                else:
                    mgr.write_response(task_id, False, error="ImportTimelineFromFile returned None.", resolve_version=version)
            elif op == "VALIDATE_TIMELINE":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject()
                tl = proj.GetCurrentTimeline() if proj else None
                if not tl:
                    mgr.write_response(task_id, False, error="No active timeline.", resolve_version=version)
                else:
                    items = tl.GetItemListInTrack("video", 1) or []
                    mgr.write_response(
                        task_id,
                        True,
                        result={"timeline_name": tl.GetName(), "video_clip_count": len(items)},
                        resolve_version=version,
                    )
            elif op == "SUBMIT_RENDER":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject()
                if not proj:
                    mgr.write_response(task_id, False, error="No active project.", resolve_version=version)
                else:
                    proj.SetRenderSettings({
                        "TargetDir": params.get("output_dir", ""),
                        "CustomName": params.get("output_name", "Resolve_Test_Render"),
                    })
                    job_id = proj.AddRenderJob()
                    started = proj.StartRendering(job_id)
                    mgr.write_response(task_id, bool(started), result={"render_job_id": job_id}, resolve_version=version)
            elif op == "GET_RENDER_STATUS":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject()
                in_prog = proj.IsRenderingInProgress() if proj else False
                mgr.write_response(task_id, True, result={"in_progress": bool(in_prog)}, resolve_version=version)
            else:
                mgr.write_response(task_id, False, error=f"Unsupported operation: {op}", resolve_version=version)
        except Exception as exc:
            mgr.write_response(task_id, False, error=str(exc), resolve_version=version)
        processed += 1
    return processed


if __name__ == "__main__":
    tasks_dir = ROOT / "storage" / "resolve_projects" / "tasks"
    process_pending_tasks(tasks_dir, resolve=_get_resolve())
