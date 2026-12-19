"""Windows paths for Studio and the explicitly selected user-level MCP clients."""
from __future__ import annotations

from dataclasses import dataclass
import os
import hashlib
from pathlib import Path
import shutil
import sys

from formats import ensure, Problem

SOURCE = Path(__file__).resolve().parent.parent
SKILL = "rt-thread-studio"
CLIENTS = {
    "codex": "Codex",
    "claude": "Claude Code",
    "cursor": "Cursor",
    "copilot": "VS Code · Copilot",
    "deepseek": "DeepSeek Harness",
    "vscode": "VS Code · Local",
    "portable": "通用导出",
}


@dataclass(frozen=True)
class Target:
    name: str
    config: Path
    skill: Path
    detected: bool = False

    @property
    def format(self):
        return "claude" if self.name == "portable" else self.name


def local(path, label):
    ensure(path and str(path).strip(), f"请选择{label}。")
    path = Path(path)
    ensure(path.is_absolute() and not path.drive.startswith("\\\\") and ".." not in path.parts
           and not any(part.endswith((" ", ".")) or ":" in part for part in path.parts[1:]),
           f"{label}须为本地绝对路径。")
    return path


def ordinary(path):
    """Reject redirected destinations, including broken links and NTFS junctions."""
    for part in (path, *path.parents):
        ensure(not part.is_symlink() and not part.is_junction(), f"请使用非链接的本地目录或文件：{part}")
    if path.exists() and path.is_file():
        ensure(path.stat().st_nlink == 1, f"请先核对有多个硬链接的文件：{path}")


def default_root():
    local_app = local(os.environ.get("LOCALAPPDATA"), "本地应用目录")
    default = local_app / "RTThreadStudioMCP"
    if str(default).isascii():
        return default
    # Older Studio Make/GCC cannot find headers in a non-ASCII project tree.
    # Keep the suggested fallback distinct per user. The GUI shows it before writing.
    suffix = hashlib.sha256(str(local_app).lower().encode("utf-8")).hexdigest()[:10]
    return Path(local_app.anchor) / ("RTThreadStudioMCP-" + suffix)


def destinations(root, profile_root=None):
    isolated = profile_root is not None
    person = local(profile_root if isolated else Path.home(), "用户目录")

    def base(key, fallback):
        return Path(os.getenv(key) or fallback) if not isolated else fallback

    codex = base("CODEX_HOME", person / ".codex")
    shared = base("AGENTS_HOME", person / ".agents")
    legacy = codex / "skills" / SKILL
    codex_skill = legacy if legacy.exists() else shared / "skills" / SKILL
    claude = base("CLAUDE_CONFIG_DIR", person / ".claude")
    custom = not isolated and bool(os.getenv("CLAUDE_CONFIG_DIR"))
    cursor = person / ".cursor"
    code = base("APPDATA", person / "AppData/Roaming") / "Code/User"
    dsh = base("DSH_HOME", person / ".dsh")
    copilot = base("COPILOT_HOME", person / ".copilot")
    export = root / "Agent"
    rows = [("codex", codex / "config.toml", codex_skill, codex, "codex"),
            ("claude", (claude if custom else person) / ".claude.json", claude / "skills" / SKILL,
             claude, "claude"),
            ("cursor", cursor / "mcp.json", cursor / "skills" / SKILL, cursor, "cursor"),
            ("copilot", copilot / "mcp-config.json", copilot / "skills" / SKILL, copilot, "copilot"),
            ("deepseek", dsh / "profiles/desktop/cordis.patch.yml", dsh / "skills" / SKILL, dsh, "dsh"),
            ("vscode", code / "mcp.json", copilot / "skills" / SKILL, code, "code"),
            ("portable", export / "mcp.json", export / "skills" / SKILL, export, "")]
    return {name: Target(name, conf, skill, bool(cmd and (directory.is_dir() or conf.is_file()
            or (not isolated and shutil.which(cmd))))) for name, conf, skill, directory, cmd in rows}


def normalize_ide(folder):
    path = local(folder, "Studio 安装目录")
    if not (path / "studio.exe").is_file() and (path / "IDE/studio.exe").is_file():
        path /= "IDE"
    ensure((path / "studio.exe").is_file(), "找不到 studio.exe，请选择已安装的 Studio 或其 IDE 文件夹。")
    return local(path.resolve(strict=True), "Studio 安装目录")


def find_ide():
    """Prefer a registered copy of the tested version."""
    if sys.platform != "win32":
        return None
    from studio_installation import registered_studios
    copies = registered_studios()
    return next((path for path, version in copies.items() if version == "2.3.1"), next(iter(copies), None))
