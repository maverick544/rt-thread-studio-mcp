"""Read and edit project-owned source files, without running the edited project."""
from __future__ import annotations

import difflib
import hashlib
import json
import time
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile

import studio_core as core

MAX_BYTES = 192 * 1024
SOURCE_TYPES = {".c", ".h", ".s", ".cpp", ".hpp", ".cc", ".ld", ".lds"}
EDIT_AREAS = {"applications", "board"}
READ_AREAS = EDIT_AREAS | {"rt-thread", "drivers", "packages"}
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}")
RESERVED = re.compile(r"(?i)(CON|NUL|PRN|AUX|COM[1-9]|LPT[1-9])(?:\..*)?")

def path_for(project: str, relative: str, *, edit=False) -> Path:
    base=Path(core.project_info(project)["path"])
    return checked_path(base,relative,edit=edit)

def source_parts(relative: str, *, edit=False) -> list[str]:
    """Validate a logical project path without accessing a file from an untrusted manifest."""
    if not isinstance(relative,str) or not relative or len(relative)>225:
        raise ValueError("Expected a short file path relative to the project.")
    fields=relative.replace("\\","/").split("/")
    if any(not SEGMENT.fullmatch(p) or p.endswith(".") or RESERVED.fullmatch(p) for p in fields):
        raise ValueError("Unsafe or unsupported path component.")
    if relative!="rtconfig.h" and (len(fields)<2 or fields[0] not in (EDIT_AREAS if edit else READ_AREAS)):
        raise ValueError("Select a source in the project. Edits are limited to applications, board and rtconfig.h.")
    if PureWindowsPath(relative).suffix.lower() not in SOURCE_TYPES:
        raise ValueError("Only source, header, assembly and linker files are supported.")
    return fields

def checked_path(base: Path, relative: str, *, edit=False) -> Path:
    """Use the same path policy for one file or a scan of a verified project root."""
    fields=source_parts(relative,edit=edit)
    if edit and relative=="rtconfig.h" and (base/"Kconfig").is_file() and (base/".config").is_file():
        raise ValueError("This rtconfig.h is generated. Use RT-Thread Settings or the project configuration tool.")
    candidate=base
    for part in fields:
        candidate=candidate/part
        if candidate.is_symlink() or candidate.is_junction():
            raise ValueError("Linked project paths are not supported.")
    if not candidate.parent.is_dir() or core.under(candidate,base)!=candidate:
        raise ValueError("Expected an existing project folder.")
    if candidate.exists() and (not candidate.is_file() or candidate.stat().st_nlink!=1):
        raise ValueError("Expected an ordinary, unlinked file.")
    return candidate

def digest(data):
    return hashlib.sha256(data).hexdigest()

def get_text(p):
    if p.stat().st_size>MAX_BYTES: raise ValueError("Source exceeds 192 KiB.")
    raw=p.read_bytes()
    if not raw or b"\0" in raw or len(raw)>MAX_BYTES: raise ValueError("Expected a nonempty UTF-8 source.")
    return raw,raw.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n")

def sources(project=core.DEMO,area="applications",limit=80):
    base=Path(core.project_info(project)["path"])
    if area not in READ_AREAS or not 1<=limit<=250: raise ValueError("Invalid source folder or count.")
    folder=base/area
    if folder.is_symlink() or folder.is_junction(): raise ValueError("Refusing linked folder.")
    if not folder.is_dir(): return {"project":project,"area":area,"files":[],"more":False}
    files=[]
    for directory, dirs, names in os.walk(folder,followlinks=False):
        dirs[:]=sorted(d for d in dirs if SEGMENT.fullmatch(d) and not (Path(directory)/d).is_junction() and not (Path(directory)/d).is_symlink())
        for name in sorted(names):
            p=Path(directory)/name
            if p.suffix.lower() not in SOURCE_TYPES or not SEGMENT.fullmatch(name):continue
            if len(files)>=limit:return {"project":project,"area":area,"files":files,"more":True}
            if not p.is_symlink() and not p.is_junction() and p.is_file():
                files.append(p.relative_to(base).as_posix())
    return {"project":project,"area":area,"files":files,"more":False}

def read_source(path,project=core.DEMO,start=1,lines=120):
    if not 1<=lines<=300 or start<1:raise ValueError("Use a positive start and 1..300 lines.")
    p=path_for(project,path)
    raw,txt=get_text(p)
    content=txt.splitlines(keepends=True)
    if start>len(content):raise ValueError("Start beyond end of file.")
    excerpt="".join(content[start-1:start-1+lines])
    if len(excerpt)>24000:raise ValueError("Use a smaller line range.")
    return {"project":project,"path":path,"sha256":digest(raw),"line_count":len(content),
            "start":start,"end":min(start+lines-1,len(content)),"text":excerpt}

def _replace_bytes(raw,src,old,new,creating):
    """Keep unmatched UTF-8 bytes and the original line separators, including in mixed files."""
    if creating:return new.replace("\n","\r\n").encode("utf-8")
    original=raw.decode("utf-8-sig")
    bom=raw[:3] if raw.startswith(b"\xef\xbb\xbf") else b""
    start=src.index(old)
    # In normalized text each CRLF counts as one character. Map its indices back
    # to the original spelling before replacing just the requested span.
    before=src.count("\n",0,start)
    count=old.count("\n")
    breaks=re.findall(r"\r\n|\r|\n",original)
    begin=start+breaks[:before].count("\r\n")
    old_separators=breaks[before:before+count]
    end=begin+len(old)+old_separators.count("\r\n")
    nearest=breaks[min(before,len(breaks)-1)] if breaks else "\n"
    pieces=iter(old_separators)
    inserted=re.sub("\n",lambda _:next(pieces,nearest),new)
    result=original[:begin]+inserted+original[end:]
    if result.replace("\r\n","\n").replace("\r","\n")!=src.replace(old,new,1):
        raise ValueError("Ambiguous line ending at the edit boundary. Select a larger block.")
    return bom+result.encode("utf-8")

def _diff(path,src,updated):
    def visible(text):
        lines=text.split("\n")
        if not lines[-1]:lines.pop()
        else:lines[-1]+="  [文件末尾无换行]"
        return lines
    out="\n".join(difflib.unified_diff(visible(src),visible(updated),fromfile=path,tofile=path,n=2,lineterm=""))
    if not out and updated==src:return "文本一致，恢复所选备份中的原始换行符或 UTF-8 BOM。"
    return out

def edit_source(path,expected_sha256,old_text,new_text,project=core.DEMO,apply=False):
    if any("\0" in text or len(text.encode("utf-8"))>MAX_BYTES for text in (old_text,new_text)):
        raise ValueError("Invalid source text.")
    with core.exclusive():
        p=path_for(project,path,edit=True)
        creating=expected_sha256=="new"
        if creating:
            if p.exists() or old_text:raise ValueError("New files must not exist and require an empty old_text.")
            raw=b""
            src=""
        else:
            if not re.fullmatch(r"[0-9a-fA-F]{64}",expected_sha256):raise ValueError("Expected the SHA-256 from studio_read_source.")
            raw,src=get_text(p)
            if digest(raw)!=expected_sha256.lower():raise ValueError("File changed. Read the saved source again.")
        old=old_text.replace("\r\n","\n").replace("\r","\n")
        new=new_text.replace("\r\n","\n").replace("\r","\n")
        if not creating and (not old or src.find(old)<0 or src.find(old,src.find(old)+1)!=-1):
            raise ValueError("old_text must select exactly one block.")
        updated=new if creating else src.replace(old,new,1)
        if not updated.strip() or updated==src:raise ValueError("Empty or unchanged result.")
        data=_replace_bytes(raw,src,old,new,creating)
        if len(data)>MAX_BYTES:raise ValueError("Edited file exceeds 192 KiB.")
        patch=_diff(path,src,updated)
        result={"ok":True,"path":path,"project":project,"applied":False,
                "before":"new" if creating else digest(raw),"sha256":digest(data),
                "diff":patch[:6000],"diff_truncated":len(patch)>6000}
        if not apply: return result
        return _commit(project,path,p,creating,raw,data,result)

def _history_folder(project):
    folder=core.HERE/"state"/"source-history"/project
    if (folder.parent.is_symlink() or folder.parent.is_junction() or folder.is_symlink() or folder.is_junction()):
        raise ValueError("Invalid history folder")
    return core.under(folder,core.HERE/"state")

def _previous(project,sha):
    if not re.fullmatch("[0-9a-f]{64}",sha): raise ValueError("Invalid backup digest")
    folder=_history_folder(project)
    p=folder/(sha+".src")
    if p.is_symlink() or (p.is_file() and p.stat().st_nlink!=1): raise ValueError("Invalid backup path")
    return core.under(p,folder)

def _index(project,path):
    name=PureWindowsPath(path).as_posix().casefold()
    folder=_history_folder(project)
    return core.under(folder/("file-"+digest(name.encode("utf-8"))+".json"),folder)

def _read_index(project,path):
    p=_index(project,path)
    if not p.exists(): return []
    if not p.is_file() or p.stat().st_size>2*1024*1024: raise ValueError("Bad revision list")
    data=json.loads(p.read_text(encoding="utf-8"))
    if data["project"]!=project or PureWindowsPath(data["path"])!=PureWindowsPath(path):
        raise ValueError("Source history mismatch")
    return data["revisions"]

def _link_revision(project,path,sha,size):
    versions=_read_index(project,path)
    versions=[r for r in versions if r["sha256"]!=sha]
    versions.insert(0,dict(sha256=sha,bytes=size,saved_at=time.strftime("%Y-%m-%d %H:%M:%S")))
    core.atomic_data(_index(project,path),dict(project=project,path=path,revisions=versions))

def history(path,project=core.DEMO,limit=12):
    if not 1<=limit<=60: raise ValueError("Use 1..60 versions.")
    with core.exclusive():
        p=path_for(project,path,edit=True)
        raw,_=get_text(p)
        versions=_read_index(project,path)
        items=[]
        for row in versions[:limit]:
            backup=_previous(project,row["sha256"])
            good=(backup.is_file() and backup.stat().st_size<=MAX_BYTES and core.file_sha256(backup)==row["sha256"])
            items.append(dict(row,verified=good,current=(row["sha256"]==digest(raw))))
        return {"ok":True,"project":project,"path":path,"sha256":digest(raw),"versions":items,"more":len(versions)>limit}

def restore(path,revision,expected_sha256,project=core.DEMO,apply=False):
    """Recover the exact bytes (including the BOM and original line endings) from a path-bound revision."""
    with core.exclusive():
        p=path_for(project,path,edit=True)
        raw,src=get_text(p)
        if digest(raw)!=expected_sha256.lower(): raise ValueError("File changed. Read the current revision again.")
        revision=revision.lower()
        if revision==digest(raw): raise ValueError("Already at this revision.")
        if not any(v["sha256"]==revision for v in _read_index(project,path)):
            raise ValueError("Not a saved revision of this project file.")
        copy=_previous(project,revision)
        data,txt=get_text(copy)
        if digest(data)!=revision: raise RuntimeError("The selected backup changed.")
        patch=_diff(path,src,txt)
        result=dict(ok=True,applied=False,project=project,path=path,before=digest(raw),sha256=revision,
                    diff=patch[:6000],diff_truncated=len(patch)>6000)
        if not apply: return result
        return _commit(project,path,p,False,raw,data,result)

def _commit(project,path,p,creating,raw,data,result):
    if not creating:
        folder=_history_folder(project)
        folder.mkdir(parents=True,exist_ok=True)
        backup=_previous(project,digest(raw))
        if not backup.exists():
            with backup.open("xb") as f: f.write(raw)
        if core.file_sha256(backup)!=digest(raw):raise RuntimeError("Backup integrity check failed.")
        _link_revision(project,path,digest(raw),len(raw))
        result["previous_copy"]=str(backup)
    # Make the complete file visible at once. On Windows rename cannot overwrite an existing target.
    with tempfile.NamedTemporaryFile(dir=p.parent,prefix=".studio-edit-",suffix=".tmp",delete=False) as f:
        temp=Path(f.name)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        if path_for(project,path,edit=True)!=p:raise RuntimeError("Changed target.")
        if creating:
            temp.rename(p)
        else:
            if core.file_sha256(p)!=digest(raw):raise RuntimeError("Source changed during edit.")
            os.replace(temp,p)
    finally:
        temp.unlink(missing_ok=True)
    if core.file_sha256(p)!=digest(data):raise RuntimeError("Saved file did not match edit.")
    result.update(applied=True,rebuild_required=True)
    return result
