"""Shared read-only Windows registration lookup for the installer and studio_status."""
from pathlib import Path
import re
import sys


def _registered_locations():
    if sys.platform != "win32":
        return
    import winreg
    for scope in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(scope, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                                    0, winreg.KEY_READ | view) as base:
                    for i in range(winreg.QueryInfoKey(base)[0]):
                        try:
                            with winreg.OpenKey(base, winreg.EnumKey(base, i)) as key:
                                label = winreg.QueryValueEx(key, "DisplayName")[0]
                                if not re.match(r"RT[- ]?Thread\s*Studio", label, re.I):
                                    continue
                                path = Path(winreg.QueryValueEx(key, "InstallLocation")[0].strip('"'))
                                version = str(winreg.QueryValueEx(key, "DisplayVersion")[0])
                                if path.is_absolute() and not path.drive.startswith("\\\\") and version:
                                    yield path, version
                        except (OSError, TypeError, ValueError, AttributeError):
                            continue
            except OSError:
                continue


def registered_studios():
    candidates = {}
    for folder, version in _registered_locations():
        for path in (folder, folder / "IDE"):
            try:
                if (path / "studio.exe").is_file() and (path / "eclipsec.exe").is_file():
                    resolved = path.resolve(strict=True)
                    if not resolved.drive.startswith("\\\\"):
                        candidates.setdefault(resolved, version)
                    break
            except OSError:
                continue
    return candidates
