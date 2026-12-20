"""Local automation for an installed RT-Thread Studio. No TCP listener or external uploads."""
from __future__ import annotations

from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import msvcrt
import os
import re
import struct
import subprocess as sp
import time
from studio_installation import registered_studios, studio_components
import threading
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOCAL = HERE / "studio.local.json"
def installed_ide():
    """Use an explicitly configured Studio installation or the sibling IDE folder."""
    if not LOCAL.exists():
        return ROOT / "IDE"
    if LOCAL.is_symlink() or LOCAL.stat().st_size > 8192:
        raise ValueError("Invalid local configuration. Run configure.py.")
    path = Path(json.loads(LOCAL.read_text(encoding="utf-8-sig"))["ide"])
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("Choose a local, absolute IDE directory.")
    return path.resolve(strict=True)

IDE = installed_ide()
PROJECTS = ROOT / "Projects"
DESKTOP = ROOT / "Workspace"
HEADLESS = HERE / "state" / "build-workspace"
LOGS = HERE / "logs"
LAUNCHER = IDE / "eclipsec.exe"
APP_ID = "org.eclipse.cdt.managedbuilder.core.headlessbuild"
DEMO = "RTT_QueueDemo"
NO_WINDOW = getattr(sp, "CREATE_NO_WINDOW", 0)
XML_LIMIT = 4 * 1024 * 1024
SAFE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}")
LOGS.mkdir(exist_ok=True)

def under(path: Path, base: Path) -> Path:
    target = path.resolve()
    if not target.is_relative_to(base.resolve()):
        raise ValueError("Path escapes the Studio project area")
    return target

def publish_directory(staged: Path, dest: Path, *, verify=None):
    """Rename a complete local directory. A concurrent creator always wins on Windows."""
    delays=(0.05,0.1,0.2,0.4,0.8,1.2,None)
    for step,delay in enumerate(delays):
        if os.path.lexists(dest):raise FileExistsError("Destination is occupied: "+str(dest))
        if not staged.is_dir() or staged.is_symlink() or staged.is_junction():
            raise ValueError("Expected an ordinary staged directory.")
        if dest.parent.is_symlink() or dest.parent.is_junction() or dest.parent.resolve()!=dest.parent:
            raise ValueError("Unexpected destination directory.")
        if step and verify is not None and not verify():
            raise ValueError("Staged files changed before publishing. Stopping.")
        try:
            staged.rename(dest)
            return
        except PermissionError as exc:
            if delay is None or getattr(exc,"winerror",None) not in (5,32,33):raise
            time.sleep(delay)


def file_sha256(p: Path) -> str:
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig","gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeError:
            pass
    return data.decode("utf-8",errors="replace")

_operation = threading.local()

@contextmanager
def exclusive():
    # Compound operations keep a single cross-process lock for all substeps.
    if getattr(_operation,"held",False):
        yield
        return
    (HERE/"state").mkdir(exist_ok=True)
    with _outer_lock():
        _operation.held=True
        try: yield
        finally: _operation.held=False

@contextmanager
def _outer_lock():
    with (HERE/"state"/"studio-control.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Another Studio MCP operation is in progress") from exc
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

def workspace_busy(ws: Path) -> bool:
    lock = ws/".metadata"/".lock"
    if not lock.exists():
        return False
    try:
        with lock.open("r+b") as h:
            msvcrt.locking(h.fileno(), msvcrt.LK_NBLCK, 1)
            h.seek(0)
            msvcrt.locking(h.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    except OSError:
        return True

def registered_version():
    return registered_studios().get(IDE)

def tool_paths(required=("gcc","make","qemu")):
    """Resolve only local Studio tools. Missing SDKs may be provisioned via studio_environment."""
    spec = json.loads((HERE/"tools.json").read_text(encoding="utf-8-sig"))
    out = {}
    for key, expected in (("gcc","arm-none-eabi-gcc.exe"),("make","make.exe"),("qemu","qemu-system-arm.exe")):
        relative = Path(spec[key]).relative_to("IDE")
        path = under(IDE / relative, IDE)
        if path!=IDE/relative or (path.exists() and not path.is_file()):
            raise ValueError("Unexpected tool path for "+key)
        if key in required and not path.is_file():
            raise ValueError("Missing "+key+". Preview studio_environment for this target before continuing.")
        if path.name.lower()!=expected: raise ValueError("Unexpected tool path for "+key)
        out[key] = path
    return out

def process_environment():
    tools=tool_paths(('make','gcc'))
    env=os.environ.copy()
    prefs=[tools["gcc"].parent, tools["make"].parent, IDE/"jre"/"bin"]
    env["PATH"]=os.pathsep.join([*(str(p) for p in prefs),env.get("PATH","")])
    # GCC 5.4 expands its relative include chain before normalizing '..'. On a
    # long IDE path this can exceed MAX_PATH even for an existing newlib header.
    newlib=tools["gcc"].parent.parent/"arm-none-eabi/include"
    if len(str(newlib))>158 and newlib.is_dir():
        for name in ("C_INCLUDE_PATH","CPLUS_INCLUDE_PATH"):
            original=env.get(name)
            env[name]=os.pathsep.join(filter(None,(str(newlib),original)))
    env["JAVA_HOME"]=str(IDE/"jre")
    return env

def read_xml(path):
    if path.stat().st_size>XML_LIMIT:
        raise ValueError("Project description too large")
    text=path.read_bytes()
    if b"<!DOCTYPE" in text.upper() or b"<!ENTITY" in text.upper():
        raise ValueError("Unsupported XML declaration")
    return ET.fromstring(text)

def _workspace_binding(ws,project,expected):
    """Check Eclipse's local .location record rather than trusting a retained folder name."""
    from urllib.parse import unquote,urlsplit
    from pathlib import PureWindowsPath
    import ntpath
    folder=ws
    try:
        for piece in (".metadata",".plugins","org.eclipse.core.resources",".projects",project):
            folder=folder/piece
            if folder.is_symlink() or folder.is_junction():return "unverified"
            if not folder.exists():return "absent"
            if not folder.is_dir():return "unverified"
        path=folder/".location"
        if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_nlink!=1:return "unverified"
        with path.open("rb") as file: raw=file.read(8193)
        if len(raw)>8192 or len(raw)<42 or not raw.startswith(bytes.fromhex("40b18b8123bc00141a2596e7a393be1e")):return "unverified"
        size=int.from_bytes(raw[16:18],"big")
        if len(raw)<18+size+16 or not raw.endswith(bytes.fromhex("c058fbf323bc00141a51f38c7bbb77c6")):return "unverified"
        spec=raw[18:18+size].decode("utf-8")
        if not spec.startswith("URI//file:/") or any(ord(c)<32 for c in spec):return "unverified"
        uri=urlsplit(spec[5:])
        if uri.netloc or uri.query or uri.fragment:return "unverified"
        value=unquote(uri.path,errors="strict")
        if not re.fullmatch(r"/[A-Za-z]:/[^:\x00-\x1f]*",value):return "unverified"
        # Do not open anything at a path read from the file, even to check its existence.
        recorded=PureWindowsPath(ntpath.normpath(value[1:]))
        return "matched" if recorded==PureWindowsPath(expected) else "different_directory"
    except (ValueError,OSError,UnicodeError):
        return "unverified"

def _require_binding(info,kind):
    if info["workspace_binding"][kind] not in ("matched","absent"):
        raise ValueError("Cannot confirm the path of the same-named project in the "+kind+
                         " workspace. Check Properties > Resource > Location in Studio before continuing.")

def project_info(project=DEMO):
    if not SAFE_NAME.fullmatch(project) or project.upper() in {"CON","NUL","PRN","AUX",*[f"COM{x}" for x in range(1,10)],*[f"LPT{x}" for x in range(1,10)]}: raise ValueError("Invalid project name")
    if (PROJECTS/project).is_symlink() or (PROJECTS/project).is_junction(): raise ValueError("Linked projects are not supported.")
    base=under(PROJECTS/project, PROJECTS)
    if base.parent!=PROJECTS.resolve() or base.name!=project:
        raise ValueError("Expected a direct project directory")
    meta=read_xml(under(base/".project",base))
    if meta.findtext("name")!=project: raise ValueError("Folder and Eclipse name differ")
    cproject=read_xml(under(base/".cproject",base))
    configs=[c.get("name") for c in cproject.findall(".//configuration") if c.get("artifactName") and c.get("name")]
    desktop=_workspace_binding(DESKTOP,project,base)
    headless=_workspace_binding(HEADLESS,project,base)
    return {"name":project,"path":str(base),"configurations":list(dict.fromkeys(configs)),
            "rtt_nature":any((n.text or "")=="org.rt-thread.studio.rttnature" for n in meta.findall(".//nature")),
            "workspace_binding":{"desktop":desktop,"headless":headless},
            "desktop_imported":desktop=="matched","headless_imported":headless=="matched"}

def list_projects():
    entries=[]
    for p in sorted(PROJECTS.iterdir()):
        if p.is_dir() and (p/".project").is_file():
            try: entries.append(project_info(p.name))
            except (ValueError,OSError,ET.ParseError) as exc: entries.append({"name":p.name,"error":str(exc)})
    return {"projects_root":str(PROJECTS), "projects":entries}

def _tool_version(tool):
    item={"path":str(tool),"version":None,"code":None,"installed":tool.is_file()}
    if item["installed"]:
        try:
            r=sp.run([tool,"--version"],cwd=tool.parent,stdin=sp.DEVNULL,capture_output=True,
                     timeout=15,creationflags=NO_WINDOW)
            lines=decode(r.stdout or r.stderr).strip().splitlines()
            item.update(version=(lines[0][:220] if lines else None),code=r.returncode)
        except (OSError,sp.SubprocessError):
            item["error"]="Tool could not return its version."
    return item


def build_versions():
    """Keep version numbers, never arbitrary tool output or local paths, in shareable reports."""
    def numeric(text):
        match=re.search(r"(?<![\d.])[0-9]+(?:\.[0-9]+){1,3}(?![\d.])",text or "")
        return match[0] if match else None
    versions={"studio":numeric(registered_version())}
    paths=tool_paths(("gcc","make"))
    for key in ("gcc","make"):
        row=_tool_version(paths[key])
        versions[key]=numeric(row["version"]) if row["code"]==0 else None
    return versions


def status():
    from studio_preflight import compiler_status
    version=registered_version()
    tools=tool_paths(())
    versions={key:_tool_version(tool) for key,tool in tools.items()}
    files=studio_components(IDE)
    base=all(files.values()) and bool(version) and versions["make"]["code"]==0
    check=compiler_status()
    compiler=bool(base and versions["gcc"]["code"]==0 and check["ready"])
    return {"installer_workspace_active":workspace_busy(IDE/"workspace"),"ok":base,"compiler_check":check,
            "ready":{"studio":base,"arm_build":compiler,"qemu":compiler and versions["qemu"]["code"]==0},
            "missing_tools":[key for key,row in versions.items() if row["code"]!=0],
            "studio_version":version,"studio":str(IDE),"components":files,"tools":versions,
            "workspace":str(DESKTOP),"workspace_active":workspace_busy(DESKTOP),"build_workspace":str(HEADLESS),
            "build_workspace_active":workspace_busy(HEADLESS)}

def inspect_elf(path):
    with path.open("rb") as stream:
        h=stream.read(52)
    if len(h)<52 or h[:6]!=b"\x7fELF\x01\x01" or struct.unpack_from("<HH",h,16)!=(2,40):
        raise ValueError("Expected a 32-bit ARM executable")
    return {"path":str(path),"bytes":path.stat().st_size,"sha256":file_sha256(path),
            "entry":hex(struct.unpack_from("<I",h,24)[0]),"arch":"Arm ELF32"}

def headless_launcher():
    # Keep private Equinox state. Studio's diagnostic plugin also opens
    # an embedded Firebird database relative to the installation directory.
    # Give the headless process a separate read-mostly copy of that dictionary
    # while loading all actual bundles and tools from the installed Studio.
    engine=HERE/"state"/"engine"
    dest=engine/"configuration"
    dest.mkdir(parents=True,exist_ok=True)
    def write_when_changed(target,data):
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.is_file() or target.read_bytes()!=data:
            target.write_bytes(data)
    source=(IDE/"studio.ini").read_text(encoding="utf-8-sig")
    ini=HERE/"state"/"headless.ini"
    args="\n".join(line for line in source.splitlines() if line.strip()!="-clean")+"\n"
    write_when_changed(ini,args.encode("utf-8"))
    dictionaries=list((IDE/"plugins").glob("org.rt-thread.studio.serial.putty_*/Firebird/DIAGNOSIS.FDB"))
    if len(dictionaries)!=1:
        raise RuntimeError("Studio diagnostic dictionary is missing or ambiguous")
    original=dictionaries[0]
    database=engine/original.relative_to(IDE)
    if not database.exists():
        # The vendor ships a small diagnostics reference here, never a user project.
        data=original.read_bytes()
        if not data or original.read_bytes()!=data:
            raise RuntimeError("Studio diagnostic reference is busy. Please retry.")
        write_when_changed(database,data)
    config=(IDE/"configuration/config.ini").read_text(encoding="utf-8-sig")
    config=config.replace("@config.dir/../p2",(IDE/"p2").as_uri())
    bundle_dir=(IDE/"plugins").as_uri().replace("file:///","file:/")+"/"
    absolute=bundle_dir.replace(":",r"\:")
    config=config.replace(r"file\:plugins/",absolute)
    config=config.replace(r"reference\:file\:org.eclipse.",r"reference\:"+absolute+"org.eclipse.")
    write_when_changed(dest/"config.ini",config.encode("utf-8"))
    relative=Path("org.eclipse.equinox.simpleconfigurator/bundles.info")
    bundles=(IDE/"configuration"/relative).read_text(encoding="utf-8-sig")
    bundles=bundles.replace(",plugins/",","+bundle_dir)
    write_when_changed(dest/relative,bundles.encode("utf-8"))
    return [LAUNCHER,"--launcher.ini",ini,"-install",engine,"-configuration",dest]

class WorkspaceBusy(RuntimeError):
    """CDT has not started. The previous build remains subject to its normal checks."""


def _require_idle(ws):
    if workspace_busy(ws):
        raise WorkspaceBusy("workspace_busy: Workspace is open. Wait for the build workspace to become idle and retry.")


def eclipse(ws, args, label, *, attempt=None):
    ws.mkdir(parents=True,exist_ok=True)
    _require_idle(ws)
    cmd=[*headless_launcher(), "--launcher.suppressErrors", "-nosplash", "-application", APP_ID,
         "-data", ws, "-no-indexer",*args]
    start=time.monotonic()
    log=LOGS/(label+".log")
    # Eclipse may leave a headless launcher waiting after a failing build.
    # Capture partial diagnostics even on timeout and never present an earlier successful log.
    from tempfile import TemporaryFile
    with TemporaryFile(dir=HERE/"state") as output:
        launch=attempt.spawn if attempt else sp.Popen
        env=process_environment()
        _require_idle(ws)
        with launch(cmd,cwd=IDE,stdin=sp.DEVNULL,stdout=output,stderr=sp.STDOUT,
                    creationflags=NO_WINDOW,env=env) as process:
            try:
                if attempt:
                    attempt.started()
                result=sp.CompletedProcess(cmd,process.wait(timeout=190))
                detail=""
            except sp.TimeoutExpired:
                process.kill()
                process.wait()
                result=sp.CompletedProcess(cmd,124)
                detail="\nerror: Studio headless operation timed out. Verify the build workspace and retry.\n"
            except BaseException:
                process.kill()
                raise
        output.seek(0)
        text=decode(output.read(32*1024*1024)).replace("\r\n","\n")+detail
        if output.read(1):
            result.returncode=125
            text=text[:10*1024*1024]+"\nerror: Studio log exceeded the bounded capture size.\n"
    _ordinary_build_file(log, LOGS)
    log.write_text("Executable: "+str(LAUNCHER)+"\nApplication: "+APP_ID+"\nWorkspace: "+str(ws)
                   +"\nArguments: "+str(args)+"\nExit: "+str(result.returncode)+"\n"+text,encoding="utf-8")
    # Studio also prints the diagnostic dictionary as example messages. Keep
    # these in the full log and leave the client's output for real diagnostics.
    output="\n".join(line for line in text.splitlines() if not line.lstrip().startswith("[sample]:"))
    return {"exit_code":result.returncode,"seconds":round(time.monotonic()-start,2),
            "log":str(log),"output_tail":output.strip()[-1300:]}

def import_project(project=DEMO,desktop=False):
    with exclusive():
        info=project_info(project)
        _require_binding(info,"desktop" if desktop else "headless")
        ws=DESKTOP if desktop else HEADLESS
        label="desktop_imported" if desktop else "headless_imported"
        if info[label] and workspace_busy(ws):
            return {"ok":True,"workspace":str(ws),"action":"already_imported","project":info}
        result=eclipse(ws,["-import",info["path"]],"import-"+("desktop" if desktop else "build"))
        info=project_info(project)
        return {"ok":bool(result["exit_code"]==0 and info[label]),"workspace":str(ws),"project":info,**result}


def demo_inputs(base):
    # The demo is small. Match source/config bytes to the ELF before allowing an incremental pass.
    digest=hashlib.sha256()
    for f in sorted(base.rglob("*")):
        rel=f.relative_to(base)
        if rel.parts[0] in {"Debug","Release",".settings"}: continue
        if f.suffix.lower() not in {".c",".s",".h",".lds",".ld",".cpp",".cc",".hpp"} and f.name not in {".project",".cproject"}: continue
        path=under(f,base)
        digest.update(rel.as_posix().encode("utf-8")+b"\x00")
        digest.update(file_sha256(path).encode("ascii"))
    return digest.hexdigest()

def atomic_data(path, data):
    """Replace a small state file without exposing partial JSON to other processes."""
    from tempfile import NamedTemporaryFile
    path=under(Path(path),HERE/"state")
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=path.parent,prefix=".rtt-",suffix=".tmp",delete=False) as temp:
        dest=Path(temp.name)
        temp.write(json.dumps(data,ensure_ascii=False,indent=2).encode("utf-8"))
        temp.flush()
        os.fsync(temp.fileno())
    try:
        # A concurrent Windows reader may briefly prevent replacing a complete record.
        for delay in (.01, .02, .04, .08, .16, None):
            try:
                os.replace(dest,path)
                break
            except OSError as error:
                if delay is None or getattr(error,"winerror",None) not in (5,32,33):
                    raise
                time.sleep(delay)
    finally:
        dest.unlink(missing_ok=True)

def is_sim_project(project):
    if project==DEMO: return True
    if not SAFE_NAME.fullmatch(project): return False
    path=under(HERE/"state"/"sim-projects"/(project+".json"),HERE/"state")
    if not path.is_file(): return False
    policy=json.loads(path.read_text(encoding="utf-8"))
    return (policy.get("project")==project and policy.get("profile")=="stm32f407-atk-explorer"
            and policy.get("template")==DEMO and policy.get("path")==str((PROJECTS/project).resolve()))

def simulation_logs(project):
    if not is_sim_project(project): raise ValueError("Only the Studio QEMU template and its registered copies are supported.")
    folder=LOGS if project==DEMO else under(LOGS/"projects"/project,LOGS)
    folder.mkdir(parents=True,exist_ok=True)
    return folder

def build_inputs(base, configurations=("Debug","Release"), files_by_path=None):
    """Fingerprint local source and build settings. Generated output and VCS metadata are excluded."""
    extensions={".c",".h",".hpp",".cc",".cpp",".s",".lds",".ld",".sct",".inc",".hxx",".cxx",".ldscript",".def",".a",".lib",".asm",".inl",".mk",".ioc",".ini"}
    names={".project",".cproject",".config","makefile","makefile.targets","sconstruct","sconscript",
           "kconfig","rtconfig.py","org.eclipse.cdt.core.prefs","cmakelists.txt","profile.json"}
    ignore={n.casefold() for n in configurations}|{".git",".svn",".metadata","__pycache__",".cache","build"}
    digest=hashlib.sha256()
    count=0
    def fail(exc):
        raise exc
    for current,dirs,files in os.walk(base,followlinks=False,onerror=fail):
        here=Path(current)
        keep=[]
        for name in sorted(dirs):
            if name in {".git",".svn","__pycache__",".metadata",".cache"}: continue
            if here==base and name.casefold() in ignore: continue
            directory=here/name
            if directory.is_symlink() or directory.is_junction(): raise ValueError("External source directories are not supported: "+name)
            keep.append(name)
        dirs[:]=keep
        for name in sorted(files):
            path=here/name
            if path.suffix.lower() not in extensions and name.casefold() not in names: continue
            if path.is_symlink() or not path.is_file(): raise ValueError("Invalid source path: "+name)
            count+=1
            if count>60000: raise ValueError("Too many input files.")
            relative=path.relative_to(base).as_posix()
            fingerprint=file_sha256(path)
            if files_by_path is not None: files_by_path[relative]=fingerprint
            digest.update(relative.encode("utf-8")+b"\x00")
            digest.update(fingerprint.encode("ascii"))
    return digest.hexdigest()

def build_context(project,configuration):
    info=project_info(project)
    if not SAFE_NAME.fullmatch(configuration) or configuration not in info["configurations"]:
        raise ValueError("Unknown or invalid project configuration")
    base=Path(info["path"])
    if (base/configuration).is_symlink() or (base/configuration).is_junction():
        raise ValueError("Linked build output is not supported")
    out=under(base/configuration,base)
    key=project+"-"+configuration
    # A link to an archived success must never reinstate a failed build.
    record=_ordinary_build_file(HERE/"state"/(key+".json"),HERE/"state")
    return info,base,out,key,record

def _regenerated_target(before,after):
    # Studio 2.3.1 writes one of these exact two makefile.targets versions for the
    # F407 demonstration when switching between GUI and headless workspaces.
    expected={hashlib.sha256(raw).hexdigest() for raw in
              (b"\r\n\r\n*.elf:\r\n",b"\r\n\r\n*.elf: $(wildcard ../board/link.lds)\r\n")}
    return (set(before)==set(after) and "board/link.lds" in after and
            {before.get("makefile.targets"),after.get("makefile.targets")}==expected and
            all(after[n]==before[n] for n in before if n!="makefile.targets"))

def toolchain_snapshot():
    paths=tool_paths(("gcc","make"))
    return {k:file_sha256(paths[k]) for k in ("gcc","make")}


def _ordinary_build_file(path, root):
    if (path != under(path, root) or path.is_symlink() or path.is_junction() or
            (os.path.lexists(path) and (not path.is_file() or path.stat().st_nlink != 1))):
        raise ValueError("Expected a local, unlinked build record or log.")
    return path


def build_history_file(project, configuration, name):
    """Keep attempt and historical records separate from the current ELF authority."""
    if name not in ("attempt.json", "success.json", "success.log"):
        raise ValueError("Invalid build history entry.")
    key=hashlib.sha256((project+"\0"+configuration).encode("utf-8")).hexdigest()[:32]
    folder=HERE/"state"/"build-history"/key
    for parent in (HERE/"state", folder.parent, folder):
        if (parent.is_symlink() or parent.is_junction() or
                (os.path.lexists(parent) and not parent.is_dir())):
            raise ValueError("Unexpected build history folder.")
    return _ordinary_build_file(folder/name, HERE/"state")


def _blocked_reason(exc):
    if isinstance(exc, WorkspaceBusy): return "workspace_busy"
    text=str(exc).lower()
    if "same-named project" in text: return "workspace_binding"
    if "missing gcc" in text or "missing make" in text: return "toolchain_missing"
    if "compiler changed" in text: return "toolchain_changed"
    if "diagnostic" in text: return "studio_components"
    if "inputs changed" in text: return "inputs_changed"
    if "profile" in text or "board" in text: return "board_profile"
    if isinstance(exc,OSError): return "launch_io"
    return "preflight_blocked"


class _BuildAttempt:
    """Only an actual CDT launch retires a successful record. Keep one previous copy."""
    def __init__(self, project, configuration, key, record):
        self.project=project
        self.configuration=configuration
        self.record=record
        self.log=LOGS/("build-"+key+".log")
        self.blank={"project":project,"configuration":configuration,"status":"started",
                    "timestamp":time.strftime("%Y-%m-%d %H:%M:%S")}
        self.launched=self.done=False

    def history(self, name):
        return build_history_file(self.project, self.configuration, name)

    def read_previous(self):
        if self.record != HERE/"state"/(self.project+"-"+self.configuration+".json"):
            raise ValueError("Unexpected build record path.")
        _ordinary_build_file(self.record,HERE/"state")
        _ordinary_build_file(self.log,LOGS)
        if self.record.is_file() and self.record.stat().st_size > 512*1024:
            raise ValueError("Unexpected build record size.")
        self.raw=self.record.read_bytes() if self.record.is_file() else None
        self.old=json.loads(self.raw) if self.raw is not None else {}
        if (not isinstance(self.old,dict) or self.old.get("project",self.project)!=self.project or
                self.old.get("configuration",self.configuration)!=self.configuration):
            raise ValueError("Ambiguous project/configuration pair in build metadata")
        return self.old

    def note(self, status, code):
        atomic_data(self.history("attempt.json"),
                    dict(self.blank,status=status,code=code,launched=self.launched))

    def spawn(self, *args, **kwargs):
        from tempfile import NamedTemporaryFile
        archive=self.history("success.json")
        archive.parent.mkdir(parents=True,exist_ok=True)
        # Close the gap between checking workspace availability and launching CDT.
        # Only the current record permits checking an ELF. Retire it before spawning
        # so even a killed MCP process cannot expose a previous success as current.
        retire=bool(self.old and self.old.get("status","succeeded")=="succeeded")
        if retire and self.log.is_file() and self.log.stat().st_size<=32*1024*1024:
            data=_ordinary_build_file(self.log,LOGS).read_bytes()
            if hashlib.sha256(data).hexdigest()==self.old.get("build_log_sha256"):
                target=self.history("success.log")
                with NamedTemporaryFile(dir=target.parent,delete=False) as f:
                    temp=Path(f.name)
                    f.write(data)
                try: os.replace(temp,target)
                finally: temp.unlink(missing_ok=True)
        if (_ordinary_build_file(self.record,HERE/"state").read_bytes()
                if self.record.is_file() else None)!=self.raw:
            raise ValueError("Build metadata changed during preparation.")
        _require_idle(HEADLESS)
        if retire: os.replace(self.record,archive)
        try:
            proc=sp.Popen(*args,**kwargs)
        except BaseException:
            if retire:
                # On Windows rename cannot replace an intervening writer's record.
                archive.rename(self.record)
            raise
        self.launched=True
        return proc

    def started(self):
        atomic_data(self.record,self.blank)
        self.note("started","building")
        _ordinary_build_file(self.log,LOGS).write_text(
            f"Building {self.project}/{self.configuration}. No completed build yet.\n",encoding="utf-8")

    def finish(self, meta, code):
        self.note(meta["status"],code)
        atomic_data(self.record,meta)
        self.done=True

    def interrupt(self, exc):
        if self.done: return
        if not self.launched:
            self.note("blocked",_blocked_reason(exc))
            return
        # Never downgrade a launch failure to an ordinary preflight refusal.
        meta=dict(self.blank,status="failed",reason=[str(exc)[:250]])
        try:
            with _ordinary_build_file(self.log,LOGS).open("a",encoding="utf-8") as f:
                f.write("\nerror: Studio operation failed ("+type(exc).__name__+").\n")
            meta["build_log_sha256"]=file_sha256(self.log)
        finally:
            self.finish(meta,"build_interrupted")


def build(project=DEMO,configuration="Debug",rebuild=False,*,_retry=True,_expected=None):
    with exclusive():
        info,base,out,key,record=build_context(project,configuration)
        attempt=_BuildAttempt(project,configuration,key,record)
        try:
            _require_idle(HEADLESS)
            _require_binding(info,"headless")
            old=attempt.read_previous()
            before={p.name:(p.stat().st_mtime_ns,file_sha256(under(p,out))) for p in out.glob("*.elf")}
            sim=is_sim_project(project) and configuration=="Debug"
            hardware=False
            if not sim and configuration=="Debug" and (HERE/"state/board-projects"/(project+".json")).is_file():
                import studio_board
                try:
                    hardware=bool(studio_board.identify(project)["hardware_only"])
                except (OSError,ValueError):
                    if rebuild:raise
            if rebuild and not (sim or hardware):
                raise ValueError("Clean build requires a registered Debug project with an intact board profile.")
            tools_before=toolchain_snapshot()
            versions=build_versions()
            if old.get("toolchain_sha256") and old["toolchain_sha256"]!=tools_before:
                if not (sim or hardware):
                    if out.exists() and any(out.iterdir()):
                        raise ValueError("Compiler changed. Clean this trusted project in Studio, then retry.")
                else:
                    rebuild=True
            starting={}
            start_hash=build_inputs(base,info["configurations"],starting)
            if _expected is not None and start_hash!=_expected:
                raise ValueError("Inputs changed before the verification rebuild. Save the project and retry.")
            # Older demo records predate the broader fingerprint. Migrate with a fresh build.
            if sim and old and not old.get("schema") and old.get("input_hash"):
                rebuild=True
            args=["-import",str(base),"-cleanBuild" if rebuild else "-build",project+"/"+configuration]
            logfile=attempt.log
            result=eclipse(HEADLESS,args,"build-"+key,attempt=attempt)
            info=project_info(project)
            finished={}
            inputs=build_inputs(base,info["configurations"],finished)
            artifacts=[]
            for p in sorted(out.glob("*.elf")):
                if p.is_symlink() or not p.is_file(): raise ValueError("Unexpected ELF file")
                artifact=inspect_elf(under(p,out))
                artifact["newly_written"]=(p.stat().st_mtime_ns,artifact["sha256"])!=before.get(p.name)
                artifact["matches_previous_build"]=(old.get("elf_hashes",{}).get(p.name)==artifact["sha256"] and old.get("input_hash")==inputs)
                artifacts.append(artifact)
            reason=[]
            if result["exit_code"]!=0: reason.append("Studio exited with an error.")
            if tools_before!=toolchain_snapshot():reason.append("Compiler or Make changed during this build.")
            if not info["headless_imported"]: reason.append("Project import failed.")
            if start_hash!=inputs:
                changes=sorted(n for n in set(starting)|set(finished) if starting.get(n)!=finished.get(n))
                reason.append("Files changed during the build: "+", ".join(changes[:12]))
            if not artifacts: reason.append("No ARM ELF was generated.")
            if len(artifacts)>1: reason.append("Multiple ARM ELFs. Choose a configuration producing one image. Candidates: "+", ".join(Path(a["path"]).name for a in artifacts[:10]))
            from studio_artifacts import _parse_log
            full_log=decode(Path(result["log"]).read_bytes())
            report=_parse_log(full_log,base,configuration,10)
            if report["build_ok"] is not True:
                reason.append("Studio did not finish a successful compile. See studio_diagnostics.")
            headers=re.findall(r"(?im)^\s*[\d:.\s]*\*{3,}\s*(.*?)build of configuration (.+?) for project (.+?)\s*\*{3,}",full_log)
            if not headers or "clean" in headers[-1][0].lower() or headers[-1][1:]!=(configuration,project):
                reason.append("No completed compilation for this project and configuration.")
            if sim and not any(Path(a["path"]).name=="rtthread.elf" for a in artifacts):
                reason.append("The simulation requires rtthread.elf.")
            if any(not (a["newly_written"] or (not rebuild and a["matches_previous_build"])) for a in artifacts):
                reason.append("Existing ELF cannot be attributed to this source. Rebuild the project.")
            if ((sim or hardware) and _retry and start_hash!=inputs and _regenerated_target(starting,finished)
                and not any(not message.startswith(("Files changed during the build:", "Existing ELF cannot")) for message in reason)):
                # Discard the transitional image. A full second pass must succeed without any drift.
                first={"reason":"Studio regenerated makefile.targets","first_seconds":result["seconds"],
                       "first_log_sha256":file_sha256(logfile),"old_sha256":starting["makefile.targets"],
                       "new_sha256":finished["makefile.targets"]}
                attempt.finish(dict(attempt.blank,status="failed",reason=reason,
                                    build_log_sha256=first["first_log_sha256"]),"verification_required")
                second=build(project,configuration,True,_retry=False,_expected=inputs)
                second["verification_rebuild"]=first
                second["seconds"]=round(second["seconds"]+first["first_seconds"],2)
                return second
            ok=not reason
            if ok:
                unchanged=(not any(a["newly_written"] for a in artifacts) and old.get("input_hash")==inputs)
                stamp=old["timestamp"] if unchanged else time.strftime("%Y-%m-%d %H:%M:%S")
                counts={k:(report.get("summary") or {}).get(k) for k in ("errors","warnings")}
                meta={"project":project,"configuration":configuration,"status":"succeeded","timestamp":stamp,
                      "build_summary":dict(counts,reused_elf=unchanged),"build_versions":versions,
                      "schema":2,"input_hash":inputs,"toolchain_sha256":tools_before,"elf_hashes":{Path(a["path"]).name:a["sha256"] for a in artifacts},
                      "map_hashes":{p.name:file_sha256(under(p,out)) for p in out.glob("*.map") if p.is_file() and not p.is_symlink()},
                      "build_log_sha256":file_sha256(Path(result["log"]))}
                attempt.finish(meta,"built")
            else:
                attempt.finish(dict(attempt.blank,status="failed",reason=reason,build_log_sha256=file_sha256(logfile)),
                               "timeout" if result["exit_code"]==124 else "build_failed")
            return {"ok":ok,"project":project,"configuration":configuration,"artifacts":artifacts,
                    "reasons":reason,"input_hash":inputs,"summary":report.get("summary"),"diagnostics":report["diagnostics"],**result}
        except BaseException as exc:
            attempt.interrupt(exc)
            raise

def checked_build(project=DEMO,configuration="Debug"):
    info,base,out,_,record=build_context(project,configuration)
    if not record.is_file(): raise ValueError("Run studio_build before inspecting the firmware.")
    meta=json.loads(record.read_text(encoding="utf-8"))
    if meta.get("project")!=project or meta.get("configuration")!=configuration:
        raise ValueError("Metadata does not belong to this build.")
    if meta.get("status","succeeded")!="succeeded":
        raise ValueError("Latest build did not succeed. Run studio_diagnostics and then rebuild.")
    if meta.get("toolchain_sha256") and meta["toolchain_sha256"]!=toolchain_snapshot():
        raise ValueError("Compiler or Make changed since the last successful build.")
    hashes=meta.get("elf_hashes",{})
    if len(hashes)!=1: raise ValueError("Expected exactly one checked ARM ELF.")
    name,sha=next(iter(hashes.items()))
    if Path(name).name!=name or not name.lower().endswith(".elf"): raise ValueError("Unexpected firmware name.")
    executable=under(out/name,out)
    if not executable.is_file() or (out/name).is_symlink(): raise ValueError("Rebuild the missing firmware.")
    if meta.get("schema")==2: inputs=build_inputs(base,info["configurations"])
    elif project==DEMO and configuration=="Debug": inputs=demo_inputs(base)
    else: raise ValueError("Rebuild this project to record its input files.")
    if meta.get("input_hash")!=inputs or sha!=file_sha256(executable):
        raise ValueError("Sources or binary changed. Build again through studio_build before testing.")
    return executable,meta

def checked_demo(project=DEMO):
    if not is_sim_project(project): raise ValueError("Use the registered STM32F407 QEMU demo or one of its copies.")
    elf,meta=checked_build(project,"Debug")
    if elf.name!="rtthread.elf": raise ValueError("The simulator requires rtthread.elf.")
    return elf,meta

def project_desktop(project):
    """Open the Studio product in its own GUI workspace, using the normal user account."""
    info=project_info(project)
    _require_binding(info,"desktop")
    if not info["desktop_imported"]:
        raise ValueError("Call studio_import with desktop=true before opening this project.")
    details={"workspace":str(DESKTOP),"project":project,"requested_project":project,"active_project_verified":False}
    if workspace_busy(DESKTOP):
        return dict(details,ok=True,action="already_open",note="工作区已打开。请在 Studio 工程树中核对当前选择，后台操作始终按传入的工程名执行。")
    # Keep the interactive user workspace independent from the default UI and
    # the build workspace. Use the same vendor product, JVM and installed SDK.
    conf=HERE/"state"/"desktop-configuration"
    rel=Path("org.eclipse.equinox.simpleconfigurator/bundles.info")
    (conf/rel).parent.mkdir(parents=True,exist_ok=True)
    config=(IDE/"configuration/config.ini").read_text(encoding="utf-8-sig")
    config=config.replace("@config.dir/../p2",(IDE/"p2").as_uri())
    for target,data in ((conf/"config.ini",config.encode("utf-8")),
                        (conf/rel,(IDE/"configuration"/rel).read_bytes())):
        if not target.exists() or target.read_bytes()!=data:
            target.write_bytes(data)
    cmd=[LAUNCHER,"--launcher.ini",IDE/"studio.ini","-configuration",conf,
         "-product","org.rt-thread.studio.application.product",
         "-application","org.rt-thread.studio.application.application",
         "-data",DESKTOP,"-showlocation","-nosplash"]
    process=sp.Popen(cmd,cwd=IDE,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,
                     creationflags=NO_WINDOW,env=process_environment(),close_fds=True)
    for _ in range(150):
        if workspace_busy(DESKTOP) or process.poll() is not None: break
        time.sleep(.5)
    return dict(details,ok=workspace_busy(DESKTOP),action="opened_project_workspace",
                pid=process.pid,exit_code=process.poll(),note="Verify the visible workbench and any required sign-in.")

def open_desktop(project=""):
    """Use normal Windows launch behavior, including any vendor-required UAC prompt."""
    with exclusive():
        if project: return project_desktop(project)
        for folder in (DESKTOP, IDE/"workspace"):
            if workspace_busy(folder):
                return {"ok":True,"workspace":str(folder),"action":"already_open",
                        "note":"Active workspace detected. No second GUI was launched."}
        os.startfile(str(IDE/"studio.exe"),"open",arguments='-data "' + str(DESKTOP) + '"',cwd=str(IDE))
        for _ in range(100):
            if workspace_busy(DESKTOP): break
            time.sleep(0.5)
        return {"ok":workspace_busy(DESKTOP),"workspace":str(DESKTOP),"action":"launch_requested",
                "note":"Workspace lock checked. Interactive login may be required."}

@contextmanager
def prepared_image(elf: Path, objcopy: Path):
    """Convert the checked Studio ELF to a temporary raw image for Studio QEMU 4.2."""
    from tempfile import TemporaryDirectory
    identity=inspect_elf(elf)
    with TemporaryDirectory(dir=HERE/"state",prefix="firmware-") as d:
        binary=Path(d)/"rtthread.bin"
        sp.run([objcopy,"-O","binary",elf,binary],capture_output=True,check=True,creationflags=NO_WINDOW,timeout=20)
        with binary.open("rb") as stream:
            initial_sp, reset_handler = struct.unpack("<II", stream.read(8))
        if not 0x20000000 < initial_sp <= 0x20020000 or reset_handler != int(identity["entry"],16):
            raise ValueError("Unexpected reset vector in generated Cortex-M image")
        identity["raw_sha256"]=file_sha256(binary)
        identity["raw_bytes"]=binary.stat().st_size
        if file_sha256(elf)!=identity["sha256"]: raise RuntimeError("Firmware changed during image conversion.")
        yield binary,identity

def run_virtual_board(elf, binary, identity, emulator, uart_log):
    """Query running RT-Thread FinSH, then validate sequence, delivery counts and identity."""
    from tempfile import TemporaryFile
    cmd=[emulator,"-M","stm32f407-atk-explorer","-display","none","-monitor","none",
         "-serial","stdio","-nic","none","-no-reboot","-kernel",binary]
    started=time.monotonic()
    def text():
        return uart_log.read_text(encoding="ascii",errors="replace")
    def send(proc,line):
        if proc.poll() is not None: raise RuntimeError("Emulator exited prematurely")
        for byte in (line+"\n").encode("ascii"):
            proc.stdin.write(bytes([byte]))
            proc.stdin.flush()
            time.sleep(.065)
        time.sleep(.42)
    with uart_log.open("wb",buffering=0) as uart, TemporaryFile() as errors:
        proc=sp.Popen(cmd,stdin=sp.PIPE,stdout=uart,stderr=errors,creationflags=NO_WINDOW)
        try:
            until=time.monotonic()+14
            while time.monotonic()<until and proc.poll() is None and "seq=4 " not in text():
                time.sleep(.15)
            if "seq=4 " in text():
                for command in ("list thread","list device","list msgqueue","stats"):
                    send(proc,command)
                for _ in range(10):
                    time.sleep(3.65)
                    send(proc,"stats")
                    matches=re.findall(r"received=(\d+)",text())
                    if matches and int(matches[-1])>=100: break
        finally:
            if proc.poll() is None: proc.terminate()
            proc.wait(timeout=8)
            proc.stdin.close()
        errors.seek(0)
        warnings=decode(errors.read(2048)).strip()
    log=text()
    rows=[tuple(map(int,m)) for m in re.findall(r"sent=(\d+) received=(\d+) gaps=(\d+) errors=(\d+)",log)]
    ticks=[tuple(map(int,m)) for m in re.findall(r"seq=(\d+) tick=(\d+)",log)]
    checks={
        "version":"5.2.1 build" in log,
        "sample_identity":(elf.parent.parent.name+" | STM32F407 | simulation only") in log,
        "first_four":[x for x,_ in ticks]==[1,2,3,4],
        "clock_advances":len(ticks)>=4 and all(b[1]>a[1] for a,b in zip(ticks,ticks[1:])),
        "threads":all(re.search(r"^"+n+r"\s+\d+\s+",log,re.M) for n in ("stamp","main","tshell","tidle0")),
        "uart":bool(re.search(r"^uart1\s+Character Device",log,re.M)),
        "queue":bool(re.search(r"^samples\s+\d+",log,re.M)),
        "at_least_100":len(rows)>=2 and rows[-1][1]>=100 and rows[-1][1]>rows[0][1],
        "in_order":bool(rows) and all(s==r and g==f==0 for s,r,g,f in rows),
        "no_fault":not re.search(r"assert failed|hard fault|command not found|queue full",log,re.I),
        "no_unexpected_diagnostics":all(line.endswith("warning: nic stm32f4xx_mac.0 has no peer") for line in warnings.splitlines()),
        "same_raw_binary":file_sha256(binary)==identity["raw_sha256"],
        "same_executable":file_sha256(elf)==identity["sha256"],
    }
    return {"ok":all(checks.values()),"target":"Studio QEMU STM32F407 stm32f407-atk-explorer",
            "firmware":identity,"serial_log":str(uart_log),"seconds":round(time.monotonic()-started,2),
            "last_sample":dict(zip(["sent","received","gaps","errors"],rows[-1])) if rows else {},
            "checks":checks,"stderr":warnings}

def run_demo(kind, project=DEMO):
    from virtual_board import run_led_test
    runner={"queue":run_virtual_board,"led":run_led_test}[kind]
    with exclusive():
        executable,meta=checked_demo(project)
        folder=simulation_logs(project)
        tools=tool_paths()
        result_path=folder/(kind+"-test.json")
        uart=folder/(kind+"-uart.log")
        result_path.write_text(json.dumps({"ok":False,"state":"started","started":time.strftime("%Y-%m-%d %H:%M:%S")}),encoding="utf-8")
        try:
            with prepared_image(executable,tools["gcc"].with_name("arm-none-eabi-objcopy.exe")) as (binary,identity):
                if identity["sha256"]!=meta["elf_hashes"]["rtthread.elf"]: raise RuntimeError("ELF changed during startup.")
                answer=runner(executable,binary,identity,tools["qemu"],uart)
                if checked_demo(project)[1]!=meta: raise RuntimeError("Rebuilt during simulation. Please restart.")
                answer.update(project=project,timestamp=time.strftime("%Y-%m-%d %H:%M:%S"),build_time=meta["timestamp"],
                              input_hash=meta["input_hash"],log_sha256=file_sha256(uart))
        except Exception as exc:
            result_path.write_text(json.dumps({"ok":False,"state":"failed","error":str(exc)[:300]}),encoding="utf-8")
            raise
        result_path.write_text(json.dumps(answer,indent=2),encoding="utf-8")
        return answer

def queue_test(project=DEMO):
    return run_demo("queue",project)

def demo_results(project=DEMO):
    """Only mark a test current if the saved sources, image, run and evidence still match."""
    with exclusive():
        if not is_sim_project(project):raise ValueError("Select a registered simulation project.")
        try: _,meta=checked_demo(project)
        except (ValueError,OSError) as exc:
            return {"ok":True,"all_passed":False,"project":project,"current_build":False,"reason":str(exc)[:220],
                    "next_step":"Inspect studio_diagnostics and rebuild with studio_verify(rebuild=true).","tests":{}}
        folder=simulation_logs(project)
        reports={}
        for kind in ("queue","led"):
            result_path=folder/(kind+"-test.json")
            uart=folder/(kind+"-uart.log")
            try:
                row=json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() and result_path.stat().st_size<2*1024*1024 else {}
            except (ValueError,OSError):row={}
            if not isinstance(row,dict) or not isinstance(row.get("checks"),dict) or not isinstance(row.get("firmware"),dict):row={}
            checks=row.get("checks",{})
            current=bool(row.get("ok") is True and checks and all(v is True for v in checks.values()) and
                        row.get("project")==project and row.get("serial_log")==str(uart) and
                        row.get("firmware",{}).get("sha256")==meta["elf_hashes"]["rtthread.elf"] and
                        row.get("build_time")==meta["timestamp"] and row.get("input_hash")==meta["input_hash"] and
                        uart.is_file() and row.get("log_sha256")==file_sha256(uart))
            reports[kind]={"current_and_passed":current, "checks_passed":sum(checks.values()) if current else 0,
                           "result":str(result_path), "serial_log":str(uart)}
            if current:
                for field in ("timestamp","last_sample","monitor","auto_flips_observed","seconds"):
                    if field in row: reports[kind][field]=row[field]
            else: reports[kind]["next_step"]="Call studio_test_"+kind
        return {"ok":True,"project":project,"current_build":True,"build_time":meta["timestamp"],"elf_sha256":meta["elf_hashes"]["rtthread.elf"],
                "all_passed":all(r["current_and_passed"] for r in reports.values()),"tests":reports}
