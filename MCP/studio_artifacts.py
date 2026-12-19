"""RT-Thread Studio build diagnostics, linked memory use and verified local firmware export.

Only the checked ELF and packaged GNU Arm tools are used. No build instructions,
project code, arbitrary commands or probe operations are accepted here.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import subprocess as sp
from tempfile import TemporaryDirectory

import studio_core as core

EXPORTS = core.HERE / "exports"
_MAX_BIN = 32 * 1024 * 1024
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SUMMARY = re.compile(
    r"\bBuild\s+(Finished|Failed|Canceled|Cancelled|Stopped)\b"
    r"(?:[.:\s]+(\d+)\s+errors?,\s*(\d+)\s+warnings?)?", re.I)
_LEVEL = re.compile(r"(?:^|:\s+)(fatal error|error|warning|note|致命错误|错误|警告|附注|备注)\s*[:：]\s*", re.I)
_LOCATION = re.compile(r"^(.+?):(\d+)(?::(\d+))?(?::\s*|$)")
_LINK_ERROR = re.compile(
    r"undefined reference to|multiple definition of|will not fit in region|"
    r"region .+? overflowed by|cannot find (?:-l|entry symbol|.+?: No such)|"
    r"cannot open (?:output file|linker script file)|no rule to make target|"
    r"cannot run program|not found in path|is not recognized as an internal|"
    r"unrecognized command.line option|找不到指定|没有那个文件或目录|未定义的引用", re.I)
_MESSAGES = (
    (r"No such file|file not found|找不到指定|没有那个文件或目录", "核对缺失文件、工程引用、头文件搜索路径和软件包是否已下载。"),
    (r"undefined reference|未定义的引用", "核对实现文件是否参与构建、组件宏是否生效和链接库顺序。"),
    (r"multiple definition|redefinition", "查找重复定义和重复编译的源文件，头文件中的全局声明可检查 extern。"),
    (r"overflowed|will not fit", "查看链接映射和各段容量，核对目标芯片、链接脚本与大数组。"),
    (r"cannot find -l", "检查库文件名、库目录和目标架构。"),
    (r"undeclared|implicit declaration|unknown type", "核对声明、包含的头文件以及相应条件编译宏。"),
    (r"expected|syntax error|unterminated|stray", "从首个报错位置和上一行检查括号、分号及条件编译。"),
    (r"no rule to make target", "检查构建目标和源文件路径，再刷新工程。"),
    (r"cannot run program|not found in path|not recognized as", "核对 Studio 选用的工具链路径和构建工具。"),
)


def _validate(project, configuration, limit):
    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    if not core.SAFE_NAME.fullmatch(project) or not core.SAFE_NAME.fullmatch(configuration):
        raise ValueError("Invalid Studio project or configuration name")
    info = core.project_info(project)
    if configuration not in info["configurations"]:
        raise ValueError("Unknown Studio build configuration")
    return Path(info["path"])


def _file(path, base):
    target = core.under(path, base)
    if (path != target or path.is_symlink() or path.is_junction() or not path.is_file()
            or path.stat().st_nlink != 1):
        raise ValueError("Expected an ordinary unlinked file inside the selected area")
    return path


def _source_location(line, base, configuration):
    if re.match(r"^(?:g?make|mingw32-make)(?:\.exe)?(?:\[\d+\])?:\s+\*\*\*",line,re.I): return {}
    match = _LOCATION.match(line)
    if not match:
        return {}
    path, ln, col = match.groups()
    path = path.strip(" '\"").replace("\\", "/")
    root = base.as_posix().rstrip("/") + "/"
    if path.casefold().startswith(root.casefold()):
        path = path[len(root):]
    elif path.startswith("../") and not path[3:].startswith("../"):
        path = path[3:]
    elif path.startswith("./"):
        path = path[2:]
    result = {"file":path[:300], "line":int(ln[:9])}
    if col:
        result["column"] = int(col[:9])
    return result


def _parse_log(text, base, configuration, limit):
    events, ignored, summary, exit_code, working, failed = [], 0, None, None, False, False
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _ANSI.sub("", raw.strip())
        if not line:
            continue
        if line.lower().startswith("[sample]"):
            ignored += 1
            continue
        if line.startswith("Exit:") and re.fullmatch(r"-?\d{1,11}", line[5:].strip()):
            exit_code = int(line[5:].strip())
            continue
        # A clean rebuild includes a successful Clean-only summary before the compile step.
        if re.search(r"\*{3,}.*\bbuild of configuration\b", line[:1024], re.I):
            working, summary = True, None
            continue
        match = _SUMMARY.search(line[:1024])
        if match:
            status, errors, warnings = match.groups()
            summary = {"message":line[:320], "errors":int(errors or 0), "warnings":int(warnings or 0)}
            failed |= status.lower() != "finished" or summary["errors"] > 0
            working = False
            continue
        line = line[:4096]
        level = _LEVEL.search(line)
        if level:
            word = level[1].lower()
            category = ({"note":"note", "备注":"note", "附注":"note",
                         "warning":"warning", "警告":"warning"}.get(word, "error"))
            message = line[level.end():]
        elif _LINK_ERROR.search(line) or re.search(r"^(?:.+[/\\])?(?:g?make|mingw32-make)(?:\.exe)?(?:\[\d+\])?:\s*\*\*\*",line,re.I):
            category = "error"
            message = _LOCATION.sub("", line, count=1)
        else:
            continue
        item = {"severity":category, "message":message[:500], "log_line":lineno}
        item.update(_source_location(line, base, configuration))
        for rule, hint in _MESSAGES:
            if re.search(rule, message, re.I):
                item["hint"] = hint
                break
        events.append(item)
    counts = Counter(x["severity"] for x in events)
    failed |= bool(counts["error"] or exit_code not in (None, 0))
    status = "failed" if failed else ("succeeded" if summary and not working else "unknown")
    answer = {"status":status, "build_ok":{"succeeded":True, "failed":False}.get(status),
              "exit_code":exit_code, "summary":summary, "ignored_sample_lines":ignored,
              "diagnostic_counts":dict(counts), "truncated":len(events) > limit}
    events.sort(key=lambda x: {"error":0,"warning":1,"note":2}[x["severity"]])
    answer["diagnostics"] = events[:limit]
    if failed and not counts["error"]:
        answer["hint"] = "构建返回失败。未解析到 GCC 的具体错误行，请检查日志末尾和 Studio 工作区状态。"
    return answer


def _desktop_build(project,configuration,base,limit,mcp_path):
    """Read only this project's workbench log. Never promote it to MCP provenance."""
    import time
    info=core.project_info(project)
    result={"source":"desktop","status":"unavailable","build_ok":None,"current_artifact":False}
    if not info.get("desktop_imported"):
        return dict(result,status="workspace_unverified")
    directory=core.DESKTOP
    for piece in (".metadata",".plugins","org.eclipse.cdt.ui"):
        directory=directory/piece
        if directory.is_symlink() or directory.is_junction():return dict(result,status="unsupported_directory")
        if not directory.is_dir():return result
    path=directory/(project+".build.log")
    if path.is_symlink() or path.is_junction() or not path.is_file():return result
    try:
        _file(path,core.DESKTOP)
        first=path.stat()
        if first.st_size>8*1024*1024:return dict(result,status="log_too_large")
        payload=path.read_bytes()
        second=path.stat()
        if (first.st_mtime_ns,first.st_size)!=(second.st_mtime_ns,len(payload)):
            return dict(result,status="in_progress")
        text=core.decode(payload)
        heads=list(re.finditer(r"(?im)^[ \t\d:.]*\*{3,}[ \t]*([^\r\n]*?)build of configuration (.+?) for project (.+?)[ \t]*\*{3,}",text))
        if not heads or heads[-1][3]!=project or heads[-1][2]!=configuration:
            return dict(result,status="no_matching_build")
        h=heads[-1]
        if "clean" in h[1].lower():return dict(result,status="clean_only")
        result.update(_parse_log(text[h.start():],base,configuration,limit))
        for event in result["diagnostics"]:event["log_line"]+=text.count("\n",0,h.start())
        result.update(log=str(path),mtime=time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(second.st_mtime)),
                      newer_than_mcp_log=not mcp_path.is_file() or second.st_mtime_ns>mcp_path.stat().st_mtime_ns,
                      note="此处仅解析 Studio 桌面控制台记录，不能凭控制台日志确认当前 ELF 或将它用于仿真。")
    except (OSError,ValueError):
        return dict(result,status="unavailable")
    return result

def diagnostics(project: str=core.DEMO, configuration: str="Debug", limit: int=15):
    """Interpret the latest MCP build log. 'ok' is the query result, 'build_ok' the build result."""
    with core.exclusive():
        base = _validate(project, configuration, limit)
        path = core.LOGS / f"build-{project}-{configuration}.log"
        result = {"ok":True, "project":project, "configuration":configuration, "log":str(path), "source":"mcp",
                  "desktop":_desktop_build(project,configuration,base,limit,path)}
        if not path.exists():
            return dict(result, status="not_built", build_ok=None, diagnostics=[],
                        current_artifact=False, hint="没有此配置的 MCP 构建日志，请先调用 studio_build。")
        _file(path, core.LOGS)
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("Build log exceeds the 32 MiB diagnostic limit")
        result.update(_parse_log(core.decode(path.read_bytes()), base, configuration, limit))
        result["current_artifact"] = False
        record=core.HERE/"state"/f"{project}-{configuration}.json"
        if record.is_file():
            latest=json.loads(record.read_text(encoding="utf-8"))
            if latest.get("project")!=project or latest.get("configuration")!=configuration:
                result.update(build_ok=None,status="unverified",hint="构建记录属于其它工程或配置。")
            elif latest.get("build_log_sha256") and core.file_sha256(path)!=latest["build_log_sha256"]:
                result.update(build_ok=None,status="unverified",hint="当前日志与最后一次构建记录不一致。")
            elif latest.get("status")=="failed":
                result.update(build_ok=False,status="failed",reason=latest.get("reason",[]))
            elif latest.get("status")=="started":
                result.update(build_ok=None,status="incomplete",hint="上一次构建尚未正常结束。")
        if result["build_ok"]:
            try:
                _, meta = core.checked_build(project, configuration)
            except (ValueError, OSError, RuntimeError):
                result["hint"] = "上次 MCP 构建日志显示成功，但源码或固件已无法对应。请先保存编辑器内容并通过 MCP 重新编译。"
                if result["desktop"].get("newer_than_mcp_log"):
                    result["hint"] += " 另检测到时间更晚的桌面构建记录，详见 desktop。"
                if core.is_sim_project(project) and configuration=="Debug":result["next_step"]="studio_verify(rebuild=true)"
            else:
                result["current_artifact"] = True
                result["build_time"] = meta.get("timestamp")
        return result


def _arm(name, *args):
    exe = core.tool_paths(("gcc",))["gcc"].with_name(f"arm-none-eabi-{name}.exe")
    run = sp.run([exe, *args], cwd=exe.parent, stdin=sp.DEVNULL, capture_output=True,
                 timeout=25, creationflags=core.NO_WINDOW)
    if run.returncode:
        raise RuntimeError(f"Studio {name} failed: {core.decode(run.stderr).strip()[:320]}")
    return core.decode(run.stdout)


def _sections(elf):
    raw = _arm("objdump","-h","-w",elf)
    chunks = []
    for line in raw.splitlines():
        row = line.split(None, 7)
        if len(row) != 8 or not row[0].isdigit():
            continue
        flags = set(row[7].replace(","," ").split())
        if "ALLOC" not in flags:
            continue
        size, vma, lma, offset = (int(v,16) for v in row[2:6])
        if size:
            chunks.append(dict(name=row[1], bytes=size, vma=vma, lma=lma, offset=offset,
                               load={"LOAD","CONTENTS"} <= flags))
    if not chunks or not any(s["load"] for s in chunks):
        raise ValueError("No loadable Arm sections were found")
    return chunks


def _largest(elf, limit):
    rows = {"code":[],"readonly":[],"ram":[]}
    for line in _arm("nm","-S","--defined-only",elf).splitlines():
        item = line.split(None,3)
        if len(item) != 4:
            continue
        addr, size, kind, name = item
        kind = kind.upper()
        group = "code" if kind in ("T","W") else "readonly" if kind == "R" else "ram" if kind in ("B","D","S","G","C") else None
        if group and int(size,16):
            rows[group].append(dict(name=name[:140], bytes=int(size,16), address=f"0x{int(addr,16):08x}"))
    return {k:sorted(v,key=lambda x: -x["bytes"])[:limit] for k,v in rows.items()}


def _regions(elf, chunks, meta):
    """Use map-defined ranges and account for both run addresses and initialized load bytes."""
    path = elf.with_suffix(".map")
    if not path.is_file():
        return [], "没有同名链接映射文件，仅报告 ELF 大小。"
    _file(path, elf.parent)
    if path.stat().st_size > 64 * 1024 * 1024:
        return [], "链接映射文件超过 64 MiB，未读取容量。"
    recorded = meta.get("map_hashes",{}).get(path.name)
    if recorded and recorded != core.file_sha256(path):
        return [], "映射文件已更改，未采信分区容量。"
    text = core.decode(path.read_bytes())
    _, sep, table = text.partition("Memory Configuration")
    table, sep2, rest = table.partition("Linker script and memory map")
    if not (sep and sep2):
        return [], "当前映射文件没有 GNU ld 的内存分区表。"
    # Compare the map's output sections to the current ELF before reporting capacities.
    outputs = {n:(int(a,16),int(b,16),int(c,16) if c else None)
               for n,a,b,c in re.findall(
                   r"^(\S+)\s+(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+)(?:\s+load address (0x[0-9a-fA-F]+))?",rest,re.M)}
    for s in chunks:
        value = outputs.get(s["name"])
        if (not value or value[:2] != (s["vma"],s["bytes"]) or
            (s["load"] and (value[2] if value[2] is not None else value[0]) != s["lma"])):
            return [], "映射文件和 ELF 的段布局不匹配，未采信分区容量。"
    result = []
    intervals = {(s["vma"],s["vma"]+s["bytes"]) for s in chunks}
    intervals.update((s["lma"],s["lma"]+s["bytes"]) for s in chunks if s["load"])
    matched = set()
    for line in table.splitlines():
        row = line.split()
        if len(row)<3 or row[0]=="*default*" or not all(v.startswith("0x") for v in row[1:3]):
            continue
        start, size = int(row[1],16), int(row[2],16)
        if size <= 0:
            continue
        covered, pos = 0, start
        for a,b in sorted(intervals):
            if a>=start and b<=start+size:
                matched.add((a,b))
                covered += max(0,b-max(a,pos))
                pos = max(pos,b)
        result.append({"name":row[0][:80], "origin":f"0x{start:08x}", "capacity_bytes":size,
                       "used_bytes":covered, "remaining_bytes":size-covered,
                       "used_percent":round(100*covered/size,2)})
    warning = None if matched==intervals else "存在无法归入链接分区的段，请结合 ELF 段表检查。"
    return result, warning


def _mkdir_checked(path):
    path.mkdir(exist_ok=True)
    if path.is_symlink() or path.is_junction() or not path.is_dir() or path.resolve()!=path:
        raise ValueError("Export folder must be an ordinary directory")


def _check_snapshot(project, configuration, elf, meta):
    now, info = core.checked_build(project, configuration)
    if now!=elf or info!=meta:
        raise ValueError("The build changed during inspection. Run studio_build and retry.")


def _export(project, configuration, elf, meta, identity, chunks, scope):
    loads = sorted((s for s in chunks if s["load"]), key=lambda x:x["lma"])
    base = loads[0]["lma"]
    end = base
    for item in loads:
        if item["lma"]<end:
            raise ValueError("Overlapping ELF load sections cannot be exported as a flat image.")
        end = item["lma"]+item["bytes"]
    if end-base > _MAX_BIN:
        raise ValueError("Sparse image spans more than 32 MiB. Use the linker or a bank-specific workflow.")
    location = EXPORTS
    _mkdir_checked(location)
    for part in (project,configuration):
        location = location/part
        _mkdir_checked(location)
    final = location/(identity["sha256"][:32]+"-"+meta["input_hash"][:24])
    if final.is_symlink() or final.is_junction():
        raise ValueError("Linked firmware export directories are not supported")
    with TemporaryDirectory(dir=location,prefix=".prepared-") as work:
        work = Path(work)
        staging = work/"image"
        staging.mkdir()
        bin_path = staging/(elf.stem+".bin")
        hex_path = staging/(elf.stem+".hex")
        roundtrip = work/"check.bin"
        _arm("objcopy","-O","binary",elf,bin_path)
        _arm("objcopy","-O","ihex",elf,hex_path)
        _arm("objcopy","-I","ihex","-O","binary",hex_path,roundtrip)
        if bin_path.stat().st_size != end-base or core.file_sha256(roundtrip)!=core.file_sha256(bin_path):
            raise RuntimeError("BIN size or Intel HEX round trip did not match")
        # A flat-file round trip alone cannot detect address shifts. Validate
        # every loadable byte against the ELF and every Intel HEX record at its LMA.
        image = bin_path.read_bytes()
        with elf.open("rb") as f:
            for item in loads:
                f.seek(item["offset"])
                start = item["lma"]-base
                if f.read(item["bytes"]) != image[start:start+item["bytes"]]:
                    raise RuntimeError("BIN content does not agree with ELF load sections")
        _check_hex(hex_path, image, base, loads)
        files = {p.name:{"bytes":p.stat().st_size, "sha256":core.file_sha256(p)} for p in (bin_path,hex_path)}
        manifest = {"schema":1, "project":project, "configuration":configuration, "scope":scope,
                    "elf_sha256":identity["sha256"], "input_sha256":meta["input_hash"],
                    "load_base":f"0x{base:08x}", "entry":identity["entry"], "files":files,
                    "validation":{"bin_matches_elf_sections":True, "hex_address_and_checksum":True,
                                  "hex_roundtrip_matches_bin":True}}
        index = staging/"manifest.json"
        index.write_text(json.dumps(manifest,indent=2,sort_keys=True,ensure_ascii=False)+"\n",
                         encoding="utf-8",newline="\n")
        _check_snapshot(project, configuration, elf, meta)
        expected = {**{name:row["sha256"] for name,row in files.items()},index.name:core.file_sha256(index)}
        reused = final.exists()
        if not reused:
            core.publish_directory(staging,final)   # Windows rename does not replace an existing directory.
        if not final.is_dir() or final.is_symlink() or final.is_junction() or final.resolve()!=final:
            raise FileExistsError("Export folder conflicts with existing destination")
        if {p.name for p in final.iterdir()}!=set(expected) or any(
                core.file_sha256(_file(final/name,final))!=sha for name,sha in expected.items()):
            raise FileExistsError("Exported contents conflict with the verified build. No existing file was replaced.")
        return {"directory":str(final), "manifest":str(final/"manifest.json"),
                "bin":str(final/bin_path.name), "hex":str(final/hex_path.name), "files":files,
                "load_base":manifest["load_base"], "checks":manifest["validation"], "reused":reused}


def _check_hex(path, image, origin, loads):
    upper, eof, covered = 0, False, bytearray(len(image))
    with path.open("r",encoding="ascii") as stream:
        for line in stream:
            if eof or not line.startswith(":"):
                raise ValueError("Malformed Intel HEX file")
            raw = bytes.fromhex(line[1:])
            if len(raw)<5 or len(raw)!=raw[0]+5 or sum(raw)%256:
                raise ValueError("Invalid Intel HEX record length or checksum")
            addr = int.from_bytes(raw[1:3],"big")
            kind, data = raw[3], raw[4:-1]
            if kind==0:
                a = upper+addr-origin
                b = a+len(data)
                if a<0 or b>len(image) or image[a:b]!=data or any(covered[a:b]):
                    raise ValueError("Intel HEX data is inconsistent with ELF load addresses")
                covered[a:b] = b"\1"*len(data)
            elif kind==1 and not data and not addr:
                eof = True
            elif kind in (2,4) and len(data)==2 and not addr:
                upper = int.from_bytes(data,"big") << (4 if kind==2 else 16)
            elif kind not in (3,5) or len(data)!=4 or addr:
                raise ValueError("Unsupported Intel HEX record")
    if (not eof or covered.count(1)!=sum(x["bytes"] for x in loads)
            or any(0 in covered[s["lma"]-origin:s["lma"]-origin+s["bytes"]] for s in loads)):
        raise ValueError("Incomplete Intel HEX image")


def firmware(project: str=core.DEMO, configuration: str="Debug", action: str="analyze", limit: int=8):
    """Inspect a verified ELF. Explicit export creates a content-addressed, local BIN/HEX pair."""
    if action not in ("analyze","export"):
        raise ValueError("action must be analyze or export")
    with core.exclusive():
        base = _validate(project, configuration, limit)
        elf, meta = core.checked_build(project, configuration)
        if elf.parent!=base/configuration or elf.suffix.lower()!=".elf":
            raise ValueError("Expected the checked build output in the selected configuration")
        _file(elf, base)
        identity = core.inspect_elf(elf)
        if (not re.fullmatch("[0-9a-f]{64}",meta.get("input_hash","")) or
                meta.get("elf_hashes",{}).get(elf.name)!=identity["sha256"]):
            raise ValueError("Run studio_build to bind the source and ELF before inspection.")
        raw = _arm("size","--format=berkeley",elf)
        line = re.search(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+[0-9a-fA-F]+\s+",raw,re.M)
        if not line:
            raise RuntimeError("Unexpected arm-none-eabi-size output")
        text,data,bss,total = map(int,line.groups())
        if total!=text+data+bss:
            raise RuntimeError("Inconsistent arm-none-eabi-size output")
        chunks = _sections(elf)
        regions, warning = _regions(elf, chunks, meta)
        simulation = core.is_sim_project(project)
        scope = "simulation_only" if simulation else "analysis_only_hardware_unverified"
        result = {"ok":True, "project":project, "configuration":configuration, "action":action,
                  "elf":identity, "build_time":meta.get("timestamp"), "scope":scope,
                  "usage_note":"Flash 按 text + data 计算，静态 RAM 按 data + bss 计算。各分区容量来自链接映射，空余值未扣运行时动态堆栈或预留区。",
                  "hardware_note":"仅供 QEMU 仿真，禁止直接烧录实板。" if simulation else "未核对开发板或烧录条件，没有连接硬件。",
                  "text_bytes":text, "data_bytes":data, "bss_bytes":bss, "flash_bytes":text+data,
                  "ram_bytes":data+bss, "regions":regions, "largest":_largest(elf,limit),
                  "sections":[{"name":s["name"][:100], "bytes":s["bytes"],
                               "run_address":f"0x{s['vma']:08x}",
                               "load_address":f"0x{s['lma']:08x}" if s["load"] else None}
                              for s in chunks[:64]], "section_count":len(chunks)}
        if warning:
            result["map_note"] = warning
        if action=="export":
            result["export"] = _export(project, configuration, elf, meta, identity, chunks, scope)
        _check_snapshot(project, configuration, elf, meta)
        return result
