"""Read-only evidence for Eclipse CDT source participation in a Studio build.

Do not execute make, SCons, shell commands or any project files. A retained
section is different from a linker LOAD entry or an object on disk.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path, PurePosixPath
import hashlib
import json
import os
import posixpath
import re
import studio_core as core

_SCOPE = ("applications", "board")
_EXT = (".c", ".cpp", ".cc", ".cxx", ".s", ".asm")
_MAX = 2500
_KIB = 1024
_STATUS = {
    "source_missing": "清单引用的源文件不在当前目录，检查移动或重命名后是否重新生成构建文件。",
    "excluded": "当前 CDT 配置将该路径排除。若需要编译，在资源属性中取消构建排除并重新构建。",
    "outside_roots": "该文件不在当前 CDT 源目录内，检查 Source Location。",
    "config_conflict": "配置显示排除，生成清单或链接映射仍有痕迹。刷新工程并清理重建。",
    "object_collision": "多个源文件对应同一目标名，检查同目录下的同名 C、C++ 或汇编文件。",
    "custom_build": "自定义构建无法用 CDT 清单判定。检查 SConscript、构建脚本和依赖条件。",
    "no_manifest": "缺少可识别的 CDT 编译清单。请先构建，或检查自定义构建方式。",
    "not_listed": "当前生效的 CDT 清单未列出此源。检查排除项、扩展名和配置依赖后重建。",
    "orphan_manifest": "只有未被顶层 makefile 引用的旧清单包含该文件，建议刷新并重建。",
    "object_not_listed": "有源文件条目，但未能匹配对应 OBJS 输入。检查自定义目标名或生成规则。",
    "missing_object": "已列入编译清单，缺少对应目标文件。检查首次编译错误或清理记录。",
    "stale_object": "目标文件早于源文件，请重新构建。",
    "dependency_mismatch": "依赖记录指向其他源文件，检查同名目标或残留编译文件。",
    "unverified_build": "没有与当前源码匹配的成功构建记录，不能确认最新链接。",
    "object_only": "已找到目标文件，但缺少可核对的链接映射。",
    "not_retained": "链接器读入过该对象，未找到保留到有效分区的内容，可能被优化或回收。",
    "not_in_map": "当前链接映射未匹配该目标文件。检查是否进入最终链接或改用静态库。",
    "map_unverified": "映射缺少当前构建的摘要或校验不符，先重新构建再确认。",
    "linked": "当前构建的链接映射确认该目标有保留段。",
}

def _regular(p, base):
    try:
        if not p.is_file() or p.is_symlink() or p.stat().st_nlink!=1: return False
        return core.under(p,base)==p
    except (OSError, ValueError): return False

def _read(p, base, budget, cap):
    if not _regular(p,base): return b""
    size=p.stat().st_size
    if size>min(cap,budget[0]):
        budget[1]+=1
        return b""
    with p.open("rb") as f:
        data=f.read(size+1)
    if len(data)!=size:
        budget[1]+=1
        return b""
    budget[0]-=len(data)
    return data

def _walk(start, base, budget):
    if not start.is_dir(): return
    if start.is_symlink() or start.is_junction() or core.under(start,base)!=start:
        budget[1]+=1
        return
    def error(_): budget[1]+=1
    for folder,dirs,files in os.walk(start,followlinks=False,onerror=error):
        d=Path(folder)
        budget[2]-=1
        if budget[2]<0:
            budget[1]+=1
            break
        keep=[]
        for name in sorted(dirs):
            child=d/name
            if name in (".git",".svn",".metadata","__pycache__"): continue
            if child.is_symlink() or child.is_junction():
                budget[1]+=1
                continue
            keep.append(name)
        dirs[:]=keep
        for n in sorted(files):
            yield d/n

def _norm(s):
    return posixpath.normpath(s.strip().strip("\"'").replace("\\ "," ").replace("\\","/")).casefold()

def _rel(s,base):
    """Only identify tokens under the expected root, never turn build text into file access."""
    s=_norm(s)
    root=base.as_posix().casefold()+"/"
    if s.startswith(root): s=s[len(root):]
    elif s.startswith("../"): s=s[3:]
    if not s.startswith(("applications/","board/")) or ":" in s or any(c in s for c in "$%*?\0"): return ""
    if len(s)>400 or any(t in ("",".","..") or t.endswith((" ",".")) or
        re.fullmatch(r"(?i)(con|prn|aux|nul|lpt[1-9]|com[1-9])(?:\..*)?",t) for t in s.split("/")):
        return ""
    return s

def _tokens(line):
    for raw in re.findall(r'''"[^"\n]*"|'[^'\n]*'|(?:\\ |[^\s])+''', line):
        yield raw.strip("\"'")

def _logical(text):
    return re.sub(r"\\\r?\n[ \t]*"," ",text).splitlines()

def _configure(base,configuration,project,budget):
    xml=core.read_xml(core.under(base/".cproject",base))
    configs=[n for n in xml.findall(".//configuration")
             if n.get("artifactName") and n.get("name")==configuration]
    if len(configs)!=1: raise ValueError("配置未找到或不唯一。")
    cfg=configs[0]
    prefs=core.decode(_read(base/".settings/projcfg.ini",base,budget,96*_KIB))
    custom=any(n.get("managedBuildOn","").lower()=="false" for n in cfg.iter("builder"))
    custom=custom or bool(re.search(r"(?im)^\s*is_use_scons_build\s*=\s*(true|1|yes)\s*$",prefs))
    roots=[]
    for n in cfg.findall(".//sourceEntries/entry"):
        if n.get("kind","sourcePath")!="sourcePath": continue
        root=n.get("name","").replace("\\","/").strip("/")
        if root==project: root=""
        if root.startswith(project+"/"): root=root[len(project)+1:]
        patterns=tuple(p.casefold().replace("\\","/").strip("/") for p in n.get("excluding","").split("|") if p.strip("/ "))
        if len(patterns)>2048 or any(len(v)>360 for v in patterns): raise ValueError("构建排除规则过多或过长。")
        roots.append((root.casefold(),patterns))
    exclusions={_norm(n.get("resourcePath","")) for n in cfg.iter()
                if n.get("resourcePath") and n.get("excludedFromBuild","").casefold()=="true"}
    return custom,roots,exclusions

def _rule(rel,roots,exclusions):
    if any(rel==x or rel.startswith(x+"/") for x in exclusions): return "excluded"
    if not roots: return ""
    matched=False
    for root,patterns in roots:
        if root and not rel.startswith(root+"/"): continue
        matched=True
        child=PurePosixPath(rel[len(root)+1:] if root else rel)
        if not any(child.full_match(p) or any(parent.full_match(p) for parent in child.parents if parent.parts)
                   for p in patterns if p): return ""
    return "excluded" if matched else "outside_roots"

def _manifest(out,base,budget):
    make=core.decode(_read(out/"makefile",out,budget,2*_KIB*_KIB))
    includes=set()
    for line in _logical(make):
        m=re.match(r"^\s*-?include\s+(.+)",line)
        if m:
            includes.update(_norm(x) for x in _tokens(m[1]) if x.casefold().endswith("subdir.mk") and "$" not in x)
    sources=set()
    objects=set()
    orphan=set()
    found=set()
    for path in _walk(out,out,budget):
        if path.name.lower()!="subdir.mk": continue
        name=path.relative_to(out).as_posix().casefold()
        data=core.decode(_read(path,out,budget,1024*_KIB))
        active=name in includes
        if active and data: found.add(name)
        for line in _logical(data):
            m=re.match(r"^\s*(\w+_SRCS|OBJS)\s*[:+?]?=\s*(.*)$",line)
            if not m: continue
            for token in _tokens(m[2]):
                if token.startswith("#"): break
                if m[1]=="OBJS":
                    key=_rel(token,out)
                    if active and key.endswith(".o"): objects.add(key)
                else:
                    key=_rel(token,base)
                    if key.endswith(_EXT): (sources if active else orphan).add(key)
                if len(objects)+len(sources)+len(orphan)>3*_MAX:
                    raise ValueError("清单项目过多，无法完整核对。")
    return sources,objects,orphan,bool(found),len(includes-found-{"subdir.mk"})

def _link_map(raw,out):
    """Use GNU ld's output map only. Exclude discarded sections, debug data and cross-reference hits."""
    text=core.decode(raw)
    before,sep,after=text.partition("Linker script and memory map")
    if not sep: return set(),set(),False
    regions=[]
    for line in before.rpartition("Memory Configuration")[2].splitlines():
        m=re.match(r"^\s*([\w.-]+)\s+(0x\w+)\s+(0x\w+)\s+[rwx]+",line,re.I)
        if m and re.fullmatch(r"0x[0-9a-f]+",m[2],re.I) and re.fullmatch(r"0x[0-9a-f]+",m[3],re.I):
            start=int(m[2],16)
            regions.append((start,start+int(m[3],16)))
    loaded=set()
    retained=set()
    section=""
    for line in after.partition("Cross Reference Table")[0].splitlines():
        if line.startswith("LOAD "):
            loaded.add(_rel(line[5:],out))
            continue
        if line.startswith("."): section=line.split()[0]
        if not line.strip().lower().endswith(".o") or section.startswith((".debug",".comment",".ARM.attributes",".stab")): continue
        m=re.search(r"\s(0x[0-9a-f]+)\s+(0x[0-9a-f]+)\s+(.+?\.o)\s*$",line,re.I)
        if not m: continue
        addr,size=int(m[1],16),int(m[2],16)
        if size and any(lo<=addr and addr+size<=hi for lo,hi in regions):
            retained.add(_rel(m[3],out))
    return loaded,retained,bool(regions)

def _log(raw,base):
    files=set()
    for line in core.decode(raw).splitlines():
        if line.lstrip().startswith("[sample]"): continue
        if not re.match(r"""^\s*(?:"[^"]*?|[^\s"]*?)(?:gcc|g\+\+|clang\+\+|clang|as)(?:\.exe)?"?\s""",line,re.I): continue
        for t in _tokens(line):
            if t.lower().endswith(_EXT):
                path=_rel(t,base)
                if path: files.add(path)
    return files

def _verified(data,digest):
    return bool(data and digest and hashlib.sha256(data).hexdigest()==digest)

def audit(project:str=core.DEMO,configuration:str="Debug",limit:int=20)->dict:
    """Audit application and board sources against saved CDT configuration and build evidence."""
    if type(limit)!=int or not 1<=limit<=60: raise ValueError("limit 必须为 1 到 60。")
    with core.exclusive():
        _,base,out,key,record=core.build_context(project,configuration)
        budget=[40*_KIB*_KIB,0,3500]
        current=False
        build="unverified" if out.is_dir() else "not_built"
        meta={}
        try:
            elf,meta=core.checked_build(project,configuration)
            current=True
            build="current"
        except (OSError,RuntimeError,ValueError,TypeError,KeyError):
            if record.is_file():
                try:
                    prior=json.loads(_read(record,core.HERE/"state",budget,512*_KIB))
                    build="failed" if prior.get("status") in ("failed","started") else "stale"
                except (ValueError,AttributeError): build="unverified"
        custom,roots,exclusions=_configure(base,configuration,project,budget)
        sources={}
        for area in _SCOPE:
            for p in _walk(base/area,base,budget):
                if p.suffix.casefold() not in _EXT: continue
                if not _regular(p,base):
                    budget[1]+=1
                    continue
                name=p.relative_to(base).as_posix()
                sources[name.casefold()]=name
                if len(sources)>_MAX: raise ValueError("源码量超过审计上限。")
        listed,objects,orphan,manifest,missing_lists=_manifest(out,base,budget)
        logfile=core.LOGS/("build-"+key+".log")
        rawlog=_read(logfile,core.LOGS,budget,5*_KIB*_KIB)
        compiled=_log(rawlog,base)
        log_ok=_verified(rawlog,meta.get("build_log_sha256"))
        linked=set()
        loaded=set()
        map_ok=map_known=False
        map_status="unavailable"
        if current:
            path=elf.with_suffix(".map")
            raw=_read(path,out,budget,20*_KIB*_KIB)
            expected=meta.get("map_hashes",{}).get(path.name)
            if raw:
                map_ok=_verified(raw,expected)
                loaded,linked,map_known=_link_map(raw,out)
                map_status=("verified" if map_ok else ("changed" if expected else "no_digest"))
        entries=set(sources)|listed
        obj_for={rel:posixpath.splitext(rel)[0]+".o" for rel in entries}
        collisions=Counter(obj_for.values())
        results=[]
        for rel in sorted(entries):
            name=sources.get(rel,rel)
            obj=obj_for[rel]
            objfile=out/obj
            exists=_regular(objfile,out)
            reason=_rule(rel,roots,exclusions)
            dep=_read(objfile.with_suffix(".d"),out,budget,128*_KIB)
            dep_source=""
            if dep:
                first=core.decode(dep).splitlines()[0].replace("\\ "," ")
                m=re.match(r"^.+?\.o:\s*(.*)",first,re.I)
                if m: dep_source=_rel(next(_tokens(m[1]),""),base)
            if rel not in sources: status="source_missing"
            elif custom: status="custom_build"
            elif reason: status="config_conflict" if rel in listed or obj in linked else reason
            elif collisions[obj]>1: status="object_collision"
            elif not manifest: status="no_manifest"
            elif rel not in listed: status="orphan_manifest" if rel in orphan else "not_listed"
            elif obj not in objects: status="object_not_listed"
            elif not exists: status="missing_object"
            elif objfile.stat().st_mtime_ns < (base/name).stat().st_mtime_ns: status="stale_object"
            elif dep_source and dep_source!=rel: status="dependency_mismatch"
            elif not current: status="unverified_build"
            elif not map_known: status="object_only"
            elif not map_ok: status="map_unverified"
            elif obj in linked: status="linked"
            elif obj in loaded: status="not_retained"
            else: status="not_in_map"
            results.append(dict(path=name,status=status,excluded=bool(reason),listed=rel in listed,
                                object_listed=obj in objects,object_exists=exists,
                                dependency_match=(dep_source==rel if dep_source else None),
                                logged=(rel in compiled if rawlog else None),
                                map_loaded=(obj in loaded if map_known else None),
                                map_retained=(obj in linked if map_known else None)))
        results.sort(key=lambda r:(r["status"]=="linked",r["path"]))
        counts=dict(Counter(r["status"] for r in results))
        warnings=[]
        if budget[1] or missing_lists: warnings.append("部分路径、清单或过大文件无法检查，结果不完整。")
        if custom: warnings.append("仅展示静态线索。当前配置采用自定义构建，CDT 的排除规则不一定生效。")
        if map_status in ("changed","no_digest"): warnings.append("映射文件未经本轮摘要核实，建议通过 studio_build 重新构建。")
        if not log_ok: warnings.append("本轮日志缺失或未通过摘要校验，逐文件日志标记仅作线索。")
        if not results: warnings.append("在 applications 和 board 范围内没有发现可审计的编译单元。")
        return dict(ok=True,project=project,configuration=configuration,scope=list(_SCOPE),
                    build_kind="custom" if custom else ("cdt" if manifest else "undetermined"),
                    build_status=build,checked_build=current,map_status=map_status,log_verified=log_ok,
                    source_count=len(sources),unavailable=budget[1]+missing_lists,
                    clean=bool(results and not missing_lists and not budget[1] and counts.get("linked")==len(results)),
                    summary=counts,meaning={k:_STATUS[k] for k in counts},warnings=warnings,
                    files=results[:limit],more=len(results)>limit,
                    note="logged 表示日志中有编译命令。增量构建会复用未修改的对象。LOAD 只表示链接器读取过对象，保留段需另查 map_retained。")
