import os
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None

DEFAULT_RESOLVE_PATHS = [
    Path(r"C:\Program Files\Blackmagic Design\DaVinci Resolve\Resolve.exe"),
    Path(r"C:\Program Files (x86)\Blackmagic Design\DaVinci Resolve\Resolve.exe"),
]


def _read_registry_info() -> Dict[str, Optional[str]]:
    if winreg is None:
        return {"version": None, "edition": None, "install_location": None}

    uninstall_roots = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    ]
    for root_path in uninstall_roots:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_path) as root_key:
                subkey_count = winreg.QueryInfoKey(root_key)[0]
                for idx in range(subkey_count):
                    sub_name = winreg.EnumKey(root_key, idx)
                    with winreg.OpenKey(root_key, sub_name) as sub_key:
                        try:
                            display_name = str(winreg.QueryValueEx(sub_key, "DisplayName")[0])
                        except OSError:
                            continue
                        if "DaVinci Resolve" in display_name:
                            version = None
                            install_loc = None
                            try:
                                version = str(winreg.QueryValueEx(sub_key, "DisplayVersion")[0])
                            except OSError:
                                pass
                            try:
                                install_loc = str(winreg.QueryValueEx(sub_key, "InstallLocation")[0])
                            except OSError:
                                pass
                            edition = "Studio" if "Studio" in display_name else "Free"
                            return {
                                "version": version,
                                "edition": edition,
                                "install_location": install_loc,
                            }
        except OSError:
            continue
    return {"version": None, "edition": None, "install_location": None}


def detect_resolve(extra_paths: Optional[List[Path]] = None) -> Dict[str, Any]:
    """Safely detect DaVinci Resolve installation on Windows without assuming scripting support."""
    reg = _read_registry_info()
    candidates = list(extra_paths or []) + list(DEFAULT_RESOLVE_PATHS)
    if reg.get("install_location"):
        candidates.insert(0, Path(reg["install_location"]) / "Resolve.exe")

    exe_path: Optional[Path] = None
    for cand in candidates:
        if cand.is_file():
            exe_path = cand
            break

    installed = exe_path is not None
    version = reg.get("version")
    return {
        "installed": installed,
        "edition": reg.get("edition") or ("Unknown" if installed else None),
        "version": version,
        "executable_path": str(exe_path) if exe_path else None,
        "version_confirmed": bool(installed and version),
        "scripting_assumed": False,
    }
