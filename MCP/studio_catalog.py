"""Read-only discovery for installed Studio SDKs, projects and packages."""
from __future__ import annotations
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess as sp
import winreg

import studio_core as core

REPOSITORY = core.IDE / "repo/Extract"
PACKAGE_INDEX = core.IDE / "platform/env_released/env-new/packages/packages"
IDENT = re.compile(r"[A-Za-z_][a-zA-Z_0-9]{0,119}")
PKG_IDENT = re.compile(r"[A-Za-z_][a-zA-Z_0-9-]{0,119}")
VARIANT = {"RT_USING_NANO", "RT_USING_SMART"}
COMPONENTS = (
    "RT_USING_DEVICE", "RT_USING_CONSOLE", "RT_USING_FINSH", "RT_USING_MSH",
    "RT_USING_MESSAGEQUEUE", "RT_USING_HEAP", "RT_USING_SEMAPHORE",
    "RT_USING_MUTEX", "RT_USING_MAILBOX", "RT_USING_EVENT", "RT_USING_PIN",
    "RT_USING_SERIAL", "RT_USING_I2C", "RT_USING_SPI", "RT_USING_PWM",
    "RT_USING_ADC", "RT_USING_SENSOR", "RT_USING_DFS", "RT_USING_LWIP",
)
NUMERIC_OPTIONS = (
    "RT_TICK_PER_SECOND", "RT_THREAD_PRIORITY_MAX", "RT_MAIN_THREAD_STACK_SIZE",
    "RT_MAIN_THREAD_PRIORITY", "FINSH_THREAD_STACK_SIZE", "FINSH_THREAD_PRIORITY",
    "IDLE_THREAD_STACK_SIZE", "RT_CONSOLEBUF_SIZE",
)
SOURCE_EXTENSIONS = {".c", ".h", ".cpp", ".cc", ".hpp", ".s", ".cxx", ".a", ".lib"}


def _plain(path):
    return not path.is_symlink() and not path.is_junction()


def _dirs(path):
    if not path.is_dir() or not _plain(path):
        return []
    return sorted((p for p in path.iterdir() if _plain(p) and p.is_dir()),
                  key=lambda p: p.name.casefold())


def _path(root, relative):
    """Never dereference a link/junction in the project or package index."""
    path = root
    for part in Path(relative).parts:
        if part in ("..", ".") or "/" in part or "\\" in part or ":" in part:
            raise ValueError("仅允许项目内的相对路径。")
        path = path / part
        if not _plain(path):
            raise ValueError("不读取链接目录或文件。")
    return path


def _text(file, size=2*1024*1024):
    if not _plain(file) or not file.is_file():
        return ""
    st = file.stat()
    if st.st_size > size or st.st_nlink != 1:
        raise ValueError("检查对象过大或含硬链接。")
    return core.decode(file.read_bytes())


def _project(project):
    if (not isinstance(project, str) or not core.SAFE_NAME.fullmatch(project)
            or re.fullmatch(r"(?:aux|nul|prn|con|com[1-9]|lpt[1-9])", project,re.I)):
        raise ValueError("工程名无效。")
    folder = _path(core.PROJECTS, project)
    for name in (".project", ".cproject"):
        p = _path(folder, name)
        if not p.is_file() or p.stat().st_nlink != 1:
            raise ValueError("未找到有效的 Studio 工程描述文件。")
    info = core.project_info(project)
    return Path(info["path"]), info


def _query(query, limit, maximum=40):
    if (not isinstance(query, str) or len(query)>100 or (query and not query.isprintable())
            or type(limit) is not int or not 1 <= limit <= maximum):
        raise ValueError(f"关键词应在 100 字以内，limit 范围为 1 至 {maximum}。")
    return query.strip().casefold()


def _ports():
    """Read the Windows COM-name map only. No device handles or line control."""
    names = set()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM",
                            0, winreg.KEY_READ) as key:
            for i in range(min(winreg.QueryInfoKey(key)[1], 256)):
                value = str(winreg.EnumValue(key, i)[1]).upper()
                if re.fullmatch(r"COM[1-9]\d{0,4}", value):
                    names.add(value)
        return sorted(names, key=lambda item: int(item[3:]))
    except FileNotFoundError:
        return []
    except OSError:
        return None


def _machines(terms, limit):
    """Read the ARM machine list, not the broader SDK compatibility declarations."""
    try:
        exe = core.tool_paths(("qemu",))["qemu"]
        trusted = _path(REPOSITORY, "Debugger_Support_Packages")
        if not exe.is_relative_to(trusted) or exe.name.lower() != "qemu-system-arm.exe":
            raise ValueError("Unexpected emulator location")
        core.under(exe, trusted)
        reply = sp.run([exe, "-machine", "help"], cwd=exe.parent, timeout=7,
                       stdin=sp.DEVNULL, capture_output=True, check=True, creationflags=core.NO_WINDOW)
        machines = []
        for line in core.decode(reply.stdout).splitlines():
            m = re.fullmatch(r"([A-Za-z0-9_-][\w.-]+)\s+(.+)", line.strip())
            if m and m[1] != "Supported" and all(t in line.casefold() for t in terms):
                machines.append(m[1])
        return {"matches":len(machines), "machines":machines[:limit],
                "more":len(machines) > limit, "method":"qemu-system-arm -machine help"}
    except (OSError, ValueError, sp.SubprocessError, KeyError):
        return {"matches":None, "machines":[], "note":"未能读取已配置的 ARM 模拟器机型。"}


def sdk(query: str="", limit: int=20):
    """Query installed package folders, chip IDs, virtual ARM machines and COM names."""
    terms = _query(query, limit).split()
    _path(core.IDE, "repo/Extract")
    inventory = {}
    selected, chips, unreadable = [], set(), 0
    for key, folder in (
        ("boards","Board_Support_Packages"), ("chips","Chip_Support_Packages"),
        ("debuggers","Debugger_Support_Packages"), ("toolchains","ToolChain_Support_Packages"),
    ):
        entries = []
        for vendor in _dirs(REPOSITORY / folder):
            for package in _dirs(vendor):
                for version in _dirs(package):
                    if not any(version.iterdir()):
                        continue
                    name = f"{vendor.name}/{package.name}/{version.name}"
                    entries.append(name)
                    if all(t in name.casefold() for t in terms):
                        selected.append(name)
                    if key != "chips":
                        continue
                    for file in version.glob("*.yaml"):
                        try:
                            # Extract simple chip identifiers only. Do not evaluate YAML tags or paths.
                            fields = re.findall(r"""(?im)^\s*(?:-\s*)?chip_name\s*:\s*['"]?([A-Za-z0-9_.+-]{2,75})['"]?\s*(?:#.*)?$""",
                                                _text(file, 16 * 1024 * 1024))
                            chips.update(fields)
                        except (OSError, ValueError):
                            unreadable += 1
        inventory[key] = entries[:40]
    sources = []
    for vendor in _dirs(REPOSITORY / "RT-Thread_Source_Code"):
        for version in _dirs(vendor):
            try:
                if _path(version, "include/rtdef.h").is_file():
                    sources.append(version.name)
                    if all(t in version.name.casefold() for t in terms):
                        selected.append("RT-Thread/" + version.name)
            except ValueError:
                unreadable += 1
    inventory["rtthread_sources"] = sources[:40]
    matches = sorted(c for c in chips if all(t in c.casefold() for t in terms))
    machines, ports = _machines(terms, limit), _ports()
    notes = ["磁盘目录反映本机 SDK 安装情况，工程使用的内核版本须单独检查。",
             "机型列表只说明 QEMU 可选择该模型，未验证全部外设。串口仅枚举 COM 名称。"]
    # Real orderable chip numbers may include a package/temperature suffix absent in the SDK.
    # Keep suggestions separate from exact results and do not infer pin compatibility.
    related = []
    if len(terms)==1 and not matches and re.fullmatch(r"(?:stm32)?[a-z]\d{3}[a-z0-9]{3,7}",terms[0]):
        part = terms[0] if terms[0].startswith("stm32") else "stm32"+terms[0]
        related = sorted(c for c in chips if part.startswith(c.casefold()))[:limit]
        if related:
            notes.append("仅前缀匹配，完整订货型号未命中，需核对引脚和封装。")
    if terms and not matches and machines["matches"]:
        notes.append("机型命中但本机 CSP 的 chip_name 未命中，不能据此判定已有实体板支持包。")
    if ports is None:
        notes.append("无法读取 Windows 串口名称表。")
    return {"ok": True, "query":query.strip(), "repository_present":REPOSITORY.is_dir(),
            "installed":inventory, "matching_packages":selected[:limit],
            "chip_index":{"total":len(chips), "matches":len(matches), "names":matches[:limit],
                          "more":len(matches) > limit, "unreadable":unreadable, "prefix_candidates":related},
            "qemu":machines, "serial_ports":ports, "notes":notes}


def _defines(text):
    """Extract unconditional object-like defines, including a normal header guard."""
    clean = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    lines = [line.strip() for line in clean.splitlines() if line.strip() and not line.lstrip().startswith("//")]
    guard = ""
    if len(lines) >= 2:
        match = re.fullmatch(r"#\s*ifndef\s+(\w+)", lines[0])
        if match and re.fullmatch(r"#\s*define\s+"+re.escape(match[1])+r"\s*", lines[1]):
            guard = match[1]
    values, conditional = {}, set()
    depth = 0
    for line in lines:
        if re.match(r"#\s*(?:if|ifdef|ifndef)\b", line):
            depth += 1
            continue
        if re.match(r"#\s*endif\b", line):
            depth = max(0, depth-1)
            continue
        m = re.match(r"#\s*(define|undef)\s+([a-zA-Z_]\w*)\b(?!\()(.*)$", line)
        if not m or m[2] == guard:
            continue
        if depth > int(bool(guard)):
            conditional.add(m[2])
        elif m[1] == "undef":
            values.pop(m[2], None)
        else:
            values[m[2]] = m[3].split("//",1)[0].strip()
    return values, conditional


def _integer(raw):
    m = re.fullmatch(r"\(?\s*(0[xX][0-9A-Fa-f]+|[0-9]{1,10})[lLuU]*\s*\)?", raw or "")
    if not m or len(m[1]) > 12:
        return None
    return int(m[1], 16 if m[1].lower().startswith("0x") else 10)


def _config(root):
    header, conditions = _defines(_text(_path(root, "rtconfig.h")))
    config = {}
    for line in _text(_path(root, ".config")).splitlines():
        m = re.fullmatch(r"CONFIG_([a-zA-Z0-9_-]+)=(y|m|n)", line.strip())
        if m:
            config[m[1]] = m[2] in ("y","m")
        off = re.fullmatch(r"# CONFIG_([a-zA-Z0-9_-]+) is not set", line.strip())
        if off:
            config[off[1]] = False
    return header, conditions, config


def _rt_version(root):
    values, _ = _defines(_text(_path(root, "rt-thread/include/rtdef.h")))
    for fields in (("RT_VERSION_MAJOR","RT_VERSION_MINOR","RT_VERSION_PATCH"),
                   ("RT_VERSION","RT_SUBVERSION","RT_REVISION")):
        parts = [_integer(values.get(k)) for k in fields]
        if None not in parts:
            return ".".join(map(str,parts))
    return None


def _build_path(raw, root, is_file):
    s = raw.strip().strip('"').replace("\\","/").replace("${ProjName}",root.name)
    for expr in ("${workspace_loc:/"+root.name, "${project_loc:/"+root.name):
        if s.startswith(expr+"/") and s.endswith("}"):
            s = s[len(expr)+1:-1]
        elif s == expr+"}":
            s = "."
    for alias in ("${ProjDirPath}","${project_loc}"):
        if s == alias:
            s = "."
        elif s.startswith(alias+"/"):
            s = s[len(alias)+1:]
    if s.startswith("../"):
        s = s[3:]  # CDT raw flags may be relative to the Debug/Release folder.
    if (not s or len(s)>210 or PureWindowsPath(s).anchor or ".." in s.split("/") or
            not re.fullmatch(r"[\w .+@/-]+", s)):
        return {"path":"<外部或未解析路径>", "present":None}
    try:
        target = _path(root, s)
        return {"path":s,"present":target.is_file() if is_file else target.is_dir()}
    except ValueError:
        return {"path":"<链接路径>", "present":None}


def _build(root, configuration):
    tree = core.read_xml(_path(root, ".cproject"))
    nodes = [e for e in tree.findall(".//configuration")
             if e.get("artifactName") and e.get("name") == configuration]
    if len(nodes)!=1:
        raise ValueError("构建配置不存在或名称不唯一。")
    options, defines, includes, scripts = {}, set(), [], []
    scalar = {"arm.target.family":"cpu", "arm.target.instructionset":"instructions",
              "arm.target.fpu.abi":"float_abi", "arm.target.fpu.unit":"fpu",
              "optimization.level":"optimization_selector"}
    def flag(symbol):
        name = symbol.strip().strip('"').split("=",1)[0]
        if IDENT.fullmatch(name):
            defines.add(name)
    for option in nodes[0].findall(".//option"):
        kind = option.get("valueType","")
        key = option.get("superClass","")
        raw = option.get("value","")
        vals = [v.get("value","") for v in option.findall("listOptionValue") if v.get("builtIn")!="true"]
        for suffix, label in scalar.items():
            if key.endswith("."+suffix) and re.fullmatch(r"[\w.-]{1,140}", raw):
                options[label] = raw.rsplit(".",1)[-1]
        if kind == "definedSymbols" or key.endswith(".defs"):
            for value in vals:
                flag(value)
        elif kind == "includePath" or key.endswith(".include.paths"):
            includes.extend(vals)
        elif key.endswith(".scriptfile"):
            scripts.extend(vals or ([raw] if raw else []))
        elif key.endswith((".other",".flags")):
            for option_type, data in re.findall(r'(?:^|\s)-([DIT])\s*("[^"]+"|\S+)', raw):
                if option_type == "D": flag(data)
                elif option_type == "I": includes.append(data)
                else: scripts.append(data)
            if key.endswith(".c.compiler.other"):
                options["c_options"] = re.findall(r"(?:^|\s)(-O(?:[0-3sgz]|fast)|-std=[\w+.-]+)(?=\s|$)", raw)[:5]
    def paths(items,is_file):
        mapped = [_build_path(s,root,is_file) for s in list(dict.fromkeys(items))[:48]]
        return list({p["path"]:p for p in mapped}.values())
    return {"configuration":configuration, **options, "defined_symbols":sorted(defines)[:70],
            "include_paths":paths(includes,False), "linker_scripts":paths(scripts,True),
            "truncated":len(defines)>70 or len(set(includes))>48 or len(set(scripts))>48}, defines


def inspect_project(project: str=core.DEMO, configuration: str="Debug"):
    """Inspect saved configuration without invoking the compiler, Kconfig, SCons or project scripts."""
    root, info = _project(project)
    if configuration not in info["configurations"]:
        raise ValueError("未知构建配置。")
    header, conditional, config = _config(root)
    build, compiler_defs = _build(root,configuration)
    flags = set(header) | compiler_defs | {k for k,v in config.items() if v}
    markers = sorted(VARIANT & flags)
    components = [k for k in COMPONENTS if k in flags]
    files = {name:_path(root,name).is_file() for name in
             ("rtconfig.h",".config","Kconfig","SConstruct","SConscript","rtconfig.py",
              "rt-thread/Kconfig","rt-thread/include/rtdef.h","rt-thread/tools/building.py","board/board_sim.c")}
    version = _rt_version(root)
    number = _integer(header.get("RT_VER_NUM"))
    configured = ".".join(str((number>>shift)&255) for shift in (16,8,0)) if number is not None else None
    warnings = []
    if version and configured and version != configured:
        warnings.append("内核头文件与 rtconfig.h 标注的版本不同，请先确认编译使用的头文件。")
    conflicts = sorted(k for k in (*VARIANT,*COMPONENTS) if k in config and
                       config[k] != (k in header or k in compiler_defs))
    if conflicts:
        warnings.append(".config 与已保存的宏不一致，检查配置保存及生成步骤。")
    conditional_markers = sorted(conditional.intersection(VARIANT))
    if len(markers) > 1:
        edition = "conflicting"
    elif markers:
        edition = "nano" if markers == ["RT_USING_NANO"] else "smart"
    elif (not conditional_markers and info["rtt_nature"] and files["rtconfig.h"] and version
          and not conflicts and (not configured or configured == version)
          and {"RT_USING_DEVICE","RT_USING_FINSH","RT_USING_HEAP"} <= flags):
        edition = "standard_candidate"
    else:
        edition = "undetermined"
    if edition != "standard_candidate":
        warnings.append("标准版证据不足或存在其他版本标记，需核对工程来源和实际构建配置。")
    if files["board/board_sim.c"]:
        warnings.append("发现仿真用 board_sim.c，不能据此确认实体板支持或直接烧录。")
    missing = [k for k in ("Kconfig","SConstruct","rtconfig.py","rt-thread/Kconfig","rt-thread/tools/building.py")
               if not files[k]]
    if missing:
        warnings.append("缺少部分 Kconfig / SCons 文件，不能假设完整图形配置或在线软件包流程可用。")
    if not build["linker_scripts"]:
        warnings.append("未从 CDT 配置解析到链接脚本，需结合生成的构建命令核对。")
    if any(p["present"] is False for k in ("include_paths","linker_scripts") for p in build[k]):
        warnings.append("有项目内头文件目录或链接脚本缺失。")
    settings = {k:_integer(header.get(k)) for k in NUMERIC_OPTIONS if _integer(header.get(k)) is not None}
    console = header.get("RT_CONSOLE_DEVICE_NAME","").strip('"')
    if re.fullmatch(r"(?:[lu]?uart|usart|vcom|usb|cdc|console|tty|virtio)[\w.-]{0,15}",console,re.I):
        settings["RT_CONSOLE_DEVICE_NAME"] = console
    return {"ok":True,"project":project,"rtt_nature":info["rtt_nature"],"build":build,
            "rtthread":{"source_version":version, "rtconfig_version":configured, "edition":edition,
                        "variant_markers":markers, "conditional_markers":conditional_markers,
                        "enabled_components":components, "settings":settings,"conflicts":conflicts,
                        "basis":"静态检查 rtdef.h、rtconfig.h、.config 与 CDT 宏，不能单独证明赛规合规。"},
            "files":files,"missing_config_inputs":missing,"warnings":warnings}


def _package_dirs():
    """Iterate the local index without following directories outside it."""
    pending = [PACKAGE_INDEX]
    while pending:
        base = pending.pop()
        if not _plain(base) or not base.is_dir():
            continue
        manifest = base/"package.json"
        if _plain(manifest) and manifest.is_file():
            yield base
        pending.extend(p for p in _dirs(base) if not p.name.startswith("."))


def _clean_string(value, cap=120):
    return " ".join(value.split())[:cap] if isinstance(value, str) else ""


def _version(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.+-]{1,48}",value):
        return value
    return ""


def _kconfig(file, index_versions):
    """Summarize static declarations, preserving which optional choice owns a dependency."""
    text = _text(file)
    out = {"present":bool(text), "rules":[], "not_in_manifest":[]}
    if not text:
        return out
    key = ""
    rules, choices = [], {}
    for raw in text.splitlines():
        line = raw.strip()
        m = re.fullmatch(r"(?:menu)?config\s+([\w-]+)",line)
        if m:
            key = m[1][:96]
            continue
        if line.startswith(("if ", "endif", "choice", "endchoice", "menu ", "endmenu")):
            key = ""
        if not key:
            continue
        ver = re.match(r'(?:bool|prompt)\s+"([vV]?\d+\.\d+(?:\.\d+)?(?:[a-zA-Z_.-]\w*)?|latest|master)"', line)
        if ver:
            choices[key] = ver[1]
        rule = re.match(r"(depends on|select|imply)\s+(.+)", line)
        if not rule:
            continue
        condition = " ".join(rule[2].split("#",1)[0].split())
        # Keep conditions and symbol names, not free-form help, URLs, prompts or quoted defaults.
        if re.fullmatch(r"[A-Za-z0-9_.!()|&<>= +\-]{1,144}", condition):
            rules.append({"for":key, "rule":rule[1]+" "+condition})
    for entry in rules:
        if entry["for"] in choices:
            entry["for"] = choices[entry["for"]]
    def norm(v):
        return re.sub(r"^v(?=\d)","",v.casefold())
    known = {norm(v) for v in index_versions}
    out.update(rules=rules[:10], more_rules=len(rules)>10,
               not_in_manifest=sorted({v for v in choices.values() if norm(v) not in known})[:12])
    return out


def _source_evidence(folders,name):
    """Look for actual source files, not empty placeholders or similarly named packages."""
    suffix = r"(?:-(?:latest|master|main|[vV]?\d+(?:\.\d+)*(?:[-+_.][\w.-]+)?))?"
    matches = [d for d in folders if re.fullmatch(re.escape(name)+suffix,d.name,re.I)]
    pending = matches.copy()
    budget = 3000
    while pending and budget:
        folder = pending.pop()
        for item in folder.iterdir():
            if budget == 0:
                break
            budget -= 1
            if not _plain(item) or item.name.startswith("."):
                continue
            if item.is_dir():
                pending.append(item)
            elif item.suffix.lower() in SOURCE_EXTENSIONS and item.is_file() and item.stat().st_size:
                return True
    return None if budget==0 else False


def packages(query: str, project: str=core.DEMO, limit: int=10):
    """Search Studio's local Env package index. No network, installation, or Kconfig execution."""
    needle = _query(query, limit, 25)
    if not needle:
        raise ValueError("请输入软件包名、宏、类别或功能关键词。")
    terms = needle.split()
    root, _ = _project(project)
    flags, conditional, config = _config(root)
    rtconfig_exists = (root/"rtconfig.h").is_file()
    source_roots = _dirs(_path(root, "packages"))
    _path(core.IDE,"platform/env_released/env-new/packages/packages")
    rows = []
    total = failed = 0
    for folder in _package_dirs():
        total += 1
        try:
            raw = json.loads(_text(folder/"package.json",512*1024))
            if not isinstance(raw, dict) or not isinstance(raw.get("site"),list):
                raise ValueError("Invalid manifest")
            name = _clean_string(raw.get("name"),90)
            symbol = _clean_string(raw.get("enable"))
            category = _clean_string(raw.get("category"),100)
            if not name or not PKG_IDENT.fullmatch(symbol):
                raise ValueError("Invalid package")
            desc = _clean_string(raw.get("description_zh"))
            english = _clean_string(raw.get("description"))
            keys = raw.get("keywords",[])
            keywords = " ".join(_clean_string(k,50) for k in keys[:30]) if isinstance(keys,list) else ""
            lookup = " ".join((name,symbol,desc,english,category,keywords)).casefold()
            if not all(t in lookup for t in terms):
                continue
            rank = (0 if needle in (name.casefold(),symbol.casefold()) else
                    1 if name.casefold().startswith(needle) else 2 if needle in name.casefold() else 3)
            versions = list(dict.fromkeys(ver for site in raw["site"] if isinstance(site,dict)
                                          if (ver:=_version(site.get("version")))))
            record = {"name":name,"enable":symbol,"category":category,"description":desc or english,
                      "license":_clean_string(raw.get("license"),36),"versions":versions[:15],
                      "more_versions":len(versions)>15}
            rows.append((rank,name.casefold(),folder,record,versions))
        except (ValueError,OSError,RecursionError):
            failed += 1
    rows.sort(key=lambda r:(r[0],r[1],str(r[2])))
    hits = []
    for position, (_, _, folder, record, versions) in enumerate(rows[:limit]):
        symbol = record["enable"]
        # No inference of "enabled" from a package directory or its mere presence in the index.
        defined = symbol in flags
        configured = config.get(symbol)
        enabled = defined if rtconfig_exists and symbol not in conditional and IDENT.fullmatch(symbol) else None
        if enabled is not None and configured is not None and enabled != configured:
            enabled = None
        base_symbol = symbol.replace("PKG_USING_","PKG_",1)
        selected = _version(flags.get(base_symbol+"_VER","").strip('"'))
        if not re.fullmatch(r"(?:latest|master|main|[vV]?[0-9]+(?:\.[0-9]+){1,4}(?:[-_.][\w.-]+)?)",selected):
            selected = ""
        try:
            evidence = _source_evidence(source_roots,record["name"])
        except OSError:
            evidence = None
        record["project"] = {"enabled":enabled,"in_rtconfig":defined if rtconfig_exists and IDENT.fullmatch(symbol) else None,
                             "dot_config":configured,"selected_version":selected or None,
                             "source_found":evidence}
        if position<3:
            try:
                record["kconfig"] = _kconfig(folder/"Kconfig", versions)
            except (ValueError,OSError):
                record["kconfig"] = {"present":None}
        hits.append(record)
    return {"ok":True,"project":project,"query":query.strip(),"index_present":PACKAGE_INDEX.is_dir(),
            "index_files":total,"unreadable":failed,"total_matches":len(rows),
            "more":len(rows)>limit,"items":hits,
            "configuration_present": (root/"Kconfig").is_file() and (root/"SConstruct").is_file(),
            "notes":["仅查本地索引。enabled 依据已保存的宏，source_found 仅检查工程 packages 下同名或版本目录的源文件或库。",
                     "前三项列出 Kconfig 静态条件，未求解依赖。not_in_manifest 表示选项存在但本地 package.json 缺少该版本。"]}
