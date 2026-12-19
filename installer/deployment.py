"""Stage dependencies before updating a live installation. Keep projects and workspace intact."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import sys
import tempfile
import uuid

from changes import Change, commit, digest, read
from formats import Problem, ensure
from profiles import ordinary
from runtime import LOCK, RECORD, pip, run


def versions_match(uv, python, lock):
    """Check the full set of pinned packages, including dependencies not imported at startup."""
    required = dict(re.findall(r"^([\w.-]+)==([^\s]+)", lock.decode("ascii"), re.M))
    ensure("mcp" in required and "pydantic" in required, "服务依赖清单不完整。")
    if not python.is_file():
        return False
    try:
        rows = json.loads(run([uv, "--no-config", "pip", "list", "--python", python,
                               "--format", "json"], "核验已安装的依赖"))
        installed = {row["name"].lower(): row["version"] for row in rows}
        if not required.items() <= installed.items():
            return False
        run([uv, "--no-config", "pip", "check", "--python", python], "检查 Python 依赖")
        return True
    except (Problem, OSError):
        return False


@contextmanager
def deploy(root, changes, uv, emit, check=False):
    home = root / "MCP"
    env = home / ".venv"
    interpreter = Path("Scripts/python.exe")
    stamp = home / "state/installer-lock.sha256"
    before = read(stamp)
    lock = LOCK.read_bytes()
    wanted = digest(lock).encode("ascii")
    ordinary(env / "Scripts")
    existing = (root / RECORD).is_file()
    ready = before == wanted and versions_match(uv, env / interpreter, lock)
    if check:
        ensure(ready and not changes, "本地运行环境与安装包不符，请重新运行安装。")
        yield
        return
    if ready and not changes:
        yield
        return
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".stage-") as scratch:
        staged = Path(scratch) / "env"
        if not ready:
            emit("正在准备独立 Python 环境和锁定的依赖包…")
            run([uv, "--no-config", "venv", "--no-project", "--relocatable",
                 "--python", sys.executable, staged], "创建隔离 Python 环境")
            pip(uv, staged / interpreter, LOCK)
            ensure(versions_match(uv, staged / interpreter, lock), "新环境中的依赖与版本清单不符。")
        emit("正在部署服务、示例、Skill 和可重开的安装程序…")
        edits = list(changes)
        if before != wanted:
            edits.append(Change(stamp, before, wanted))
        previous = None
        swapped = False
        commit(edits)
        try:
            if not ready:
                if env.exists():
                    ensure(existing and env.is_dir(), "目标位置已有未识别的 Python 环境。")
                    # Never delete an existing environment. Keep a previous copy
                    # on dependency updates so locally added packages are recoverable.
                    candidate = home / (".previous-venv-" + uuid.uuid4().hex[:12])
                    env.rename(candidate)
                    previous = candidate
                staged.rename(env)
                swapped = True
            yield
        except BaseException as error:
            # A new install may remain staged for retry, without changing a client.
            # Upgrades must restore all previous managed runtime files.
            if existing:
                try:
                    if swapped:
                        env.rename(staged)
                    if previous is not None:
                        previous.rename(env)
                    commit([Change(c.path, c.after, c.before) for c in reversed(edits) if c.before != c.after])
                except (OSError, Problem):
                    raise Problem("无法自动恢复原服务，请先退出客户端并核查服务目录及 MCP 下的旧环境。") from error
            raise
