"""Durable SDK transfer status. A child may cache pinned archives only, never install or create projects."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
import json
import msvcrt
import os
import re
import subprocess as sp
import sys
import time
import uuid

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import studio_core as core
import studio_sdk_install as sdk

DONE = {"complete", "failed", "cancelled", "interrupted"}
ALLOWED = DONE | {"queued", "checking", "downloading", "retrying", "verifying", "cached", "extracting",
                  "publishing", "recording", "reverting", "rolling_back"}
_ID = re.compile(r"[a-f0-9]{32}")
_BUSY = "已有支持包任务。先用 studio_sdk_job 查询状态，勿重复启动。"
_SESSION = "请保持发起任务的客户端连接。有些宿主关闭会话时会同时结束下载。换会话后按 job_id 核对状态。"
require = sdk.require


def _root():
    return sdk._child(core.HERE, "state", "sdk-jobs")


def _path(name):
    return sdk._ordinary(_root()/name, False)


def _job_id(job_id):
    require(isinstance(job_id, str) and _ID.fullmatch(job_id), "请传入任务返回的 32 位 job_id。")
    return job_id


def _load(name, default=None):
    path = _path(name)
    if not path.is_file():
        return default
    require(path.stat().st_size < 32768, "任务记录超出范围，请核对本地状态。")
    value = json.loads(path.read_bytes())
    require(isinstance(value, dict), "任务记录无效。")
    return value


def _latest():
    return _load("latest.json", {}).get("job_id", "")


def _record(job_id):
    value = _load(_job_id(job_id)+".json")
    require(value and value.get("job_id") == job_id and value.get("stage") in ALLOWED
            and value.get("operation") in ("cache", "install", "rollback"), "没有找到该支持包任务的有效记录。")
    return value


@contextmanager
def _gate(*, create=True, retries=1):
    """One SDK writer across all clients. Status and cancellation never need the Studio lock."""
    if create:
        _root().mkdir(parents=True, exist_ok=True)
    lock = _path("transfer.lock")
    if not create and not lock.exists():
        yield True
        return
    with lock.open("a+b" if create else "r+b") as handle:
        for attempt in range(retries+1):
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if attempt == retries:
                    yield False
                    return
                time.sleep(.05)
        try:
            yield True
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _fresh_queue(record):
    return record["stage"] == "queued" and 0 <= time.time()-record["time"] < 45


def _reserving():
    job_id = _latest()
    return bool(job_id and _fresh_queue(_record(job_id)))


class Cancelled(RuntimeError):
    pass


class Journal:
    def __init__(self, doc):
        self.doc = doc
        self._last_write = 0.0

    @classmethod
    def begin(cls, plan, background):
        job_id = uuid.uuid4().hex
        record = dict(job_id=job_id, operation=plan["action"], background=background,
                      request=plan["request"], plan_sha256=plan["plan_sha256"],
                      catalog=sdk.LOCK_HASH, packages=list(plan["changes"]), verified=[],
                      package="", bytes_completed=0, download_bytes=plan["download_bytes"],
                      current_bytes=0, current_total=0, resumed_bytes=0)
        journal = cls(record)
        journal.update("queued" if background else "checking")
        core.atomic_data(_path("latest.json"), {"job_id":job_id})
        return journal

    def update(self, stage, **fields):
        self.doc.update(fields, stage=stage, time=time.time(),
                        updated_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        core.atomic_data(_path(self.doc["job_id"]+".json"), self.doc)
        self._last_write = time.monotonic()

    def check(self):
        if self.doc["background"] and _path(self.doc["job_id"]+".cancel").is_file():
            raise Cancelled("后台缓存已取消，已核验的包仍保留。")

    def progress(self, received, total, offset, *, force=False):
        self.check()
        if force or time.monotonic()-self._last_write >= .65:
            self.update("downloading",current_bytes=received,current_total=total,resumed_bytes=offset)

    def cached(self, key, size):
        self.update("cached", verified=[*self.doc["verified"],key],
                    bytes_completed=self.doc["bytes_completed"]+size,current_bytes=0,current_total=0)

    def error(self, exc):
        self.doc.setdefault("last_stage", self.doc["stage"])
        message = "传输中断，请按同一目标重新预览。"
        if isinstance(exc, (ValueError,RuntimeError)):
            # Only fixed descriptions are retained. Do not store arbitrary OS or network text.
            if "SHA-256" in str(exc): message="归档 SHA-256 校验失败，未发布有误的压缩包。"
            elif "计划" in str(exc): message="计划发生变化，请重新预览。"
            elif "空间" in str(exc): message="可用空间不足，先检查下载盘和安装盘。"
            elif "工作区" in str(exc): message="工作区占用，请先核对现有工程和安装状态。"
            elif "下载" in str(exc): message="下载未完成。检查连接，重做缓存预览或改用离线包。"
        if self.doc["operation"] != "cache":
            message="支持包操作未完成，请核对安装目录、最近安装记录与缓存，再重新预览。"
        if isinstance(exc,Cancelled):
            self.update("cancelled", reason="用户取消了后台缓存。")
        else:
            self.update("failed",reason=message)


@contextmanager
def foreground(plan):
    with _gate() as free:
        require(free and not _reserving(),_BUSY)
        journal = Journal.begin(plan,False)
        try:
            yield journal
        except BaseException as exc:
            journal.error(exc)
            raise
        else:
            journal.update("complete")


def status(job_id=""):
    job_id = job_id or _latest()
    if not job_id:
        return {"ok":True,"found":False,"active":False,"stage":"not_found"}
    record = _record(job_id)
    stage = record["stage"]
    if stage not in DONE:
        with _gate(create=False) as free:
            record = _record(job_id)
            stage = record["stage"]
            if stage not in DONE and (_latest()!=job_id or ((free or stage=="queued") and not _fresh_queue(record))):
                stage = "interrupted"
    report = {key:record[key] for key in ("job_id","operation","background","updated_utc","packages","package",
              "verified","bytes_completed","download_bytes","current_bytes","current_total","resumed_bytes",
              "reason","batch","published","published_before_rollback","rollback_completed",
              "request","last_stage","attempt","max_attempts") if key in record}
    if stage == "interrupted":
        report.setdefault("last_stage", record["stage"])
        if "published" in report:
            report["last_recorded_publications"] = report.pop("published")
    report.update(ok=True,found=True,active=stage not in DONE,stage=stage,
                  cancel_requested=_path(job_id+".cancel").is_file(),successful=stage=="complete")
    if report["active"]:
        report["next_step"]=_SESSION if record["background"] else "稍后查询此 job_id 的状态。安装和撤销不能中途取消。"
    elif stage=="complete":
        report["next_step"]=("只完成备包。重新预览 studio_environment 或 studio_bringup，核对缓存和安装目录。"
                             if record["operation"]=="cache" else "请用 studio_environment 核对最终状态。")
    elif record["operation"]=="cache":
        report["next_step"]="按同一参数重新预览 start 并确认。复用已核验的包，服务器支持时续传。"+_SESSION
    else:
        report["next_step"]="操作可能只执行了一部分。用 studio_environment 重新预览，核对实际目录和最近安装批次，勿直接重发写入。"
    return report


def _cancel(job_id, apply, expected):
    row = status(_job_id(job_id))
    require(row["background"] and row["operation"]=="cache","只可取消后台缓存。")
    if not row["active"] or row["cancel_requested"]:
        return dict(row,applied=False)
    token = sdk.digest({"intent":"cancel_cache","job_id":job_id})
    if not apply:
        return dict(row,applied=False,plan_sha256=token,next_step="确认取消此缓存任务后传 apply=true 和 expected_sha256。")
    require(expected==token,"请先预览取消操作并核对 job_id。")
    try:
        with _path(job_id+".cancel").open("xb"):
            pass
    except FileExistsError:
        return dict(status(job_id),applied=False)
    result = dict(status(job_id),applied=True)
    if result["active"]:
        result["next_step"]="已请求取消，读取网络数据可能需等到超时。请再查任务状态。"
    return result


def _wait_for_worker(job_id, process):
    """Acknowledge a started writer before returning to a short-lived stdio caller.

    A host can own the whole process tree. Once the writer has claimed its job,
    loss of its OS lock signals interruption without waiting out the queue timeout.
    """
    deadline=time.monotonic()+5
    while _record(job_id)["stage"]=="queued":
        if process.poll() is not None:
            record=_record(job_id)
            if record["stage"]=="queued":
                Journal(record).update("interrupted",last_stage="queued",reason="后台进程未接手任务就已退出。")
            return
        if time.monotonic()>=deadline:
            return
        time.sleep(.05)


def _queue(plan):
    with _gate() as free:
        require(free and not _reserving(),_BUSY)
        journal=Journal.begin(plan,True)
        job_id=journal.doc["job_id"]
        try:
            worker=sp.Popen([sys.executable,"-I","-B","-X","utf8",str(Path(__file__).resolve()),"--worker",job_id],
                            cwd=core.HERE,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,close_fds=True,
                            creationflags=core.NO_WINDOW | getattr(sp,"CREATE_NEW_PROCESS_GROUP",0))
        except OSError as exc:
            journal.error(exc)
            raise RuntimeError("无法启动后台缓存，请检查 MCP Python 环境。") from exc
    _wait_for_worker(job_id,worker)
    return dict(status(job_id),applied=True)


def job(action="status",chip="",board="",target="hardware",with_sdk=True,with_probe=False,
        job_id="",name="",apply=False,expected_sha256=""):
    """Read a deployment stage, or preview/start/cancel a background cache-only worker."""
    import studio_environment as env
    require(action in ("status","start","cancel"),"action 须为 status、start 或 cancel。")
    require(all(type(b) is bool for b in (apply,with_sdk,with_probe)), "请使用布尔开关。")
    if action!="start":
        require(not chip and not board and target=="hardware" and with_sdk and not with_probe,
                "查询或取消请只传 job_id，查询建项进度单独传 name。")
    if action=="status":
        require(not apply and not expected_sha256 and not (job_id and name), "查询不需要确认，job_id 和 name 只能选一项。")
        return env.bringup_status(name) if name else status(job_id)
    require(not name, "name 仅用于查询建项进度。")
    if action=="cancel":
        return _cancel(job_id,apply,expected_sha256)
    require(not job_id, "启动缓存请传芯片和组件参数，不复用旧 job_id。")
    with core.exclusive() if apply else nullcontext():
        plan=env.environment(chip=chip,board=board,target=target,with_sdk=with_sdk,with_probe=with_probe,
                             action="cache",offline=False)
        if plan["changes"]:
            with _gate(create=False) as free:
                if not free or _reserving():
                    plan["blocked"].append(_BUSY)
                    plan["can_apply"]=False
        token=sdk.digest({"intent":"cache_in_background","plan":plan["plan_sha256"]})
        if not apply:
            if plan["blocked"]:
                hint="先处理 blocked 中的阻止项，再重新预览。"
            elif not plan["changes"]:
                hint="所选包均已缓存，无需启动。安装前重新预览 studio_environment。"
            else:
                hint="只缓存清单中的归档，不执行安装。核对后使用本次摘要确认。"+_SESSION
            return dict(ok=True,applied=False,action=action,stage="preview",plan_sha256=token,
                        request=plan["request"],
                        can_apply=plan["can_apply"],blocked=plan["blocked"],changes=plan["changes"],
                        download_bytes=plan["download_bytes"],packages=plan["packages"],
                        next_step=hint)
        require(plan["can_apply"] and token==expected_sha256,"计划已变化或不可执行。请重新预览后台缓存。")
        if not plan["changes"]:
            return dict(ok=True,applied=False,active=False,stage="complete",successful=True,unchanged=True,
                        request=plan["request"],next_step="已有完整缓存，未启动后台任务。安装前重新预览 studio_environment。")
        return _queue(plan)


def _work(job_id):
    import studio_environment as env
    with _gate(retries=100) as free:
        require(free,_BUSY)
        record=_record(job_id)
        require(_latest()==job_id and record.get("background") is True and record["operation"]=="cache"
                and record["stage"]=="queued","任务已失效或被其他进程接手。")
        journal=Journal(record)
        try:
            journal.check()
            if not _fresh_queue(record):
                journal.update("interrupted",last_stage="queued",reason="后台任务启动超时，未下载。请重新预览。")
                return 1
            journal.update("checking")
            options=env._request(**record["request"])
            doc=sdk.catalog()
            plan=env._plan(doc,options,"cache",False)
            require(record["catalog"]==sdk.LOCK_HASH and plan["can_apply"] and
                    record["plan_sha256"]==plan["plan_sha256"],"缓存计划已变化，请重新预览。")
            sdk.fetch_all(plan,doc["packages"],journal)
            journal.check()
            journal.update("complete")
            return 0
        except Exception as exc:
            journal.error(exc)
            return 1


if __name__=="__main__":
    if len(sys.argv)!=3 or sys.argv[1]!="--worker":
        raise SystemExit(2)
    raise SystemExit(_work(_job_id(sys.argv[2])))
