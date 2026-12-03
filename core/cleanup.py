"""
Safety gate for post-upload cleanup.

This module deliberately refuses to delete anything unless the database record
says the YouTube upload was verified. Actual recycle-bin support and the
user-confirmation UI will be connected in the publishing phase.
"""
from pathlib import Path

def cleanup_is_allowed(upload_verified: bool, enabled: bool, confirmation_granted: bool):
    return bool(upload_verified and enabled and confirmation_granted)

def validate_cleanup_targets(raw_path, final_path, raw_root, final_root):
    """Ensure deletion targets are files inside the configured managed folders."""
    targets = []
    for candidate, root in ((raw_path, raw_root), (final_path, final_root)):
        if not candidate:
            continue
        path = Path(candidate).resolve()
        base = Path(root).resolve()
        if not path.is_file():
            continue
        if base not in path.parents:
            raise ValueError(f"Refusing to delete a file outside its configured folder: {path}")
        targets.append(path)
    return targets
