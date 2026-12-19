"""Small local IPC for the visible STM32F407 panel. No network listener or arbitrary commands."""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
import json, msvcrt, os, subprocess as sp, time, uuid
import studio_core as core

ROOT = core.HERE / "state" / "live"
ROOT.mkdir(parents=True,exist_ok=True)
STATUS = ROOT / "status.json"
REQUEST = ROOT / "command.json"
LOCK = ROOT / "panel.lock"
ALLOWED = ("open","status","on","off","auto","close")

def load(path):
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return {}

def publish(path, value):
    temp = ROOT / (path.name + "." + str(os.getpid()) + ".tmp")
    try:
        temp.write_text(json.dumps(value,ensure_ascii=True),encoding="utf-8")
        for attempt in range(12):
            try:
                os.replace(temp,path)
                return
            except PermissionError:
                if attempt == 11: raise
                time.sleep(.015)
    finally:
        temp.unlink(missing_ok=True)

@contextmanager
def unique():
    with LOCK.open("a+b") as stream:
        stream.seek(0)
        try: msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as e: raise RuntimeError("The virtual panel is already open.") from e
        try: yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)

def active():
    try:
        with unique(): return False
    except RuntimeError: return True

def request(action="status",project=core.DEMO):
    if action not in ALLOWED: raise ValueError("Unsupported panel action")
    with core.exclusive():
        if not core.is_sim_project(project): raise ValueError("Select a registered Studio simulation.")
        running = active()
        if running:
            current=load(STATUS)
            if current.get("project")!=project:
                raise ValueError("A different project owns the live panel: "+str(current.get("project"))+". Close that panel first.")
        if not running and action in ("status","close"):
            return {"ok":True,"running":False,"project":project}
        if not running and action!="open":
            raise ValueError("Open the panel first with action=open")
        if action!="close":
            try:
                _,meta=core.checked_demo(project)
            except (ValueError,FileNotFoundError) as exc:
                if running and action=="status":
                    return dict(current,ok=True,latest_image=False,reason=str(exc),
                                stale_sample=time.time()-current.get("sample_time",0)>5)
                raise
            sha=meta["elf_hashes"]["rtthread.elf"]
        if not running:
            key = uuid.uuid4().hex
            with (core.LOGS/"panel-start.log").open("wb") as errors:
                p = sp.Popen([core.HERE/".venv/Scripts/pythonw.exe","-I","-B",core.HERE/"live_panel.py",key,project],
                             cwd=core.HERE,stdin=sp.DEVNULL,stdout=errors,stderr=errors,close_fds=True,
                             creationflags=core.NO_WINDOW)
            deadline=time.monotonic()+28
            while time.monotonic()<deadline:
                data=load(STATUS)
                if data.get("session")==key and data.get("running"): break
                if p.poll() is not None:
                    raise RuntimeError("Panel did not start. Check MCP/logs/panel-start.log and status.json.")
                time.sleep(.12)
            else: raise TimeoutError("Waiting for QEMU panel timed out")
        data=load(STATUS)
        if not data.get("session"): raise RuntimeError("Waiting for a valid panel state")
        if action!="close":
            current=(data.get("elf_sha256")==sha)
            if not current and action!="status":
                raise RuntimeError("The panel is running a previous build. Close and reopen it with studio_panel.")
            if action in ("open","status"):
                return dict(data,ok=True,latest_image=current,stale_sample=time.time()-data.get("sample_time",0)>5)
        key=uuid.uuid4().hex
        publish(REQUEST,{"action":action,"session":data["session"],"id":key,"expires":time.time()+11})
        deadline=time.monotonic()+13
        while time.monotonic()<deadline:
            if action=="close" and not active(): return {"ok":True,"running":False,"project":project}
            row=load(STATUS)
            if action!="close" and row.get("ack")==key and row.get("session")==data["session"]:
                return dict(row,ok=bool(row.get("running")) and (row.get("auto")==1 if action=="auto" else
                                row.get("auto")==0 and row.get("led")==action.upper()))
            time.sleep(.10)
        raise TimeoutError("No acknowledgement from the panel")
