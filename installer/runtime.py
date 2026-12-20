"""Install only the files named by the source package and verify the local stdio server."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile

from changes import Change, digest, encode, metadata, read
from formats import Problem, ensure
from profiles import SKILL, SOURCE, ordinary

sys.path.insert(0, str(SOURCE / "MCP"))
import configure
import client_config

LOCK = SOURCE / "installer/tested.lock"
MANIFEST = "installer/payload.json"
RECORD = ".rtthread-installer.json"
HISTORY = ".rtthread-undo.json"


def package():
    """A checkout may already contain credentials, logs or builds. Never copy its directory tree."""
    index = read(SOURCE / MANIFEST)
    entries = metadata(index, {})
    required = {"install.cmd", "installer/install.py", "installer/tested.lock", "installer/yaml.lock",
                "MCP/server.py", "MCP/configure.py", "MCP/studio_installation.py", "MCP/sdk-catalog.json",
                "MCP/studio_environment.py", "MCP/studio_board.py", "MCP/studio_evidence.py",
                "docs/guide.zh-CN.html", "docs/guide.zh-CN.pdf", f"skills/{SKILL}/SKILL.md",
                f"skills/{SKILL}/scripts/studio_mcp.py", "examples/morse-beacon/demo.py"}
    ensure(required.issubset(entries), "安装清单缺少必需文件，请完整解压 GitHub ZIP。")
    files = {MANIFEST: index}
    for name, checksum in entries.items():
        rel = PurePosixPath(name)
        ensure(not rel.is_absolute() and str(rel) == name and ".." not in rel.parts and
               "\\" not in name and ":" not in name and name.startswith(
                   ("installer/", "MCP/", "skills/", "examples/morse-beacon/", "examples/clients/", "docs/"))
               or name in ("install.cmd", "LICENSE", "NOTICE", "requirements.txt", "tools/check_board_elf.py"),
               "安装清单含有不支持的路径。")
        data = read(SOURCE / name)
        ensure(data is not None, f"文件缺失，请先完整解压：{name}")
        if name.endswith(".cmd"):
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        ensure(digest(data) == checksum, f"文件校验不通过，请使用完整、未改动的 GitHub ZIP：{name}")
        files[name] = data
    return files


def run(args, task, timeout=300, *, work=None):
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    for key in list(env):
        if key.startswith("UV_") and key not in {
                "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "UV_NO_CONFIG", "UV_HTTP_TIMEOUT",
                "UV_HTTP_RETRIES", "UV_OFFLINE"}:
            env.pop(key)
    try:
        result = subprocess.run(args, cwd=work or SOURCE, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise Problem(task + "超时。请确认网络和目录权限后重试。") from None
    if result.returncode:
        # Do not echo arbitrary config, index URLs, environment variables or tool output.
        detail = result.stderr.lower()
        hint = ""
        if any(key in detail for key in (b"download", b"offline", b"network", b"request", b"connect")):
            hint = " 请确认允许访问 PyPI，联网后重新运行。"
        if b"hash mismatch" in detail:
            hint = " 依赖包摘要不匹配，请核对原始文件及下载源。"
        elif b"access is denied" in detail or b"permission denied" in detail:
            hint = " 请退出占用文件的客户端，并检查目录写入权限。"
        raise Problem(f"{task}失败（退出码 {result.returncode}）。{hint}")
    return result.stdout


def pip(uv, python, lock, extra=()):
    run([uv, "--no-config", "pip", "install", "--python", python, "--index-url",
         "https://pypi.org/simple", "--require-hashes", "--only-binary", ":all:", "--no-deps",
         "--link-mode", "copy", *extra, "-r", lock], "准备锁定版本的 Python 依赖", 600)


def yaml_support(boot, uv):
    lock = SOURCE / "installer/yaml.lock"
    target = boot / ("yaml-" + digest(lock.read_bytes())[:16])
    ordinary(target)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=boot, prefix="yaml-install-") as new:
            staged = Path(new) / "site"
            pip(uv, sys.executable, lock, ["--target", staged])
            staged.rename(target)
    sys.path.insert(0, str(target))
    import yaml
    ensure(yaml.__version__ == "6.0.3" and Path(yaml.__file__).resolve().is_relative_to(target),
           "本地 YAML 解析器不匹配，请检查 Tools 目录。")


def runtime_plan(root, ide, files):
    ordinary(root)
    ensure(root != root.parent and not root.is_relative_to(ide) and not ide.is_relative_to(root),
           "请将服务安装到独立的空目录，与 Studio 安装目录分开。")
    marker = root / RECORD
    original = read(marker)
    state = metadata(original, {})
    if original is None:
        ensure(not root.exists() or (root.is_dir() and not any(root.iterdir())),
               "安装目录已有其他文件。请选择空目录，或选用本安装器创建的已有目录。")
    else:
        ensure(state.get("format") == 1 and Path(state["root"]) == root and isinstance(state["files"], dict),
               "安装记录与目标目录不符。")
        ensure(Path(state["ide"]) == ide, "此目录已绑定到另一份 Studio，请为新版本另选目录。")
    ensure(root == SOURCE or not (root.is_relative_to(SOURCE) or SOURCE.is_relative_to(root)),
           "请在解压目录之外选择固定安装目录。")
    before = state.get("files", {})
    ensure(before.keys() <= files.keys(), "此版本移除了原服务或技能文件。请从旧目录运行安装器撤销接入，再用新目录安装。")
    expected = {"format": 1, "root": str(root), "ide": str(ide),
                "files": {name: digest(data) for name, data in files.items()}}
    changes = [Change(marker, original, encode(expected))]
    for name, data in files.items():
        target = root / name
        old = read(target)
        ensure(old is None or old == data or digest(old) == before.get(name),
               f"安装文件已被手动修改，请保留本地文件或另选目录：{name}")
        if old != data:
            changes.append(Change(target, old, data))
    return [change for change in changes if change.before != change.after]


def provision(root, ide, emit, check):
    home = root / "MCP"
    py = home / ".venv/Scripts/python.exe"
    ordinary(py.parent)
    options = [py, "-I", "-B", "-X", "utf8", home / "configure.py", "--ide", ide]
    config = json.loads(run([*options, "--check-only"], "检查 Studio 绑定与模板"))
    if check:
        ensure(config["configured"], "缺少 IDE 路径绑定，请重新安装。")
    else:
        run(options, "绑定 Studio 路径")
    emit("正在通过 stdio 调用 studio_status 和 studio_projects…")
    probe = root / f"skills/{SKILL}/scripts/studio_mcp.py"
    raw = run([py, "-I", "-B", "-X", "utf8", probe, "--home", home, "--timeout", "90",
               "discover", "studio_create_project", "studio_edit_source", "studio_verify",
               "studio_environment", "studio_bringup", "studio_create_board", "studio_flash", "studio_serial",
               "studio_evidence","studio_preflight","studio_sdk_job","studio_snapshot","studio_resources"],
              "MCP 启动与工具发现", 110, work=root)
    info = json.loads(raw)
    results = info.get("results", {})
    status = results.get("studio_status", {})
    projects = results.get("studio_projects", {})
    ensure(status and status.get("ok") and Path(status["studio"]) == ide,
           "Studio 或工具链自检失败。请核对正式安装的 Studio 2.3.1、注册信息和支持包。")
    ensure(info.get("ok") and info.get("count", 0) >= 43 and not info.get("missing")
           and not info.get("errors") and Path(projects["projects_root"]) == root / "Projects",
           "工具清单或工程目录核验失败，尚未接入客户端。")
    demo = json.loads(run([py, "-I", "-B", "-X", "utf8", root / "examples/morse-beacon/demo.py",
                           "--min-cycles", "2"], "离线波形核对", 60, work=root))
    ensure(demo.get("ok"), "示例波形未通过校验。")
    if status.get("missing_tools"):
        emit("基础 Studio 已就绪。缺少的工具可用 studio_environment 按目标配置。")
    return {"tools": info["count"], "studio": status["studio_version"],
            "ready": status.get("ready", {}), "missing_tools": status.get("missing_tools", []),
            "projects": str(root / "Projects"), "template_files": config["template_files"]}
