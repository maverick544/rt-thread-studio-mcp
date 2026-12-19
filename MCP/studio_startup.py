"""Read-only GNU Arm ELF evidence for RT-Thread startup and FinSH tables.

The link map supplies input section levels only if its digest is still valid.
A table entry is not a trace of an executed function.
"""
from __future__ import annotations
import hashlib
import re
import studio_core as core
import studio_artifacts as artifacts
import studio_audit as audit

_MIB = 1024 * 1024
_MARKERS = ("rti_start", "rti_board_start", "rti_board_end", "rti_end")
_LEVELS = {"BOARD":"1", "CORE":"1.0", "SUBSYS":"1.1", "PLATFORM":"1.2", "PREV":"2",
           "DEVICE":"3", "COMPONENT":"4", "ENV":"5", "APP":"6", "FS":"6.0", "SECONDARY_CPU":"7"}
_NAMES = {v:"INIT_"+k+"_EXPORT" for k,v in _LEVELS.items()}
_SYMBOL = re.compile(r"^([0-9a-fA-F]{8}) (.{7}) \S+\s+([0-9a-fA-F]{8})\s+(\S{1,256})\s*$")
_INPUT = re.compile(r"(?m)^[ \t]+(\.rti_fn\.[0-9][0-9.a-z]{0,18}|FSymTab)"
                    r"(?:[ \t]*\r?\n)?[ \t]+0x([\da-fA-F]+)[ \t]+0x([\da-fA-F]+)[ \t]+([^\r\n]{1,512})$")
# Mask comments, strings, characters and directives before looking for simple registrations.
_C_SKIP = re.compile(r"//[^\n]*|/\*.*?(?:\*/|\Z)|\x22(?:\\.|[^\x22\\\n])*(?:\x22|$)|"
                     r"'(?:\\.|[^'\\\n])*(?:'|$)|^[ \t]*\#[^\n]*", re.S|re.M)
_MACRO = re.compile(r"\b(INIT_([A-Z_]{1,30})_EXPORT|MSH_CMD_EXPORT(?:_ALIAS)?|FINSH_FUNCTION_EXPORT(?:_ALIAS)?)"
                    r"\s*\(\s*([a-zA-Z_]\w{0,126})\s*([,)])(?:\s*([a-zA-Z_]\w{0,126})\s*,)?", re.ASCII)


def _registrations(text):
    text = _C_SKIP.sub(lambda x: " " + "\n" * x[0].count("\n"), text)
    pos, line = 0, 1
    for match in _MACRO.finditer(text):
        line += text.count("\n",pos,match.start())
        pos = match.start()
        macro, level, function, delimiter, alias = match.groups()
        if level and (level not in _LEVELS or delimiter != ")"): continue
        if macro.endswith("_ALIAS") and not alias: continue
        name = alias if macro.endswith("_ALIAS") else function
        yield dict(macro=macro, kind="init" if level else "command", name=name,
                   function=function, line=line, expected_level=_LEVELS.get(level))


def _scan(base):
    budget = [8*_MIB,0,1024]
    rows, visited = [], 0
    for folder in ("applications","board"):
        for p in audit._walk(base/folder,base,budget):
            if p.suffix.lower() not in {".c",".cc",".cpp",".cxx"}: continue
            if visited >= 1024 or budget[0] <= 0: return rows,visited,True
            visited += 1
            data = audit._read(p,base,budget,_MIB)
            if not data:
                if not audit._regular(p,base): budget[1] += 1
                continue
            for row in _registrations(core.decode(data).replace("\r\n","\n")):
                if len(rows)>=512: return rows,visited,True
                rows.append(dict(row,path=p.relative_to(base).as_posix()[:360]))
    return rows,visited,bool(budget[1])


def _inputs(data, expected):
    if not data or not expected or hashlib.sha256(data).hexdigest()!=expected: return [],False
    text=core.decode(data).replace("\r\n","\n")
    body=text.partition("Linker script and memory map")[2].partition("Cross Reference Table")[0]
    entries=[]
    for m in _INPUT.finditer(body):
        sec,addr,size,obj=m.groups()
        obj=obj.strip().replace("\\","/").removeprefix("./")
        if not re.fullmatch(r"[\w./ +-]{1,180}\.o",obj) or obj.startswith("/") or ".." in obj.split("/"):
            obj=None  # never use paths from linker output for file access
        entries.append((int(addr,16),int(size,16),sec,obj))
        if len(entries)>4096: raise ValueError("Too many input sections.")
    return entries,bool(body)


def _symbols(text):
    edges,objects,functions={},[],{}
    for line in text.splitlines():
        m=_SYMBOL.fullmatch(line)
        if not m: continue
        addr,flags,size,name=m.groups()
        addr,size=int(addr,16),int(size,16)
        if name in {"__rt_init_start","__rt_init_end","__fsymtab_start","__fsymtab_end"} and not size:
            if name in edges: raise ValueError("Ambiguous ELF table boundary.")
            edges[name]=addr
        elif flags.endswith("F"):
            functions.setdefault(addr & ~1, set()).add(name)
        elif flags.endswith("O") and name.startswith(("__fsym_","__rt_init_")):
            objects.append((addr,size,name))
        if len(objects)>8192 or len(functions)>100000: raise ValueError("Too many ELF symbols.")
    return edges,sorted(objects),functions


def _read_image(image, sections, address, size):
    for s in sections:
        delta=address-s["vma"]
        if s["load"] and 0<=delta and delta+size<=s["bytes"]:
            offset=s["offset"]+delta
            if 0<=offset and offset+size<=len(image): return image[offset:offset+size]
    return b""


def _table(kind, symbols, image, sections, inputs):
    edges,objects,functions=symbols
    init=kind=="init"
    stem="__rt_init_" if init else "__fsymtab_"
    start,end=edges.get(stem+"start"),edges.get(stem+"end")
    result=dict(status="unavailable",entries=[],markers=[],skipped=0)
    if start is None or end is None or not 0<=start<=end or end-start>65536 or start%4 or end%4:
        return result
    result.update(start=f"0x{start:08x}",end=f"0x{end:08x}",status="empty" if start==end else "complete")
    cursor=start
    bounds={}
    widths=set()
    for addr,size,symbol in objects:
        if not start<=addr<end or not symbol.startswith(stem if init else "__fsym_"): continue
        if addr!=cursor: result["status"]="partial"
        widths.add(size)
        cursor=addr+size
        if cursor>end or addr%4 or size not in ((4,8) if init else (8,12,16)):
            result["skipped"]+=1
            continue
        name=symbol[len(stem) if init else len("__fsym_"):]
        if init and size==8: name=name.removeprefix("desc_")
        blob=_read_image(image,sections,addr,size)
        pointer=int.from_bytes(blob[-4:],"little")
        candidates=functions.get(pointer & ~1,set())
        if not blob or not pointer or not candidates or (init and name not in candidates):
            result["skipped"]+=1
            continue
        if not init or size==8:
            label=_read_image(image,sections,int.from_bytes(blob[:4],"little"),len(name)+1)
            if label!=name.encode("utf-8")+b"\0":
                result["skipped"]+=1
                continue
        fn=name if name in candidates else (next(iter(candidates)) if len(candidates)==1 else None)
        row=dict(name=name,symbol=symbol,address=f"0x{addr:08x}",
                 function=fn,entry=f"0x{pointer & ~1:08x}")
        matches=[(sec,obj) for a,n,sec,obj in inputs if a<=addr and cursor<=a+n
                 and sec.startswith(".rti_fn." if init else "FSymTab")]
        if len(matches)==1:
            sec,obj=matches[0]
            row.update(input_section=sec,object=obj)
            if init:
                level=sec.removeprefix(".rti_fn.")
                row.update(level=level,level_macro=_NAMES.get(level))
        if init and name in _MARKERS:
            bounds[name]=addr
            result["markers"].append(name)
        else:
            result["entries"].append(row)
    if cursor!=end or result["skipped"] or len(widths)>1: result["status"]="partial"
    if init and start!=end:
        if tuple(result["markers"])!=_MARKERS: result["status"]="partial"
        else:
            for row in result["entries"]:
                at=int(row["address"],16)
                row["marker_interval"]=("board" if bounds["rti_board_start"]<at<bounds["rti_board_end"]
                                         else "components" if bounds["rti_board_end"]<at<bounds["rti_end"]
                                         else "outside")
    return result


def _match(row, table):
    found=[t for t in table["entries"] if t["name"]==row["name"] or
           (row["kind"]=="command" and t["name"]=="__cmd_"+row["name"])]
    if len(found)!=1:
        return "not_seen" if not found and table["status"] in ("complete","empty") else "uncertain"
    linked=found[0]
    if linked["function"]!=row["function"]: return "check_function"
    if linked.get("marker_interval")=="outside": return "check_marker_interval"
    if row["kind"]=="init" and row["expected_level"]!=linked.get("level"):
        return "check_level" if "level" in linked else "level_unknown"
    if linked.get("object") and linked["object"]!=row["path"].rsplit(".",1)[0]+".o": return "check_object"
    return "name_matched"


def startup(project:str=core.DEMO,configuration:str="Debug",limit:int=20)->dict:
    """Read RT-Thread initialization levels and FinSH registrations in a verified Arm ELF."""
    if type(limit) is not int or not isinstance(project,str) or not isinstance(configuration,str):
        raise ValueError("Invalid arguments.")
    with core.exclusive():
        base=artifacts._validate(project,configuration,limit)
        elf,meta=core.checked_build(project,configuration)
        if elf.parent!=base/configuration or elf.suffix.lower()!=".elf": raise ValueError("Unexpected ELF.")
        artifacts._file(elf,base)
        if elf.stat().st_size>32*_MIB: raise ValueError("ELF larger than 32 MiB.")
        identity=core.inspect_elf(elf)
        with elf.open("rb") as f: image=f.read(32*_MIB+1)
        if len(image)!=identity["bytes"]: raise ValueError("ELF changed or too large.")
        sha=hashlib.sha256(image).hexdigest()
        if sha!=identity["sha256"] or sha!=meta["elf_hashes"].get(elf.name):
            raise ValueError("ELF changed. Rebuild and retry.")
        sections=artifacts._sections(elf)
        symbols=_symbols(artifacts._arm("objdump","-t",elf))
        path=elf.with_suffix(".map")
        raw=audit._read(path,elf.parent,[16*_MIB,0,1],16*_MIB)
        inputs,verified=_inputs(raw,meta.get("map_hashes",{}).get(path.name))
        tables={k:_table(k,symbols,image,sections,inputs) for k in ("init","command")}
        source,visited,incomplete=_scan(base)
        for row in source: row["status"]=_match(row,tables[row["kind"]])
        source.sort(key=lambda s:s["status"]=="name_matched")
        review=sum(s["status"]!="name_matched" for s in source)
        warnings=[]
        if not verified: warnings.append("缺少可核验的 GNU 链接映射，不能确认 .rti_fn 等级和目标文件。")
        if incomplete: warnings.append("源码扫描范围受限，可能漏掉登记宏。")
        if review: warnings.append("有登记宏需要核对。检查条件编译、源文件排除、链接脚本 KEEP 和组件配置。")
        for kind,table in tables.items():
            if table["status"]!="complete": warnings.append(f"{kind} 表为空、无法定位或未能完整解析，不能据此判断功能缺失。")
            entries=table["entries"]
            if kind=="init" and any(t.get("marker_interval")=="outside" for t in entries):
                warnings.append("有初始化记录在常规哨兵区间外，请核对该版本内核的启动遍历范围。")
            if verified and any("input_section" not in t for t in entries):
                warnings.append(f"{kind} 表中有登记项无法对应到唯一映射段。")
            table.update(count=len(entries),entries=entries[:limit],more=len(entries)>limit)
        artifacts._check_snapshot(project,configuration,elf,meta)
        return dict(ok=True,project=project,configuration=configuration,elf_sha256=sha,map_verified=verified,
                    initialization=tables["init"],finsh=tables["command"],sources_scanned=visited,
                    source_count=len(source),source_matches=source[:limit],more=len(source)>limit,
                    review_count=review,warnings=warnings,
                    note="按 ELF 表地址列出可核对的函数指针，初始化数量不含边界哨兵。源码只查 applications 和 board 中的常用直接登记宏，不展开条件编译。链接结果不能证明函数执行、初始化成功或命令可用。")
