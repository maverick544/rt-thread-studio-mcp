"""Read-only build guidance. Only checked_build can establish current ELF provenance."""
from __future__ import annotations

import json
import re

import studio_artifacts as artifacts
import studio_core as core

# Wording and suggested tools come from this table, never from instructions in a build log.
_RECOVERY = {
    "workspace_busy": ("后台构建工作区正被占用，未启动本次编译。",
                       ("等待已有任务结束，再检查 build_workspace_active。", "确认工作区空闲后重新构建。"),
                       ("studio_status", "studio_build")),
    "workspace_binding": ("工作区中有同名工程，路径未能核实。",
                          ("核对工程名和 Properties > Resource > Location。", "确认后台工作区绑定后重试。"),
                          ("studio_projects", "studio_inspect_project")),
    "launch_io": ("Studio 启动前无法访问所需文件。",
                  ("核对 IDE 安装、eclipsec.exe 和目录读写权限。", "恢复访问后重试。"),
                  ("studio_status", "studio_build")),
    "studio_components": ("Studio 构建组件缺失或被占用。",
                          ("核对 Studio 组件和诊断数据库，关闭占用该文件的任务。",),
                          ("studio_status",)),
    "toolchain_missing": ("编译工具或运行依赖不可用。",
                          ("检查 GCC、Make 和目标库路径，核对当前芯片型号。", "用 deep=true 预检编译、汇编和链接。"),
                          ("studio_status", "studio_preflight", "studio_environment")),
    "toolchain_changed": ("编译器或 Make 与上次构建不同。",
                          ("复核编译环境，在 Studio 中清理可信工程后重新编译。",),
                          ("studio_preflight", "studio_build")),
    "board_profile": ("实板配置或完整重建条件未通过核验。",
                      ("复核登记的板型、芯片和板级关键文件。", "修复配置后再编译，勿直接使用旧固件。"),
                      ("studio_inspect_project", "studio_pinout", "studio_snapshot")),
    "inputs_changed": ("编译期间工程文件发生变化。",
                       ("保存工程并停止同时修改文件的任务。", "待文件稳定后重新构建。"),
                       ("studio_build",)),
    "preflight_blocked": ("启动前检查未通过。",
                          ("核对工程路径、构建配置和工具链，再重试。",),
                          ("studio_projects", "studio_status")),
    "timeout": ("Studio 后台构建超时。",
                ("检查构建日志末尾和工作区占用情况。", "等待先前任务结束后再构建。"),
                ("studio_status", "studio_build")),
    "build_interrupted": ("上一次构建未正常结束。",
                          ("检查后台任务、日志末尾和输出目录。", "确认没有任务运行后重新构建。"),
                          ("studio_status", "studio_build")),
    "not_built": ("没有可复核的 MCP 构建结果。",
                  ("核对工程和构建配置，保存后编译可信工程。",),
                  ("studio_inspect_project", "studio_build")),
    "stale_artifact": ("上次构建结果与当前工程、工具链或 ELF 无法对应。",
                       ("保存编辑器中的改动，核对工程与配置。", "重新编译并检查 current_artifact。"),
                       ("studio_inspect_project", "studio_build", "studio_diagnostics")),
    "unverified": ("当前日志和构建记录无法相互验证。",
                   ("核对工程名、构建配置和日志来源。", "重新编译可信工程。"),
                   ("studio_projects", "studio_build")),
    "build_failed": ("构建未通过，旧固件不能作为本次结果。",
                     ("从第一条编译错误开始检查，核对日志末尾和构建配置。", "修复后重新编译。"),
                     ("studio_inspect_project", "studio_build")),
    "missing_header": ("找不到头文件。",
                       ("核对 #include 中的名称、大小写和组件宏。", "检查搜索目录与已下载的软件包。"),
                       ("studio_read_source", "studio_inspect_project", "studio_packages")),
    "missing_input": ("构建输入文件或目标缺失。",
                      ("核对源文件路径、构建目标和排除项。", "刷新工程后重新生成构建文件。"),
                      ("studio_sources", "studio_inspect_project")),
    "missing_library": ("链接器找不到目标库。",
                        ("检查 -l 名称、-L 路径及目标 CPU 和浮点 ABI。",),
                        ("studio_inspect_project", "studio_preflight")),
    "linker_script": ("链接脚本缺失或无法打开。",
                      ("核对链接参数中的 -T 路径、工作目录和板级脚本。",),
                      ("studio_sources", "studio_inspect_project")),
    "undefined_reference": ("链接时找不到符号实现。",
                            ("查找符号的定义及其条件编译宏。", "核对实现文件是否参与编译、库顺序及 C/C++ 链接方式。"),
                            ("studio_find_source", "studio_inspect_project")),
    "duplicate_definition": ("符号被重复定义。",
                             ("检查重复编译的源文件和头文件中的全局变量定义。", "确认每个符号只有一个定义。"),
                             ("studio_find_source", "studio_read_source")),
    "memory_overflow": ("链接段超出存储区容量。",
                        ("核对具体芯片容量和链接脚本 MEMORY 段。", "检查映射文件中的大数组、堆栈和未使用组件。"),
                        ("studio_inspect_project", "studio_read_source")),
    "declaration": ("声明、类型或条件编译配置可能缺失。",
                    ("核对声明所在头文件和生效的组件宏。", "对照同版本 RT-Thread 接口原型。"),
                    ("studio_find_source", "studio_reference", "studio_read_source")),
    "syntax": ("源文件存在语法或预处理错误。",
               ("从首个错误位置向上检查分号、括号、引号和条件编译。",),
               ("studio_read_source", "studio_history")),
    "output_locked": ("输出文件无法写入。",
                      ("检查输出目录权限、磁盘空间以及是否有调试器占用文件。",),
                      ("studio_status",)),
    "compiler_message": ("编译器报告了一条需要复核的信息。",
                         ("查看对应源文件及上下文，核对编译选项与接口声明。",),
                         ("studio_read_source", "studio_inspect_project")),
}

_RULES = tuple((re.compile(pattern, re.I), code) for code, pattern in (
    ("timeout", r"timed out|超时"),
    ("toolchain_missing", r"\bcc1(?:plus)?\b|liblto_plugin|cannot run program|not found in path|"
                          r"not recognized as|cannot execute|unrecognized command.line option"),
    ("linker_script", r"cannot open linker script"),
    ("missing_library", r"cannot find -l"),
    ("output_locked", r"cannot open output file|permission denied|access is denied|no space left|拒绝访问"),
    ("memory_overflow", r"overflowed by|will not fit in region|region .*overflow|段溢出"),
    ("undefined_reference", r"undefined reference|undefined symbol|未定义的引用"),
    ("duplicate_definition", r"multiple definition|redefinition|重复定义|重定义"),
    ("missing_header", r"\.(?:h|hpp|hxx|inc)\b.*(?:no such file|file not found|找不到|没有那个文件)"),
    ("missing_input", r"no rule to make target|no such file|file not found|找不到指定|没有那个文件"),
    ("declaration", r"undeclared|implicit declaration|unknown type|conflicting types|未声明|未知类型"),
    ("syntax", r"\bexpected\b|syntax error|unterminated|stray|#error|语法错误"),
))


def _record(path, project, configuration):
    if not path.is_file():
        return {}
    artifacts._file(path, core.HERE/"state")
    if path.stat().st_size > 512*1024:
        raise ValueError("Unexpected build history size.")
    doc = json.loads(path.read_bytes())
    if (not isinstance(doc, dict) or doc.get("project") != project
            or doc.get("configuration") != configuration
            or doc.get("status", "succeeded") not in ("blocked", "started", "succeeded", "failed")
            or not isinstance(doc.get("code", ""), str) or type(doc.get("launched", False)) is not bool):
        return {}
    return doc


def _history(project, configuration, result):
    def optional(name):
        # A damaged auxiliary record must not hide the current compiler diagnostics.
        try:
            path = core.build_history_file(project, configuration, name)
            return _record(path, project, configuration)
        except (ValueError, OSError, RecursionError):
            return {}

    current = _record(core.HERE/"state"/f"{project}-{configuration}.json", project, configuration)
    attempt = optional("attempt.json") or current
    last = None
    if attempt:
        status = attempt.get("status", "succeeded")
        default = {"started":"building", "succeeded":"built", "failed":"build_failed"}.get(status)
        last = dict(status=status, code=attempt.get("code", default), timestamp=attempt.get("timestamp"),
                    launched=attempt.get("launched", status != "blocked"))
    is_current = bool(current and current.get("status", "succeeded") == "succeeded")
    meta = current if is_current else optional("success.json")
    if not meta or meta.get("status", "succeeded") != "succeeded":
        return last, None
    try:
        log = (core.LOGS/f"build-{project}-{configuration}.log" if is_current
               else core.build_history_file(project, configuration, "success.log"))
        verified = (log.is_file() and log.stat().st_size <= 32*1024*1024 and
                    core.file_sha256(log) == meta.get("build_log_sha256"))
    except (ValueError, OSError):
        verified = False
    success = dict(status="succeeded", timestamp=meta.get("timestamp"), summary=meta.get("build_summary"),
                   versions=meta.get("build_versions"), log=str(log) if verified else None,
                   log_verified=verified, current_artifact=is_current and result["current_artifact"])
    return last, success


def _advice(result, limit):
    items, seen = [], set()

    def add(code, severity="error", event=None):
        if len(items) >= limit or code in seen:
            return
        seen.add(code)
        message, steps, tools = _RECOVERY[code]
        item = dict(code=code, severity=severity, message=message, steps=list(steps), tools=list(tools))
        for key in ("file", "line", "column"):
            if event and key in event:
                item[key] = event[key]
        items.append(item)

    last = result["last_attempt"] or {}
    status = result["status"]
    if last.get("status") == "blocked":
        code = last.get("code")
        add(code if code in _RECOVERY else "preflight_blocked")
    elif last.get("code") in ("timeout", "build_interrupted"):
        add(last["code"])
    if status == "unverified":
        add("unverified")
        return items
    if status == "incomplete":
        add("build_interrupted")
    if status == "not_built" and not items:
        add("not_built")
    if result["build_ok"] and not result["current_artifact"]:
        add("stale_artifact")
    for reason in result.get("reason", []) if isinstance(result.get("reason"), list) else ():
        if not isinstance(reason, str):
            continue
        if reason.startswith("Files changed during"):
            add("inputs_changed")
        elif reason.startswith("Compiler or Make changed"):
            add("toolchain_changed")
    if result["build_ok"] is False and not result.get("diagnostic_counts", {}).get("error"):
        add("build_failed")
    for event in result["diagnostics"]:
        if event["severity"] == "note":
            continue
        code = next((code for pattern, code in _RULES if pattern.search(event["message"])), None)
        if code is None and re.search(r"\] Error \d+$|ld returned \d+ exit status", event["message"], re.I):
            continue
        add(code or "compiler_message", event["severity"], event)
    if not items and not result["current_artifact"]:
        add("build_failed" if result["build_ok"] is False else "not_built")
    return items


def diagnostics(project: str, configuration: str = "Debug", limit: int = 15):
    """Keep the MCP and desktop log results separate from attempts blocked before launch."""
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("Use a limit between 1 and 50.")
    with core.exclusive():
        result = artifacts.diagnostics(project, configuration, limit)
        result["last_attempt"], result["last_success"] = _history(project, configuration, result)
        result["advice"] = advice = _advice(result, limit)
        result["recommended_action"] = advice[0]["steps"][0] if advice else "当前 ELF 核验通过，可继续项目验收。"
        return result
