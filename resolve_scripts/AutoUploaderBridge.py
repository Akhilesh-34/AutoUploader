"""AutoUploaderBridge.py — DaVinci Resolve 21.0 Free Workspace > Scripts Bridge.

First-time setup when copied into Resolve's Scripts folder:
Set environment variable AUTOUPLOADER_ROOT to your AutoUploader folder, OR create
`autouploader_root.txt` next to this script containing the full path to AutoUploader.
"""
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import unquote, urlparse


def _is_valid_root(candidate: Path) -> bool:
    return (
        (candidate / "core" / "resolve_integration" / "resolve_task_manager.py").is_file()
        and (candidate / "storage" / "resolve_projects" / "tasks").is_dir()
    )


def resolve_autouploader_root(configured_root: Optional[Path] = None) -> Path:
    """Locate and validate the AutoUploader installation root."""
    if configured_root is not None:
        resolved = Path(configured_root).expanduser().resolve()
        if _is_valid_root(resolved):
            return resolved
        raise FileNotFoundError(f"Configured AutoUploader root is invalid: {resolved}")

    candidates = []
    env_root = os.environ.get("AUTOUPLOADER_ROOT", "").strip()
    if env_root:
        candidates.append(Path(env_root))
    marker = Path(__file__).resolve().with_name("autouploader_root.txt")
    if marker.is_file():
        text = marker.read_text(encoding="utf-8").strip()
        if text:
            candidates.append(Path(text))
    candidates.append(Path(__file__).resolve().parents[1])

    for cand in candidates:
        resolved = cand.expanduser().resolve()
        if _is_valid_root(resolved):
            return resolved

    raise FileNotFoundError(
        "Could not locate AutoUploader installation root with an existing task queue "
        "(storage/resolve_projects/tasks). Set AUTOUPLOADER_ROOT or create "
        "autouploader_root.txt next to AutoUploaderBridge.py."
    )


def _get_resolve() -> Tuple[Any, Optional[str]]:
    """Safely detect the Resolve object inside Workspace > Scripts."""
    try:
        res = app.GetResolve()  # type: ignore[name-defined]
        if res is not None:
            return res, None
    except NameError:
        pass
    except Exception as exc:
        return None, f"app.GetResolve() failed: {exc}"

    if "resolve" in globals() and globals()["resolve"] is not None:
        return globals()["resolve"], None

    try:
        res = bmd.scriptapp("Resolve")  # type: ignore[name-defined]
        if res is not None:
            return res, None
    except NameError:
        pass
    except Exception as exc:
        return None, f"bmd.scriptapp('Resolve') failed: {exc}"

    return None, "No usable Resolve object exposed in this Python environment."


def _uri_to_path(uri_or_path: str) -> Path:
    if uri_or_path.startswith("file://"):
        parsed = urlparse(uri_or_path)
        p = unquote(parsed.path)
        if os.name == "nt" and p.startswith("/") and len(p) > 2 and p[2] == ":":
            p = p[1:]
        return Path(p)
    return Path(uri_or_path)


def process_pending_tasks(tasks_dir: Path, resolve=None, reports_dir: Optional[Path] = None, resolve_error: Optional[str] = None) -> int:
    from core.resolve_integration.resolve_api_compatibility import (
        inspect_resolve_object,
        save_capabilities_report,
    )
    from core.resolve_integration.resolve_task_manager import ResolveTaskManager

    mgr = ResolveTaskManager(tasks_dir)
    processed = 0
    for task_file in sorted(tasks_dir.glob("*.task.json")):
        task_data = json.loads(task_file.read_text(encoding="utf-8"))
        task_id = task_data["task_id"]
        if (tasks_dir / f"{task_id}.response.json").exists():
            continue

        op = task_data.get("operation")
        params = task_data.get("parameters") or {}
        version = None
        if resolve is not None and hasattr(resolve, "GetVersionString"):
            try:
                version = resolve.GetVersionString()
            except Exception:
                version = None

        try:
            if op == "DIAGNOSE_CAPABILITIES":
                res = inspect_resolve_object(resolve)
                if resolve_error and not res.get("resolve_available"):
                    res["error"] = resolve_error
                if reports_dir is not None:
                    save_capabilities_report(res, Path(reports_dir) / "resolve_capabilities.json")
                mgr.write_response(task_id, True, result=res, resolve_version=version)
            elif resolve is None:
                mgr.write_response(
                    task_id,
                    False,
                    error=resolve_error or "Resolve object not available.",
                    resolve_version=version,
                )
            elif op == "CONFIGURE_PROJECT":
                pm = resolve.GetProjectManager()
                if pm is None:
                    mgr.write_response(task_id, False, error="ProjectManager unavailable.", resolve_version=version)
                    processed += 1
                    continue

                name = str(params.get("project_name", "")).strip()
                if not name:
                    mgr.write_response(task_id, False, error="Project name is required.", resolve_version=version)
                    processed += 1
                    continue

                existing = pm.GetProjectListInCurrentFolder() if hasattr(pm, "GetProjectListInCurrentFolder") else []
                if isinstance(existing, list) and name in existing and not params.get("allow_modify_existing"):
                    mgr.write_response(
                        task_id,
                        False,
                        error=f"Project '{name}' already exists; refusing to modify without explicit confirmation.",
                        resolve_version=version,
                    )
                    processed += 1
                    continue

                if not params.get("confirm_create", True):
                    mgr.write_response(task_id, False, error="Project creation not confirmed.", resolve_version=version)
                    processed += 1
                    continue

                proj = pm.CreateProject(name)
                if not proj:
                    mgr.write_response(task_id, False, error=f"CreateProject('{name}') failed.", resolve_version=version)
                    processed += 1
                    continue

                desired = {
                    "timelineResolutionWidth": str(params.get("timeline_width", 1080)),
                    "timelineResolutionHeight": str(params.get("timeline_height", 1920)),
                    "timelineFrameRate": str(params.get("frame_rate", 29.97)),
                }
                for k, v in desired.items():
                    if not proj.SetSetting(k, v):
                        mgr.write_response(task_id, False, error=f"SetSetting('{k}', '{v}') returned False.", resolve_version=version)
                        processed += 1
                        break
                else:
                    actual = {k: str(proj.GetSetting(k)) for k in desired}
                    mismatches = {k: (desired[k], actual[k]) for k in desired if actual[k] != desired[k]}
                    if mismatches:
                        mgr.write_response(
                            task_id,
                            False,
                            error=f"Project settings verification failed: {mismatches}",
                            result={"actual_settings": actual},
                            resolve_version=version,
                        )
                    else:
                        mgr.write_response(
                            task_id,
                            True,
                            result={"project_name": name, "actual_settings": actual},
                            resolve_version=version,
                        )
            elif op == "IMPORT_OTIO":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject() if pm else None
                mp = proj.GetMediaPool() if proj else None
                if not mp:
                    mgr.write_response(task_id, False, error="MediaPool unavailable (no active project).", resolve_version=version)
                    processed += 1
                    continue

                otio_path = Path(str(params.get("otio_path", "")))
                if not otio_path.is_file():
                    mgr.write_response(task_id, False, error=f"OTIO file not found: {otio_path}", resolve_version=version)
                    processed += 1
                    continue

                doc = json.loads(otio_path.read_text(encoding="utf-8"))
                tl_name = doc.get("name") or otio_path.stem
                if not params.get("allow_duplicate", False) and hasattr(proj, "GetTimelineCount") and hasattr(proj, "GetTimelineByIndex"):
                    count = proj.GetTimelineCount() or 0
                    for idx in range(1, count + 1):
                        existing_tl = proj.GetTimelineByIndex(idx)
                        if existing_tl and existing_tl.GetName() == tl_name:
                            mgr.write_response(
                                task_id,
                                False,
                                error=f"Timeline '{tl_name}' already exists in project.",
                                resolve_version=version,
                            )
                            processed += 1
                            break
                    else:
                        pass
                    if (tasks_dir / f"{task_id}.response.json").exists():
                        continue

                # Validate referenced media paths
                for track in (doc.get("tracks", {}).get("children") or []):
                    for clip in (track.get("children") or []):
                        url = (clip.get("media_reference") or {}).get("target_url")
                        if url and not _uri_to_path(url).is_file():
                            mgr.write_response(
                                task_id,
                                False,
                                error=f"Referenced media file missing: {url}",
                                resolve_version=version,
                            )
                            processed += 1
                            break
                    if (tasks_dir / f"{task_id}.response.json").exists():
                        break
                if (tasks_dir / f"{task_id}.response.json").exists():
                    continue

                tl = mp.ImportTimelineFromFile(str(otio_path))
                if not tl:
                    mgr.write_response(task_id, False, error="ImportTimelineFromFile returned None.", resolve_version=version)
                else:
                    clips = tl.GetItemListInTrack("video", 1) or []
                    mgr.write_response(
                        task_id,
                        True,
                        result={"timeline_name": tl.GetName(), "video_clip_count": len(clips)},
                        resolve_version=version,
                    )
            elif op == "SUBMIT_RENDER":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject() if pm else None
                if not proj:
                    mgr.write_response(task_id, False, error="No active project.", resolve_version=version)
                    processed += 1
                    continue

                target_file = Path(str(params.get("target_file", "")))
                if target_file.exists():
                    mgr.write_response(
                        task_id,
                        False,
                        error=f"Refusing to overwrite existing render: {target_file}",
                        resolve_version=version,
                    )
                    processed += 1
                    continue

                if hasattr(proj, "SetCurrentRenderFormatAndCodec"):
                    proj.SetCurrentRenderFormatAndCodec("mp4", "H264")
                proj.SetRenderSettings({
                    "TargetDir": str(params.get("output_dir", "")),
                    "CustomName": str(params.get("output_name", "Resolve_Test_Render")),
                    "FormatWidth": int(params.get("timeline_width", 1080)),
                    "FormatHeight": int(params.get("timeline_height", 1920)),
                })
                job_id = proj.AddRenderJob()
                if not job_id:
                    mgr.write_response(task_id, False, error="AddRenderJob() failed.", resolve_version=version)
                else:
                    started = proj.StartRendering(job_id)
                    mgr.write_response(
                        task_id,
                        bool(started),
                        result={"render_job_id": job_id, "target_file": str(target_file)},
                        error=None if started else "StartRendering() returned False.",
                        resolve_version=version,
                    )
            elif op == "GET_RENDER_STATUS":
                pm = resolve.GetProjectManager()
                proj = pm.GetCurrentProject() if pm else None
                if not proj:
                    mgr.write_response(task_id, False, error="No active project.", resolve_version=version)
                    processed += 1
                    continue
                r_job_id = params.get("render_job_id")
                target_file = Path(str(params.get("target_file", "")))
                in_prog = bool(proj.IsRenderingInProgress())
                job_status = proj.GetRenderJobStatus(r_job_id) if (r_job_id and hasattr(proj, "GetRenderJobStatus")) else {}
                completed = (not in_prog) and target_file.is_file()
                mgr.write_response(
                    task_id,
                    True,
                    result={
                        "in_progress": in_prog,
                        "job_status": job_status,
                        "output_exists": target_file.is_file(),
                        "completed": completed,
                    },
                    resolve_version=version,
                )
            else:
                mgr.write_response(task_id, False, error=f"Unsupported operation: {op}", resolve_version=version)
        except Exception as exc:
            mgr.write_response(task_id, False, error=str(exc), resolve_version=version)
        processed += 1
    return processed


if __name__ == "__main__":
    root = resolve_autouploader_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    res_obj, res_err = _get_resolve()
    process_pending_tasks(
        root / "storage" / "resolve_projects" / "tasks",
        resolve=res_obj,
        reports_dir=root / "storage" / "resolve_projects" / "reports",
        resolve_error=res_err,
    )
