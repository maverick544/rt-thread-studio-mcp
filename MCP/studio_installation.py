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


def studio_components(ide):
    """Presence checks shared by the binder, status and SDK/board previews. No tools run."""
    def usable(item, allow_dir=False):
        try:
            return (item.resolve(strict=True).is_relative_to(ide) and
                    ((allow_dir and item.is_dir()) or (item.is_file() and item.stat().st_size > 0)))
        except (OSError, RuntimeError):
            return False

    files = {
        "GUI": "studio.exe", "CLI": "eclipsec.exe", "JRE": "jre/bin/java.exe",
        "studio.ini": "studio.ini", "config.ini": "configuration/config.ini",
        "bundles.info": "configuration/org.eclipse.equinox.simpleconfigurator/bundles.info",
    }
    present = {key: usable(ide / rel) for key, rel in files.items()}
    plugins = ide / "plugins"
    present["CDT"] = any(usable(p, True) for p in plugins.glob("org.eclipse.cdt.managedbuilder.core_*"))
    databases = list(plugins.glob("org.rt-thread.studio.serial.putty_*/Firebird/DIAGNOSIS.FDB"))
    present["DIAGNOSIS.FDB"] = len(databases) == 1 and usable(databases[0])
    return present
