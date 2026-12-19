"""Create a clean verified sample, find source text, and tune supported settings."""
from __future__ import annotations
from pathlib import Path
import json
import os
import re
import tempfile
import studio_core as core
import project_source as source

INDEX_HASH="e91e7d843fd330027ddff3a6db707902350bc39f9c563cdd793a75401ff85489"
PROFILE="stm32f407-atk-explorer"
DEFAULTS={
    "LED_HALF_MS": ("applications/led_pf9.c", 50, 1000, 1),
    "RT_MAIN_THREAD_STACK_SIZE": ("rtconfig.h", 1024, 16384, 8),
    "FINSH_THREAD_STACK_SIZE": ("rtconfig.h", 4096, 16384, 8),
    "RT_MAIN_THREAD_PRIORITY": ("rtconfig.h", 1, 29, 1),
    "FINSH_THREAD_PRIORITY": ("rtconfig.h", 1, 29, 1),
}

def create_project(name,apply=False):
    """Create an isolated copy of the bundled QEMU teaching project, never a real-board BSP."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,39}",name) or source.RESERVED.fullmatch(name):
        raise ValueError("Use 2–40 characters, start with a letter, and use ASCII letters, digits, '-' or '_'.")
    with core.exclusive():
        parent=core.PROJECTS.resolve(strict=True)
        dest=parent/name
        register=core.HERE/"state"/"sim-projects"/(name+".json")
        old=core.HERE/"state"/(name+"-Debug.json")
        # Do not inherit an unrelated project's workspace settings, results or revisions.
        collisions=(dest, register, old, core.HERE/"state"/"board-projects"/(name+".json"), core.HERE/"state"/"source-history"/name,
                    core.LOGS/"projects"/name,core.LOGS/("build-"+name+"-Debug.log"),
                    *(ws/".metadata/.plugins/org.eclipse.core.resources/.projects"/name
                      for ws in (core.HEADLESS,core.DESKTOP)))
        if name.casefold()==core.DEMO.casefold() or any(os.path.lexists(p) for p in collisions):
            raise FileExistsError("Choose a new name. This name already exists as a project or has retained history.")
        if dest.resolve().parent!=parent: raise ValueError("Invalid project destination")
        templates=core.HERE/"templates"
        idx=core.under(templates/"queue-5.2.1.json",core.HERE)
        if core.file_sha256(idx)!=INDEX_HASH: raise RuntimeError("Template manifest changed.")
        files=json.loads(idx.read_text(encoding="utf-8"))
        src=core.under(templates/"queue-5.2.1",core.HERE)
        content={}
        for rel,sha in files.items():
            p=core.under(src/rel,src)
            raw=p.read_bytes()
            if source.digest(raw)!=sha: raise RuntimeError("Edited template file: "+rel)
            if rel in (".project",".cproject","applications/main.c",".settings/projcfg.ini"):
                raw=raw.replace(b"@STUDIO_PROJECT_DIR@",dest.as_posix().encode("utf-8"))
                raw=raw.replace(core.DEMO.encode("ascii"),name.encode("ascii")) if rel!=".settings/projcfg.ini" else raw.replace(
                    b"project_name=RTT_QueueDemo",b"project_name="+name.encode("ascii"))
            if rel==".settings/org.eclipse.cdt.core.prefs":
                # Keep the template immutable and bind generated PATH values to this installation.
                local_ide=core.IDE.as_posix().replace(":",r"\:").encode("utf-8")
                raw=raw.replace(rb"D\:/RT-ThreadStudio/IDE",local_ide)
            content[rel]=raw
        if not (b"<name>"+name.encode()+b"</name>") in content[".project"]: raise RuntimeError("Invalid template identity")
        launcher=str(core.HERE/"studio.cmd").replace("'", "''")
        content["README.md"]=(f"# {name}\n\nRT-Thread 5.2.1 标准版裁剪工程，目标为 Studio QEMU STM32F407 探索者虚拟板。仅限仿真，不能直接烧录到实板。\n\n"
            "应用入口为 applications/main.c，PF9 低电平 LED 由 applications/led_pf9.c 控制。board/board_sim.c 是虚拟时钟和串口的适配层。\n\n"
            f"在 PowerShell 运行 `& '{launcher}' check --project {name} --rebuild --report` 可验证消息队列和 LED。\n\n"
            "新工程只写入源码，导入和编译分别通过 studio_import 和 studio_build 操作。使用 Studio 时导入已有 Eclipse 工程。\n\n"
            "RT-Thread 核心及端口来源为 https://github.com/RT-Thread/rt-thread/tree/v5.2.1 ，见 rt-thread/LICENSE。"
            "链接脚本基于该版本的 stm32f407-atk-explorer BSP。\n").encode("utf-8")
        result={"ok":True,"applied":False,"project":name,"path":str(dest),"template":PROFILE,
                "simulation_only":True,"kernel":"5.2.1","file_count":len(content),"build_outputs_copied":False,
                "desktop_imported":False,"next_step":"studio_build(project='"+name+"', rebuild=true)"}
        if not apply: return result
        with tempfile.TemporaryDirectory(dir=parent,prefix=".studio-template-") as temp:
            staged=Path(temp)/name
            for rel,raw in content.items():
                path=core.under(staged/rel,staged)
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open("xb") as f: f.write(raw)
            if any((staged/key).read_bytes()!=raw for key,raw in content.items()):
                raise RuntimeError("Project copy incomplete")
            # The destination cannot be overwritten by rename on Windows.
            if os.path.lexists(dest): raise FileExistsError("Project appeared while preparing files.")
            core.publish_directory(staged,dest,verify=lambda: all((staged/n).read_bytes()==v for n,v in content.items())
                                   and {p.relative_to(staged).as_posix() for p in staged.rglob("*") if p.is_file()}==set(content))
            try:
                parsed=core.project_info(name)
                if not parsed["rtt_nature"] or "Debug" not in parsed["configurations"]:
                    raise RuntimeError("Unexpected generated project metadata")
                core.atomic_data(register,{"project":name,"profile":PROFILE,"template":core.DEMO,"path":str(dest),
                                           "template_digest":INDEX_HASH})
            except Exception:
                # Only take back the exact unmodified project created by this request.
                if all((dest/key).read_bytes()==raw for key,raw in content.items()) and set(
                    p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())==set(content):
                    dest.rename(staged)
                raise
        return dict(result,applied=True)

def configure(setting,value,expected_sha256="",project=core.DEMO,apply=False):
    if not core.is_sim_project(project): raise ValueError("This numeric editor is for the QEMU teaching profile only.")
    if setting not in DEFAULTS: raise ValueError("Allowed numeric controls: "+", ".join(DEFAULTS))
    rel,low,high,align=DEFAULTS[setting]
    if type(value)!=int or not low<=value<=high or value%align:
        raise ValueError(f"Choose {low}..{high}, aligned to {align}, for this demonstration.")
    with core.exclusive():
        path=source.path_for(project,rel,edit=True)
        raw,txt=source.get_text(path)
        digest=source.digest(raw)
        if apply and not expected_sha256: raise ValueError("Pass the before SHA-256 from the preview.")
        if expected_sha256 and digest!=expected_sha256.lower(): raise ValueError("The source changed. Preview the setting again.")
        matches=list(re.finditer(r"(?m)^([ \t]*#[ \t]*define[ \t]+"+re.escape(setting)+r"[ \t]+)(\d+)([ \t]*)$",txt))
        if len(matches)!=1: raise ValueError("Expected exactly one simple numeric definition")
        row=matches[0]
        before=int(row[2])
        if before==value:
            return {"ok":True,"applied":False,"unchanged":True,"before":digest,"setting":setting,"value":value,"path":rel}
        result=source.edit_source(rel,digest,row[0],row[1]+str(value)+row[3],project,apply)
        return dict(result,setting=setting,old_value=before,value=value,range=[low,high],alignment=align)

def find_source(query,project=core.DEMO,area="all",limit=20,case_sensitive=False,whole_word=False):
    if not 1<=limit<=60 or not 1<=len(query.strip())<=120 or any(ord(c)<32 for c in query):
        raise ValueError("Enter a literal search of 1–120 characters and choose a limit of 1..60.")
    if area!="all" and area not in source.READ_AREAS: raise ValueError("Unsupported source scope.")
    root=Path(core.project_info(project)["path"])
    pattern=re.escape(query)
    if whole_word: pattern=r"(?<![A-Za-z0-9_])"+pattern+r"(?![A-Za-z0-9_])"
    pattern=re.compile(pattern,0 if case_sensitive else re.I)
    def candidates():
        if area=="all": yield root/"rtconfig.h"
        for folder in (["applications","board","drivers","packages","rt-thread"] if area=="all" else [area]):
            start=root/folder
            if not start.is_dir() or start.is_junction() or start.is_symlink(): continue
            for current,dirs,names in os.walk(start,followlinks=False):
                d=Path(current)
                dirs[:]=sorted(n for n in dirs if source.SEGMENT.fullmatch(n) and not (d/n).is_junction() and not (d/n).is_symlink())
                for n in sorted(names):
                    if (d/n).suffix.lower() in source.SOURCE_TYPES and source.SEGMENT.fullmatch(n):
                        yield d/n
    matches=[]
    scanned=skipped=total=0
    more=False
    for p in candidates():
        try:
            if not p.is_file(): continue
            stat=p.stat()
            if p.is_symlink() or stat.st_nlink!=1 or stat.st_size>source.MAX_BYTES or core.under(p,root)!=p:
                skipped+=1
                continue
            if scanned>=3000 or total+stat.st_size>40*1024*1024:
                more=True
                break
            _,body=source.get_text(p)
            scanned+=1
            total+=stat.st_size
        except (OSError,UnicodeError,ValueError):
            skipped+=1
            continue
        for line,text in enumerate(body.splitlines(),1):
            m=pattern.search(text)
            if not m: continue
            if len(matches)==limit:
                more=True
                break
            left=max(0,m.start()-80)
            matches.append({"path":p.relative_to(root).as_posix(),"line":line,"column":m.start()+1,
                            "text":text[left:left+235].strip()})
        if more:break
    return {"ok":True,"project":project,"query":query,"matches":matches,"scanned":scanned,"skipped":skipped,"truncated":more}
