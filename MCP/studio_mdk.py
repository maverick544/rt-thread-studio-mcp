"""Inspect existing Keil MDK metadata without opening, importing or executing the project."""
from __future__ import annotations
from collections import Counter, deque
from pathlib import Path
import os
import re
import stat
import xml.etree.ElementTree as ET
import studio_core as core

GUIDE="https://www.rt-thread.io/document/site/rtthread-studio/um/studio-user-manual/"
_RESERVED=re.compile(r"(?:CON|NUL|AUX|PRN|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])(?:\..*)?",re.I)
_BAD=re.compile(r'[\x00-\x1f<>:"|?*$%~]')
_SKIP={".git",".metadata",".svn","__pycache__","debug","release","objects","listings","build","node_modules"}
_MAX_XML=4*1024*1024

def _label(text,n=100):
    return " ".join((text or "").split())[:n]

def _valid(s):
    return bool(s) and len(s)<=240 and not s.endswith((".", " ")) and not _BAD.search(s) and not _RESERVED.fullmatch(s.split(".",1)[0].rstrip())

def _kind(p):
    """Only inspect one child of an already checked directory. Never resolve link targets."""
    try: st=p.lstat()
    except FileNotFoundError: return "missing"
    except OSError: return "unreadable"
    if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "linked"
    if stat.S_ISDIR(st.st_mode): return "dir"
    if stat.S_ISREG(st.st_mode): return "file" if st.st_nlink==1 else "linked"
    return "unsupported"

def _path(base,folder,raw,directory=False):
    s=raw.strip()
    if len(s)>1 and s[0]==s[-1]=='"': s=s[1:-1]
    s=s.replace("\\","/")
    if s.startswith("/") or re.match(r"^[a-z]:",s,re.I): return "outside"
    if not s or len(s)>512 or s.count("/")>32: return "unresolved"
    p=folder
    for part in s.split("/"):
        if part in ("","."): continue
        if part=="..":
            if p==base: return "outside"
            p=p.parent
            continue
        if not _valid(part): return "unresolved"
        p=p/part
    # A subdirectory named MDK-ARM often uses ../Core. Normalize lexically inside the root.
    child=base
    parts=p.relative_to(base).parts
    if not parts: return "present" if directory else "wrong_kind"
    for index,part in enumerate(parts):
        child=child/part
        kind=_kind(child)
        if kind not in ("dir","file"): return kind
        expected="dir" if directory or index<len(parts)-1 else "file"
        if kind!=expected: return "wrong_kind"
    return "present"

def _xml(p,scan):
    length=p.lstat().st_size
    if length>_MAX_XML or scan["xml_bytes"]+length>16*1024*1024:
        raise ValueError("XML 超出读取上限")
    with p.open("rb") as f: raw=f.read(length+1)
    if len(raw)!=length: raise ValueError("检查时元数据发生变化")
    scan["xml_bytes"]+=length
    if raw.startswith((b"\xff\xfe",b"\xfe\xff")): text=raw.decode("utf-16")
    else: text=core.decode(raw)
    if "\0" in text or "\ufffd" in text or re.search(r"<!\s*(DOCTYPE|ENTITY)\b",text,re.I):
        raise ValueError("拒绝 DTD、实体声明或不支持的文本编码")
    # Decoding before parsing prevents byte-order tricks in doctype checks.
    parser=ET.XMLPullParser(("start","end"))
    root=None
    depth=nodes=0
    for offset in range(0,len(text),8192):
        parser.feed(text[offset:offset+8192])
        for ev,el in parser.read_events():
            if ev=="end":
                depth-=1
                continue
            depth+=1
            nodes+=1
            if nodes>50000 or depth>64: raise ValueError("XML 结构超出检查上限")
            el.tag=el.tag.rsplit("}",1)[-1]
            if root is None: root=el
    parser.close()
    if root is None: raise ValueError("空的元数据")
    return root

def _discover(base,scan):
    todo=deque([(base,0)])
    files=[]
    while todo and scan["directories"]<100:
        current,depth=todo.popleft()
        scan["directories"]+=1
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if scan["entries"]>=4000:
                        scan["truncated"]=True
                        return files
                    scan["entries"]+=1
                    name=entry.name.casefold()
                    if name in _SKIP: continue
                    if not _valid(entry.name):
                        scan["skipped"]+=1
                        continue
                    p=current/entry.name
                    kind=_kind(p)
                    if kind=="dir":
                        if name==".rtt-studio": scan["studio_folders"]+=1
                        if depth<3 or (depth==3 and name==".rtt-studio"): todo.append((p,depth+1))
                    elif kind!="file":
                        scan["skipped"]+=1
                    elif name==".project" or name.endswith(".uvprojx"): files.append(p)
                    elif name.endswith(".uvproj"): scan["legacy_uvproj"]+=1
        except OSError: scan["skipped"]+=1
    if todo: scan["truncated"]=True
    return files

def _eclipse(root,name):
    if root.tag!="projectDescription": raise ValueError("Eclipse 元数据格式不匹配")
    links=root.findall("./linkedResources/link")
    virtual=sum((n.findtext("locationURI") or "").strip().lower().startswith("virtual:") for n in links)
    return {"xml":name,"name":_label(root.findtext("name")),"links":len(links),
            "virtual_groups":virtual,"other_links_unchecked":len(links)-virtual}

def _target(el,xml,base,report,limit):
    seen=set()
    config=el.find("TargetOption/TargetCommonOption")
    def setting(tag): return _label(config.findtext(tag)) if config is not None else ""
    row={"xml":xml.relative_to(base).as_posix(),"target":_label(el.findtext("TargetName")),
         "device":setting("Device"),"pack_id":setting("PackID"),"toolset":_label(el.findtext("ToolsetName")),
         "uAC6":_label(el.findtext("uAC6")),"groups":len(el.findall("./Groups/Group")),
         "build_hooks":sorted({n.tag for n in el.iter() if n.tag in {"BeforeCompile","BeforeMake","AfterMake"}
            and any((x.text or "").strip()=="1" for x in n if re.fullmatch(r"RunUserProg[0-9]+",x.tag))})}
    symbols=set()
    for node in el.iter("Define"):
        # Only emit identifiers. Never echo values, environment variables or build commands.
        for group in re.split(r"[,;]",node.text or ""):
            for key in group.partition("=")[0].split():
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,95}",key): symbols.add(key)
    row["macro_count"]=len(symbols)
    row["macro_names"]=sorted(symbols)[:12]
    for field,tag in (("files","FilePath"),("include_paths","IncludePath"),("scatter_files","ScatterFile")):
        counts=Counter()
        for node in el.iter(tag):
            refs=(node.text or "").split(";") if tag=="IncludePath" else [node.text or ""]
            for raw in refs:
                if tag!="FilePath" and not raw.strip(): continue
                key=(xml.parent,tag,raw)
                if key in seen: continue
                if len(seen)>=3500 or report["scan"]["references"]>=6000:
                    report["scan"]["truncated"]=True
                    break
                seen.add(key)
                report["scan"]["references"]+=1
                state=_path(base,xml.parent,raw,directory=tag=="IncludePath")
                counts[state]+=1
                report["references"][state]+=1
                if state!="present":
                    report["issues"].append({"xml":row["xml"],"target":row["target"],"kind":field,
                        "reference":_label(raw,150),"state":state})
            if len(seen)>=3500 or report["scan"]["references"]>=6000:
                report["scan"]["truncated"]=True
                break
        row[field]=dict(total=counts.total(),**counts)
    return row

def mdk_check(project:str=core.DEMO,limit:int=12)->dict:
    """Read-only, bounded preflight for a direct Projects child. Does not require .project."""
    if not isinstance(project,str) or not core.SAFE_NAME.fullmatch(project) or not _valid(project):
        raise ValueError("Use a direct project folder name under Projects.")
    if type(limit) is not int or not 1<=limit<=24: raise ValueError("Use a limit from 1 to 24.")
    base=core.PROJECTS/project
    if _kind(core.PROJECTS)!="dir" or _kind(base)!="dir": raise ValueError("Expected a local, unlinked project directory.")
    scan=dict(directories=0,entries=0,references=0,xml_bytes=0,skipped=0,legacy_uvproj=0,studio_folders=0,truncated=False)
    files=_discover(base,scan)
    files.sort(key=lambda p:(p.name.casefold()=="template.uvprojx",len(p.parts),p.name.casefold()!="project.uvprojx",str(p).casefold()))
    result=dict(ok=True,project=project,uvprojx_found=sum(p.suffix.lower()==".uvprojx" for p in files),
                scan=scan,targets=[],references=Counter(),issues=[],eclipse=[],errors=[],guide=GUIDE)
    for xml in files[:24]:
        rel=xml.relative_to(base).as_posix()
        try:
            root=_xml(xml,scan)
            if xml.name.casefold()==".project":
                result["eclipse"].append(_eclipse(root,rel))
                continue
            targets=root.findall("./Targets/Target")
            if root.tag!="Project" or not targets: raise ValueError("未识别 MDK Project/Targets/Target")
            for el in targets:
                if len(result["targets"])>=limit:
                    scan["truncated"]=True
                    break
                result["targets"].append(_target(el,xml,base,result,limit))
        except (OSError,ET.ParseError,UnicodeError,ValueError) as exc:
            reason=str(exc) if type(exc) is ValueError else "XML 无法读取或格式不完整"
            result["errors"].append(dict(xml=rel,reason=reason))
    if len(files)>24: scan["truncated"]=True
    refs=result["references"]
    result["issue_count"]=refs.total()-refs["present"]
    result["references"]=dict(refs)
    result["issues"]=sorted(result["issues"],key=lambda item:item["state"]=="outside")[:limit]
    result["more_issues"]=result["issue_count"]>limit
    relevant=[r for r in result["targets"] if r["files"]["total"]]
    result["hooks_enabled"]=sum(bool(t["build_hooks"]) for t in result["targets"])
    if not result["uvprojx_found"]: state="not_found"
    elif not result["targets"] and result["errors"]: state="unreadable"
    elif not relevant: state="no_source_target"
    elif result["issue_count"] or result["errors"] or result["hooks_enabled"] or any(
            item["other_links_unchecked"] for item in result["eclipse"]): state="review"
    else: state="paths_present"
    if scan["truncated"] or scan["skipped"]: state="partial"
    result["status"]=state
    result["notes"]=[
        "仅读取工程及下三级目录的 .uvprojx、.project。未导入、同步、执行命令或检查 Keil 许可证。超过范围的内容需手动核对。",
        "按目标分别统计各类路径，完全相同的引用只计一次。仅核对文件与目录存在性，不判断是否参与编译。outside 和 linked 均未访问目标，不能判定文件缺失。"]
    if result["uvprojx_found"]:
        result["notes"].append("用 Studio 的 MDK 导入向导选择 .uvprojx 和 MDK 可执行文件，核对芯片、文件分组、宏及头文件目录。确认变更方向并备份后再手动同步。")
    else:
        result["notes"].append("检查范围内未发现 .uvprojx。有 .project 的现有 Studio 工程可先用 studio_inspect_project 查看配置。")
    if result["uvprojx_found"] and any(not t["files"]["total"] for t in result["targets"]):
        result["notes"].append("部分目标没有源文件引用，可能是空白模板。导入前请确认选中的目标实际包含所需代码。")
    if result["hooks_enabled"]: result["notes"].append("存在已启用的构建前后操作，编译前请审阅原始工程的用户命令。")
    return result
