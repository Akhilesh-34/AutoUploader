import base64
import subprocess
from pathlib import Path
from typing import Any, Dict

from core.cleanup import cleanup_is_allowed, validate_cleanup_targets
from core.logger import get_logger

logger = get_logger("autouploader.cleanup")


class CleanupError(Exception):
    """Raised when safe cleanup cannot proceed."""


def move_to_recycle_bin(file_path: Path) -> None:
    """Move a file to the Windows Recycle Bin using PowerShell -EncodedCommand."""
    p = Path(file_path).resolve()
    if not p.is_file():
        raise CleanupError(f"Cannot recycle missing file: {p}")

    target = str(p).replace("'", "''")
    ps_script = (
        "$ErrorActionPreference = 'Stop'; "
        "Add-Type -AssemblyName Microsoft.VisualBasic; "
        f"[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile('{target}', "
        "'OnlyErrorDialogs', 'SendToRecycleBin')"
    )
    encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            text=True,
            timeout=30,
            shell=False,
            check=False,
        )
    except FileNotFoundError as exc:
        raise CleanupError("PowerShell executable not found; cannot move file to Recycle Bin.") from exc
    except OSError as exc:
        raise CleanupError(f"Failed to launch PowerShell for Recycle Bin: {exc}") from exc

    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise CleanupError(f"Failed moving {p} to Recycle Bin: {err}")

    if p.exists():
        raise CleanupError(f"Recycle Bin reported success, but file still exists on disk: {p}")


def safe_cleanup_job(
    db,
    job_id: int,
    raw_root: Path,
    final_root: Path,
    enabled: bool = True,
    confirmation_granted: bool = False,
    keep_thumbnails: bool = False,
) -> Dict[str, Any]:
    """Move raw and edited files to Recycle Bin ONLY after verified YouTube upload."""
    job = db.get_job(job_id)
    if not job:
        raise CleanupError(f"Job {job_id} not found.")

    if not job["upload_verified"] or not job["youtube_video_id"] or not job["youtube_url"]:
        raise CleanupError("Refusing cleanup: YouTube upload or URL is not verified.")

    if not cleanup_is_allowed(bool(job["upload_verified"]), enabled, confirmation_granted):
        db.record_cleanup_result(job_id, "SKIPPED", raw_deleted=bool(job["raw_deleted"]), final_deleted=bool(job["final_deleted"]))
        return {"raw_deleted": bool(job["raw_deleted"]), "final_deleted": bool(job["final_deleted"]), "cleanup_status": "SKIPPED"}

    raw_deleted = bool(job["raw_deleted"])
    final_deleted = bool(job["final_deleted"])
    raw_candidate = None if raw_deleted else job["source_path"]
    final_candidate = None if final_deleted else job["final_path"]

    logger.info(
        "Cleanup diagnostics job=%s raw_root=%s final_root=%s source_path=%s final_path=%s",
        job_id, raw_root, final_root, job["source_path"], job["final_path"]
    )

    try:
        targets = validate_cleanup_targets(raw_candidate, final_candidate, raw_root, final_root)
    except ValueError as exc:
        db.record_cleanup_result(job_id, "FAILED", raw_deleted=raw_deleted, final_deleted=final_deleted)
        raise CleanupError(str(exc)) from exc

    errors = []
    if not raw_deleted:
        if not raw_candidate or not Path(raw_candidate).is_file():
            errors.append(f"Raw file missing: {raw_candidate}")
    if not final_deleted:
        if not final_candidate or not Path(final_candidate).is_file():
            errors.append(f"Final file missing: {final_candidate}")

    src_resolved = Path(job["source_path"]).resolve() if job["source_path"] else None
    fin_resolved = Path(job["final_path"]).resolve() if job["final_path"] else None

    moved_any = False
    for target in targets:
        try:
            move_to_recycle_bin(target)
            moved_any = True
            if src_resolved and target == src_resolved:
                raw_deleted = True
            if fin_resolved and target == fin_resolved:
                final_deleted = True
        except Exception as exc:
            errors.append(str(exc))

    if not keep_thumbnails and "thumbnail_path" in job.keys() and job["thumbnail_path"]:
        thumb = Path(job["thumbnail_path"])
        if thumb.is_file():
            try:
                thumb.unlink(missing_ok=True)
            except OSError:
                pass

    if errors or not (raw_deleted and final_deleted):
        status = "PARTIAL_CLEANUP" if (moved_any or raw_deleted or final_deleted) else "FAILED"
        db.record_cleanup_result(job_id, status, raw_deleted=raw_deleted, final_deleted=final_deleted)
        raise CleanupError(f"{status}: {'; '.join(errors) or 'Incomplete cleanup'}")

    db.record_cleanup_result(job_id, "COMPLETED", raw_deleted=raw_deleted, final_deleted=final_deleted)
    logger.info("Safely recycled files for verified job %s (COMPLETED)", job_id)
    return {"raw_deleted": raw_deleted, "final_deleted": final_deleted, "cleanup_status": "COMPLETED"}
