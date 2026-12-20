"""Prepare all requested clients, test the server and then commit one reversible batch."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from changes import Change, commit, digest, encode, exclusive, metadata, read, receipt, undo_change
from deployment import deploy
from formats import Problem, ensure, merge
from profiles import CLIENTS, SKILL, destinations, find_ide, local, normalize_ide, ordinary
from runtime import (HISTORY, RECORD, client_config, configure, package, provision, runtime_plan,
                     yaml_support)
from studio_installation import registered_studios


def skill_payload(files, home):
    start = f"skills/{SKILL}/"
    copied = {k[len(start):]: v for k, v in files.items() if k.startswith(start)}
    script = "scripts/studio_mcp.py"
    needle = "BOUND_HOME = None"
    code = copied[script].decode("utf-8")
    ensure(code.count(needle) == 1, "此版本 Skill 未能绑定服务路径。")
    copied[script] = code.replace(needle, "BOUND_HOME = " + repr(str(home))).encode("utf-8")
    doc = copied["SKILL.md"].decode("utf-8")
    py = home / ".venv/Scripts/python.exe"
    note = (f"本机安装器已将此技能绑定到 `{home}`。脚本入口可使用 `{py}`，"
            "无需另装 Python 或设置环境变量。此副本忽略 RTTHREAD_MCP_HOME，显式 --home 仍然优先。")
    # Section titles may be edited or translated. Bind after the introduction
    # without changing the YAML front matter or relying on a particular title.
    intro, heading, rest = doc.partition("\n## ")
    ensure(heading, "技能说明缺少正文标题，无法写入本机服务路径。")
    copied["SKILL.md"] = (intro.rstrip() + "\n\n" + note + "\n" + heading + rest).encode("utf-8")
    return copied


def profile_plan(target, home, skill, history):
    path = local(target.config, "客户端配置文件")
    ordinary(local(target.skill, "Skill 文件夹"))
    ensure(target.name == "portable" or all(not item.is_relative_to(home.parent)
           and not home.parent.is_relative_to(item) for item in (path, target.skill)), "请将服务目录和客户端目录分开。")
    # A shared Skill file is recorded once, under whichever VS Code profile
    # wrote it. The latest receipt for that exact path wins across both profiles.
    shared = {"copilot", "vscode"}
    skill_hosts = shared if target.name in shared else {target.name}
    known = {}
    for event in history:
        for item in event:
            key = item["key"]
            if item["host"] in skill_hosts and key != "config" and key in skill:
                dest = target.skill / key
                if Path(item["path"]) == dest:
                    known[dest] = item["new"]
    try:
        before = read(path)
        snippet = client_config.render(target.format, home, planned=True)
        data = merge(target.format, before or b"", snippet)
        edits = {"config": Change(path, before, data)}
        if target.skill.is_dir() and target.skill / "SKILL.md" not in known:
            ensure(all(entry.is_dir() or entry.relative_to(target.skill).as_posix() in skill
                       for entry in target.skill.rglob("*")), "同名 Skill 中已有其他文件。")
        for name, payload in skill.items():
            dest = target.skill / name
            old = read(dest)
            ensure(old is None or old == payload or digest(old) == known.get(dest),
                   f"同名 Skill 文件已有不同内容：{dest}")
            edits[name] = Change(dest, old, payload)
    except Problem as exc:
        raise Problem(f"{CLIENTS[target.name]}（{path}）\n{exc}") from None
    return {k: change for k, change in edits.items() if change.before != change.after}


def undo(root, targets, history, raw, allowed, names, emit):
    ensure(history and read(root / RECORD), "此目录没有可撤销的客户端接入记录。")
    event = history[-1]
    agents = list(dict.fromkeys(row["host"] for row in event))
    ensure(not names or set(agents) == set(names),
           "最近一次变更涉及 " + ", ".join(agents) + "。请核对后撤销整个批次。")
    emit("正在核对最近一次变更，保留工程、工作区和本地运行环境…")
    edits = []
    for row in reversed(event):
        host, key = row["host"], row["key"]
        ensure(host in targets and (key == "config" or key in allowed), "撤销记录含未知目标。")
        t = targets[host]
        path = t.config if key == "config" else t.skill / key
        edits.append(undo_change(row, local(path, "客户端路径")))
    ensure(len(set(c.path for c in edits)) == len(edits), "撤销记录有重复位置。")
    commit([*edits, Change(root / HISTORY, raw, encode(history[:-1]))])
    return {"ok": True, "mode": "undo", "agents": agents, "changed": len(edits), "root": str(root)}


def execute(mode, names, root, ide=None, profile_root=None, emit=lambda _: None):
    ensure(mode in ("install", "check", "dry-run", "undo"), "未知安装方式。")
    ensure(os.name == "nt" and sys.version_info >= (3, 12), "请在 Windows 上运行 install.cmd。")
    ensure((names or mode == "undo") and all(name in CLIENTS for name in names),
           "请至少选择一个客户端或选择通用导出。")
    ensure(len(names) == len(set(names)), "客户端不能重复选择。")
    root = local(root, "安装目录")
    ordinary(root)
    boot = local(os.getenv("RTT_BOOT"), "工具目录")
    uv = local(os.getenv("RTT_UV"), "uv 路径")
    ensure(uv.is_file() and uv.parent == boot, "请从 install.cmd 启动安装程序。")
    ensure(not root.is_relative_to(boot) and not boot.is_relative_to(root), "请将服务目录和工具目录分开。")
    with exclusive(boot):
        emit("正在校验安装包和目标目录…")
        files = package()
        skill = skill_payload(files, root / "MCP")
        targets = destinations(root, profile_root)
        history_raw = read(root / HISTORY)
        history = metadata(history_raw, [])
        if mode == "undo":
            return undo(root, targets, history, history_raw, skill, names, emit)
        ensure(str(root).isascii(), "Studio 旧版工具链无法可靠编译含中文的工程路径。"
               "请将服务目录改为英文短路径，例如 D:\\RTThreadStudioMCP。解压和客户端目录可含中文。")
        if ide is None:
            ide = metadata(read(root / RECORD), {}).get("ide") or find_ide()
        ensure(ide, "没有检测到 RT-Thread Studio，请选择含 studio.exe 的 IDE 文件夹。")
        ide = normalize_ide(ide)
        try:
            configure.check_ide(ide)
            configure.check_template()
        except (ValueError, OSError) as error:
            raise Problem("Studio 支持包或项目模板不完整。\n" + str(error)[:300]) from None
        ensure(ide in registered_studios(), "Windows 未识别此安装位置。请选择正式安装且已注册的 Studio IDE 目录。")
        runtime_changes = runtime_plan(root, ide, files)
        if "deepseek" in names:
            emit("正在准备 DeepSeek 配置格式检查…")
            yaml_support(boot, uv)
        emit("正在检查所选配置、同名服务和 Skill…")
        edits, records, clients = [], [], {}
        planned, unique = {}, {}
        for host in names:
            target = targets[host]
            plan = planned[host] = profile_plan(target, root / "MCP", skill, history)
            clients[host] = {"config": str(target.config), "skill": str(target.skill), "changes": 0}
            for key, item in plan.items():
                if item.path in unique:
                    # Copilot and VS Code Local share the same personal Skill folder.
                    ensure(key != "config" and unique[item.path] == item, "所选客户端的写入路径冲突。")
                    continue
                unique[item.path] = item
                clients[host]["changes"] += 1
                edits.append(item)
                records.append(receipt(item, host, key))
        result = {"ok": True, "mode": mode, "root": str(root), "ide": str(ide),
                  "agents": clients, "changed": 0, "planned": len(edits)}
        if mode == "dry-run":
            return result
        if mode == "check":
            ensure(not runtime_changes, "本地安装缺失或版本不符，请重新安装。")
            pending = [CLIENTS[host] for host in names if clients[host]["changes"]]
            ensure(not pending, "以下客户端缺少服务或 Skill：" + "、".join(pending))
        with deploy(root, runtime_changes, uv, emit, check=mode == "check"):
            result.update(provision(root, ide, emit, check=mode == "check"))
            # A client may have rewritten its settings while dependencies downloaded.
            for name in names:
                latest = profile_plan(targets[name], root / "MCP", skill, history)
                ensure(latest == planned[name],
                       "安装期间客户端修改了文件。请退出相关客户端后重新运行。")
            if edits:
                emit("服务自检通过，正在接入所选客户端…")
                commit([*edits, Change(root / HISTORY, history_raw, encode([*history, records]))])
                result["changed"] = len(edits)
        return result


def message(error):
    if isinstance(error, Problem):
        return str(error)
    if isinstance(error, OSError):
        return "无法访问本地文件，请检查目录、权限或占用情况。" + str(error)[:300]
    return f"安装记录或组件无法读取（{type(error).__name__}），请核对安装包和目录。"
