"""Install the exact Studio SDK archives reviewed for this release.

Only the published catalogue can specify origins, digests or install paths.
Nothing is fetched by a preview. No installer, hook or binary from an archive
is run in this module. Package transactions never modify a project.
"""
from __future__ import annotations

import hashlib
import http.client
import urllib.error
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import time
import urllib.request
import uuid
import zipfile

import studio_core as core

HERE = Path(__file__).resolve().parent
LOCK = HERE / "sdk-catalog.json"
LOCK_HASH = "1d2b47eabfefbb815891e358375d2ea11dd716b3ea32c9f82ba16d82e00da447"
FOLDERS = {"csp":"Chip_Support_Packages", "bsp":"Board_Support_Packages",
           "gcc":"ToolChain_Support_Packages", "qemu":"Debugger_Support_Packages",
           "stlink":"Debugger_Support_Packages"}
IDENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._+-]{0,90}")
DEVICE = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?")
RESERVED = re.compile(r'[\x00-\x1f<>:"\\|?*]')
BLOCK = 1024 * 1024
MAX_CACHE_ATTEMPTS = 3


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def catalog():
    data = LOCK.read_bytes()
    require(hashlib.sha256(data).hexdigest() == LOCK_HASH, "SDK 清单不匹配，请使用同一版本完整安装包。")
    doc = json.loads(data)
    for key, row in doc["packages"].items():
        require(row["kind"] in FOLDERS and all(IDENT.fullmatch(value) for value in
                (key, row["name"], row["vendor"], row["version"], row["repo"], row["tag"])),
                "不支持的 SDK 包名。")
        require(row["repo"].startswith("sdk-") and re.fullmatch("[0-9a-f]{64}", row["sha256"]),
                "SDK 来源或摘要无效。")
    return doc


def package_url(row):
    return "https://codeload.github.com/RT-Thread-Studio/{}/zip/refs/tags/{}".format(row["repo"],row["tag"])


def package_name(row):
    return row["repo"] + "-" + row["tag"] + ".zip"


def _ordinary(path, directory=True):
    require(not path.is_symlink() and not path.is_junction(), "拒绝操作链接路径 "+str(path))
    if os.path.lexists(path):
        if directory:
            require(path.is_dir(), "目录位置已被文件占用 "+str(path))
        else:
            require(path.is_file() and path.stat().st_nlink == 1, "需要独立普通文件 "+str(path))
    return path


def _child(parent, *parts):
    path = _ordinary(parent)
    for part in parts:
        require(part not in ("",".","..") and not RESERVED.search(part) and "/" not in part,
                "支持包路径无效。")
        path = _ordinary(path / part)
    return path


def cache_root():
    return _child(core.HERE, "state", "sdk-cache")


def _history():
    return _ordinary(_child(core.HERE, "state") / "sdk-install.json",False)


def install_path(row):
    return _child(core.IDE, "repo", "Extract", FOLDERS[row["kind"]],
                  row["vendor"], row["name"], row["version"])


def _marker(path, relative):
    parts = PurePosixPath(relative).parts
    return _ordinary(_child(path,*parts[:-1])/parts[-1], False)


def inventory(row, check_cache=True):
    target = install_path(row)
    markers = {n:_marker(target,n) for n in row["markers"]}
    signatures = {}
    if target.exists():
        for name, marker in markers.items():
            if marker.is_file() and 0 < marker.stat().st_size <= 256*BLOCK:
                signatures[name] = core.file_sha256(marker)
    state = ("missing" if not target.exists() else "incomplete" if set(signatures)!=set(markers)
             else "matched" if signatures==row["markers"] else "different")
    path = _ordinary(cache_root()/package_name(row), False)
    cache = ("absent" if not path.is_file() else "not_checked" if not check_cache else
             "verified" if path.stat().st_size==row["size"] and core.file_sha256(path)==row["sha256"] else "invalid")
    return {"name":row["name"], "kind":row["kind"],"version":row["version"],
            "installed":state, "marker_sha256":signatures, "cache":cache, "cached_file":str(path),
            "destination":str(target), "bytes":row["size"],"expanded_bytes":row["expanded"],
            "sha256":row["sha256"],"source":package_url(row),
            "metadata_version":row.get("metadata_version"),"board_chip":row.get("chip")}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("归档下载遇到重定向，请核对清单并改用预先缓存。")


class _TemporaryTransfer(RuntimeError):
    """A truncated response or a temporary transport failure, never a file or validation error."""


def _receive(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            if exc.code not in (408, 500, 502, 503, 504):
                raise
            exc.close()
        raise _TemporaryTransfer("下载时连接中断，可重新预览后台缓存或使用离线包。") from exc


def _archive(row, offline, journal=None, started=None):
    """Resume only private partials. Never expose unverified bytes as a ZIP or overwrite a ZIP."""
    folder=cache_root()
    file=_ordinary(folder/package_name(row),False)
    if file.is_file():
        require(file.stat().st_size==row["size"] and core.file_sha256(file)==row["sha256"],
                "本地缓存与已锁定版本不符，请先将冲突文件另存。")
        return file
    require(not offline,"离线缓存缺少 "+file.name)
    folder.mkdir(parents=True,exist_ok=True)
    temp=_child(folder,".transfers")
    temp.mkdir(exist_ok=True)
    require(re.fullmatch(r"[0-9a-f]{64}",row["sha256"]), "无效的归档标识。")
    part=_ordinary(temp/(row["sha256"]+".part"),False)
    size=row["size"]
    offset=part.stat().st_size if part.is_file() else 0
    require(offset<=size,"暂存文件大于清单，请先保留并移出异常文件。")
    if journal:
        journal.check()
    if offset<size:
        require(shutil.disk_usage(folder).free>size-offset+16*BLOCK,"没有足够空间缓存官方压缩包。")
        opener=urllib.request.build_opener(_NoRedirect())
        headers={"User-Agent":"RT-Thread-Studio-MCP/3","Accept-Encoding":"identity"}
        if offset:
            headers["Range"]="bytes="+str(offset)+"-"
        if started is None:
            started=time.monotonic()
        try:
            req=urllib.request.Request(package_url(row),headers=headers)
            try:
                response=_receive(opener.open,req,timeout=45)
            except urllib.error.HTTPError as exc:
                if not offset or exc.code!=416:
                    raise
                exc.close()
                if journal:
                    journal.check()
                headers.pop("Range")
                response=_receive(opener.open,urllib.request.Request(package_url(row),headers=headers),timeout=45)
                offset=0
            with response:
                if response.status==206:
                    require(offset and response.headers.get("Content-Range")==f"bytes {offset}-{size-1}/{size}",
                            "续传范围与清单不符，已停止下载。")
                else:
                    require(response.status==200,"官方索引下载失败。")
                    offset=0  # A server may ignore Range and return the complete archive.
                if journal:
                    journal.progress(offset,size,offset,force=True)
                _ordinary(part,False)
                with part.open("r+b" if part.exists() else "xb") as out:
                    if offset:
                        require(os.fstat(out.fileno()).st_size==offset,"暂存文件已发生变化，请重新预览。")
                        out.seek(offset)
                    else:
                        out.truncate(0)
                    while True:
                        if journal:
                            journal.check()
                        chunk=_receive(response.read,128*1024)
                        if not chunk:break
                        require(out.tell()+len(chunk)<=size,"下载文件超出指定版本大小。")
                        deadline=3600 if journal and journal.doc["background"] else 420
                        require(time.monotonic()-started<deadline,"支持包下载超时，可重新预览后台缓存。")
                        out.write(chunk)
                        if journal:
                            journal.progress(out.tell(),size,offset)
                    out.flush()
                    os.fsync(out.fileno())
        except (OSError,http.client.HTTPException) as error:
            if journal:
                journal.check()
            raise RuntimeError("无法下载已锁定的支持包 "+file.name+"。可重新预览后台缓存，或使用离线包。") from error
    _ordinary(part,False)
    if journal:
        journal.check()
        journal.update("verifying",current_bytes=part.stat().st_size,current_total=size)
    if part.stat().st_size<size:
        raise _TemporaryTransfer("下载未完成，下次缓存会尝试续传。")
    require(part.stat().st_size==size,"暂存文件与指定大小不符，请核对。")
    if core.file_sha256(part)!=row["sha256"]:
        # Retain a mismatched response for inspection. Never reuse it as a cache entry.
        _ordinary(part,False).rename(temp/("rejected-"+uuid.uuid4().hex+".part"))
        raise ValueError("官方归档 SHA-256 不符，未发布缓存。请核对清单或重新获取。")
    if journal:
        journal.check()
    _ordinary(folder)
    require(not os.path.lexists(file),"缓存目录发生变化，重新预览。")
    _ordinary(part,False).rename(file)
    return file


def fetch_all(plan,packages,journal):
    files={}
    for key in plan["changes"]:
        row=packages[key]
        journal.check()
        attempts=MAX_CACHE_ATTEMPTS if journal.doc["background"] and not plan["offline"] else 1
        started=time.monotonic()
        for attempt in range(1,attempts+1):
            journal.check()
            journal.update("checking",package=key,current_bytes=0,current_total=row["size"],resumed_bytes=0,
                           attempt=attempt,max_attempts=attempts)
            try:
                files[key]=_archive(row,plan["offline"],journal,started)
                break
            except _TemporaryTransfer:
                journal.check()
                if attempt==attempts or time.monotonic()-started>=3600:
                    raise
                journal.update("retrying")
                # Keep cancellation responsive while waiting one or two seconds.
                for _ in range(5*attempt):
                    journal.check()
                    time.sleep(.2)
        journal.cached(key,row["size"] if next(p for p in plan["packages"] if p["id"]==key)["cache"]=="absent" else 0)
    return files


def _members(archive, row):
    entries = archive.infolist()
    require(0<len(entries)<=40000 and archive.comment.decode("ascii")==row["commit"],
            "压缩包的版本或文件数异常。")
    seen = set()
    files = []
    total = 0
    for item in entries:
        name = item.filename
        parts = name.rstrip("/").split("/")
        require(item.orig_filename==name and parts[0]==row["root"] and
                all(p and p not in (".","..") and not RESERVED.search(p) and not DEVICE.fullmatch(p)
                    and not p.endswith((" ",".")) for p in parts),
                "压缩包中存在无法部署的路径。")
        require(not item.flag_bits & 1 and stat.S_IFMT(item.external_attr>>16) in
                (0,stat.S_IFREG,stat.S_IFDIR),"不接受链接、加密文件或特殊文件。")
        key = "/".join(parts).casefold()
        require(key not in seen, "压缩包路径冲突。")
        seen.add(key)
        if item.is_dir(): continue
        total += item.file_size
        require(len(parts)>1 and total<=row["expanded"] and item.file_size<=512*BLOCK,
                "解压大小或目录结构异常。")
        files.append((item,parts[1:]))
    require(total==row["expanded"] and len(files)==row["files"],"压缩包文件清单不匹配。")
    return files


def _extract(row, file, folder):
    _ordinary(file, False)
    with file.open("rb") as raw:
        require(hashlib.file_digest(raw,"sha256").hexdigest()==row["sha256"],"解压前归档发生变化。")
        raw.seek(0)
        with zipfile.ZipFile(raw) as z:
            files=_members(z,row)
            folder.mkdir()
            for item,parts in files:
                dest=folder.joinpath(*parts)
                dest.parent.mkdir(parents=True,exist_ok=True)
                with z.open(item) as fin, dest.open("xb") as out:
                    shutil.copyfileobj(fin,out,BLOCK)
                require(dest.stat().st_size==item.file_size,"解压长度不符。")
    require(tree_digest(folder,row)==row["tree"],"解压后的文件未通过清单匹配。")


def tree_digest(folder, row):
    """Cover every deployed directory and file. Refuse even untracked additions on rollback."""
    _ordinary(folder)
    require(folder.is_dir(),"待核对的支持包目录不存在。")
    records = {}
    total = 0
    def fail(exc):
        raise exc
    for root,dirs,files in os.walk(folder,followlinks=False,onerror=fail):
        for name in dirs:
            p=_ordinary(Path(root)/name)
            records[p.relative_to(folder).as_posix()+"/"]=""
        for name in files:
            p=_ordinary(Path(root)/name,False)
            total+=p.stat().st_size
            require(total<=row["expanded"] and len(records)<40000,
                    "安装内容已改变，请保留现场并手动核对。")
            records[p.relative_to(folder).as_posix()]=core.file_sha256(p)
    return digest(records)


def busy():
    return any(core.workspace_busy(p) for p in (core.IDE/"workspace",core.DESKTOP,core.HEADLESS))


def history():
    f=_history()
    if not f.exists(): return []
    require(f.stat().st_size<2*BLOCK, "请核对本机支持包记录。")
    entries=json.loads(f.read_bytes())
    require(isinstance(entries,list),"本机支持包记录格式异常。")
    return entries


def reversible(packages, request):
    entries=history()
    require(entries,"此服务没有可撤销的支持包安装记录。")
    event=entries[-1]
    require(event.get("ide")==str(core.IDE) and event.get("request")==request,
            "仅能撤销最近一次安装。请核对芯片、板名、目标和所选组件。")
    require(re.fullmatch(r"[a-f0-9]{32}",event["batch"]) and event["added"],
            "支持包记录缺少已安装列表。")
    checks=[]
    for key, expected in event["added"].items():
        row=packages.get(key)
        require(row and row["tree"]==expected, "最近一次安装使用其他版本，请保留原包。")
        target=install_path(row)
        require(tree_digest(target,row)==expected, "已安装文件有变化，保留原目录。"+key)
        checks.append({"id":key,"destination":str(target),"tree":expected})
    return event,checks


def _store(entries):
    core.atomic_data(_history(),entries)


def _restore(moves):
    for src,dest in reversed(moves):
        require(not os.path.lexists(src), "原路径被占用，请检查保留的 SDK 暂存目录。")
        dest.rename(src)


def _undo(packages, request, token):
    event,checks=reversible(packages,request)
    require(event["batch"]==token,"安装记录已变化，请重新预览。")
    require(not busy(),"关闭 Studio 及后台构建，再撤销此次安装。")
    folder=_child(core.IDE,"repo",".mcp-reverted-"+token)
    folder.mkdir()
    moves=[]
    try:
        for item in checks:
            key=item["id"]
            src=install_path(packages[key])
            dest=folder/key
            core.publish_directory(src,dest)
            moves.append((src,dest))
            require(tree_digest(dest,packages[key])==item["tree"], "支持包目录发生变化。")
        records=history()
        require(records and records[-1]==event, "记录发生变化。")
        _store(records[:-1])
    except BaseException:
        _restore(moves)
        if not any(folder.iterdir()):folder.rmdir()
        raise
    return {"applied":True,"reverted":[i["id"] for i in checks],"backup":str(folder)}


def apply_packages(plan, packages):
    """Called with a fresh, hash-checked plan under the MCP process lock."""
    from studio_sdk_job import foreground
    if not plan["changes"]:
        return {"applied":False,"unchanged":True}
    with foreground(plan) as journal:
        result=_apply(plan,packages,journal)
        result["job_id"]=journal.doc["job_id"]
        return result


def _apply(plan,packages,journal):
    if plan["action"]=="rollback":
        journal.update("reverting",batch=plan["batch"])
        return _undo(packages,plan["request"],plan["batch"])
    ids=plan["changes"]
    files=fetch_all(plan,packages,journal)
    if plan["action"]=="cache":
        return {"applied":True,"cached":ids}
    require(not busy(),"已保留下载缓存。请关闭 Studio 后重新预览和安装。")
    parent=_child(core.IDE,"repo")
    parent.mkdir(exist_ok=True)
    require(shutil.disk_usage(parent).free>sum(packages[k]["expanded"] for k in ids)+64*BLOCK,
            "Studio 磁盘空间不足，已保留缓存。")
    recorded=history()
    event={"ide":str(core.IDE),"batch":uuid.uuid4().hex,"request":plan["request"],
           "added":{key:packages[key]["tree"] for key in ids}}
    staging=Path(tempfile.mkdtemp(prefix=".mcp-",dir=parent))
    moved=[]
    cleanup=True
    try:
        for number,key in enumerate(ids):
            journal.update("extracting",package=key,batch=event["batch"])
            _extract(packages[key],files[key],staging/str(number))
        require(not busy(),"安装期间工作区被占用，请重新预览。")
        for number,key in enumerate(ids):
            row=packages[key]
            dest=install_path(row)
            require(not os.path.lexists(dest),"出现同名支持包，保留原有目录。")
            dest.parent.mkdir(parents=True,exist_ok=True)
            src=staging/str(number)
            journal.update("publishing",package=key,published=ids[:number])
            require(install_path(row)==dest,"支持包目录已发生变化。")
            core.publish_directory(src,dest,verify=lambda: tree_digest(src,row)==row["tree"])
            moved.append((src,dest))
        require(history()==recorded,"安装记录已变化。")
        journal.update("recording",published=list(ids))
        _store(recorded+[event])
    except BaseException:
        # Never let an unavailable progress journal prevent restoration of moved packages.
        journal.doc.update(last_stage=journal.doc["stage"],published_before_rollback=ids[:len(moved)])
        journal.doc.pop("published",None)
        try:
            _restore(moved)
            # If another process added or changed anything, preserve the folder for inspection.
            for src,_ in moved:
                cleanup=False
                row=packages[ids[int(src.name)]]
                require(tree_digest(src,row)==row["tree"],"文件变化，保留 SDK 暂存目录。")
                cleanup=True
            journal.doc.update(published=[],rollback_completed=True)
        except BaseException as err:
            cleanup=False
            journal.doc.update(rollback_completed=False)
            raise RuntimeError("自动恢复未完成，请核对 SDK 暂存目录 "+str(staging)) from err
        raise
    finally:
        if cleanup and staging.parent==parent and staging.name.startswith(".mcp-") and staging.is_dir():
            _ordinary(staging)
            shutil.rmtree(staging)
    return {"applied":True,"batch":event["batch"],"installed":ids,"restart_studio":True}
