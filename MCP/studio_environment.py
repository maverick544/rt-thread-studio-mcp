"""Match a requested device to official Studio packages without guessing a pinout."""
from __future__ import annotations
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import json
import msvcrt
import re
import shutil

import studio_core as core
import studio_sdk_install as sdk
import studio_preflight
from studio_sdk_install import require

# Full ordering codes covered by our board profile and by the reviewed BSP metadata.
# Unrecognised suffixes stay suggestions, including wildcard-like names from a CSP.
CODES={"STM32F407ZGT6":"STM32F407ZG", "STM32F407VGT6":"STM32F407VG",
       "STM32F103C8T6":"STM32F103C8", "STM32F103ZET6":"STM32F103ZE"}
BOARD_IDS={**CODES,"STM32F407ZGTX":"STM32F407ZG"}
F407="STM32F407ZG"
EXPLORER="STM32F407-ATK-EXPLORER"


def _request(chip, board, target, with_sdk, with_probe):
    require(all(type(s) is str and len(s)<=128 and s.strip().isascii() for s in (chip,board)),
            "请使用芯片与板型的英文标识。")
    chip,board=chip.strip().upper(),board.strip().upper()
    require(bool(re.fullmatch("[A-Z0-9][A-Z0-9_.+-]{1,49}",chip)),"请输入完整芯片标识。")
    require(not board or sdk.IDENT.fullmatch(board),"板名应使用索引中的标识。")
    require(target in ("hardware","qemu"),"target 须为 hardware 或 qemu。")
    require(type(with_sdk) is bool and type(with_probe) is bool, "支持包开关须为布尔值。")
    return dict(chip=chip,board=board,target=target,with_sdk=with_sdk,with_probe=with_probe)


def resolve(doc, request):
    packs=doc["packages"]
    chip,board=request["chip"],request["board"]
    ids={name.upper():key for key,row in packs.items() for name in row.get("chips",())}
    canonical=CODES.get(chip,chip)
    blocked=[]
    notes=[]
    selected=[]
    model=canonical.removeprefix("STM32") if canonical.startswith("STM32") else canonical
    candidates=sorted({s for s in ids if s.startswith(chip) or chip.startswith(s)
                       or (len(model)>=3 and s.startswith("STM32"+model))})[:20]
    # Ordering-code suggestions never participate in exact acceptance.
    if not chip.startswith("STM32") and "STM32"+chip in CODES:
        full="STM32"+chip
        candidates=list(dict.fromkeys([full,CODES[full],*candidates]))[:20]
        notes.append("已找到可能的完整订货号 "+full+"。核对芯片丝印后以完整型号重新预览。")
    families=[s for s in doc["chip_families"] if s.upper() in canonical or chip in s.upper()]
    import studio_board
    template=studio_board.options(chip)
    options=template if request["target"]=="hardware" else None
    profile=bool(options and board in {s.upper() for s in options["boards"]})
    f407=profile and canonical==F407
    boards=[key for key,r in packs.items() if r["kind"]=="bsp" and
            BOARD_IDS.get(r["chip"].upper(),r["chip"].upper())==canonical]
    examples=[packs[key]["name"] for key in boards]
    if canonical not in ids:
        blocked.append("芯片未精确匹配锁定清单。核对封装和引脚后使用候选标识，或通过 Studio SDK 管理器配置。")
    elif request["target"]=="qemu":
        if canonical!=F407 or board not in ("",EXPLORER):
            blocked.append("本服务的模板仿真仅支持 STM32F407ZG 探索者虚拟板。")
        if request["with_probe"]:
            blocked.append("QEMU 不使用实体探针。")
        selected=["gcc","qemu"]
        notes.append("只准备虚拟板所需工具，忽略 with_sdk，不装板级硬件包。")
    else:
        selected=["gcc"]
        if board and not (profile or board in examples):
            blocked.append("没有核对过这组芯片和板型。请确认硬件版本，避免选用同系列其他板子的配置。")
        if request["with_sdk"]:
            selected.append(ids[canonical])
            selected.extend(k for k in boards if packs[k]["name"]==board)
            if not board:
                notes.append("未指定板型，只准备芯片包和工具链，不选择板级包。")
            elif board==EXPLORER:
                notes.append("探索者 BSP 0.1.3 说明列出内核 4.1.0。内置 5.2.1 实板工程独立生成，二者不混用。")
        if request["with_probe"]:
            if not f407:
                blocked.append("自动部署下载工具只面向已实现的 F407ZG 实板配置，请核对板名。")
            else:
                selected.append("stlink")
        if options and not board:
            notes.append("芯片可生成实板工程。请核对 board_options.boards 里的板名。自制板需自行确认接线。")
        elif not profile:
            notes.append("此组合尚无内置实板工程，需核对官方 BSP 或自行适配。")
        elif board.startswith("CUSTOM-") and request["with_sdk"]:
            notes.append("自制板只选芯片包与工具，不会套用厂商开发板的 BSP。")
    if canonical!=chip:
        notes.append("已关联订货号与芯片包标识，仍需核对实际封装、板卡版本和原理图。")
    prefix=re.match(r"(?:STM32[A-Z][0-9]{3}|GD32[A-Z][0-9]{3})",canonical)
    lookup=prefix[0] if prefix else chip
    related=[s for s in doc["board_names"] if lookup in s.upper() or
             (len(model)>=3 and s.upper().startswith("STM32"+model))][:20]
    capabilities={"recognized":canonical in ids, "chip_package":canonical in ids,
                  "board_package":bool(board and board in examples), "hardware_template":bool(template),
                  "board_profile":profile, "deep_check":bool(template and not blocked),
                  "qemu":canonical==F407 and board in ("",EXPLORER), "flash":f407}
    return {"selected":[] if blocked else selected,"blocked":blocked,"notes":notes,
            "capabilities":capabilities,"target_blocked":bool(blocked),
            "chip_id":canonical if canonical in ids else None,"candidates":candidates,
            "exact_id":chip in ids,"chip_families":families,"board_candidates":examples,
            "index_board_names":related,"board_options":options,"board_profile":profile,
            "simulation_only":request["target"]=="qemu"}


def _ready(plan, selection):
    if plan["action"]=="rollback":return
    pending=plan["changes"]
    if selection["target_blocked"]:return
    if plan["action"]=="install":
        if "gcc" in plan["selected"]:
            check=studio_preflight.compiler_status(plan["request"]["chip"])
            plan["toolchain"]=check
            if check["path_risk"]:
                plan["blocked"].append("GCC 5.4.1 的展开路径过长或无法编码。请核对 path_diagnostics 并选用短英文 IDE 路径。")
            if not check["files_ok"] and "gcc" not in pending:
                plan["blocked"].append(check["hint"])
            elif check["ready"]:
                plan["notes"].append(check["hint"])
        plan["components"]=core.studio_components(core.IDE)
        missing=[key for key,ok in plan["components"].items() if not ok]
        if missing:
            plan["blocked"].append("Studio 组件缺失或有歧义，请先修复所选 IDE。"+", ".join(missing))
        make=core.tool_paths(())["make"]
        if not make.is_file() or make.stat().st_size==0:
            plan["blocked"].append("Studio 缺少内置 Make，请先修复 Studio。")
        if pending and sdk.busy():
            plan["blocked"].append("安装会改变 SDK 目录。请退出 Studio 和后台构建，再重新预览。可先用 cache 备包。")
    for row in plan["packages"]:
        key=row["id"]
        if plan["action"]=="install" and row["installed"] in ("incomplete","different") and not row.get("reused"):
            plan["blocked"].append(key+" 版本目录已存在且关键文件不匹配，拒绝覆盖。请通过 SDK 管理器核对。")
        if row.get("metadata_version") and row["metadata_version"]!=row["version"]:
            plan["notes"].append(key+" 的归档标签与包内 YAML 版本不同，按官方索引目录部署并分别列出两者。")
        if key not in pending:continue
        if row["cache"]=="invalid":
            plan["blocked"].append(key+" 缓存内容与清单不符，请先另存该文件。")
        elif row["cache"]!="verified" and plan["offline"]:
            plan["blocked"].append(key+" 缺少离线 ZIP，请按 cached_file 和 sha256 准备。")
    plan["download_bytes"]=sum(p["bytes"] for p in plan["packages"] if p["id"] in pending and p["cache"]=="absent")
    plan["install_bytes"]=sum(p["expanded_bytes"] for p in plan["packages"] if p["id"] in pending and plan["action"]=="install")
    needed={}
    for base,amount in ((core.IDE,plan["install_bytes"]),(core.HERE,plan["download_bytes"])):
        if amount:needed[base.anchor]=needed.get(base.anchor,0)+amount
    for drive,amount in needed.items():
        if shutil.disk_usage(drive).free < amount+64*sdk.BLOCK:
            plan["blocked"].append("预估可用空间不足 "+drive)


def _plan(doc,request,action,offline):
    selection=resolve(doc,request)
    entries=doc["packages"]
    plan={"ok":True,"applied":False,"action":action,"offline":offline,"request":request,
          "ide":str(core.IDE),"index_revision":doc["revision"],"catalog_sha256":sdk.LOCK_HASH,
          "index":doc["sdk_index"],"changes":[],"packages":[],"download_bytes":0,"install_bytes":0,**selection}
    if action=="rollback":
        event,rows=sdk.reversible(entries,request)
        plan.update(batch=event["batch"],packages=rows,changes=[r["id"] for r in rows])
        if sdk.busy():plan["blocked"].append("请先退出 Studio 和后台构建，再撤销。")
        plan["notes"].append("只移出最后一次新装且逐文件未改变的包。保留工程和下载缓存，返回备份目录。")
    else:
        for key in plan["selected"]:
            item=sdk.inventory(entries[key])
            if key=="stlink" and action=="install":
                from studio_hardware import programmer_status
                local=programmer_status()
                plan["programmer"]=local
                item["marker_state"]=item["installed"]
                item["reused"]=local["ready"] and local["package"]!=item["version"]
                if item["reused"]:
                    plan["notes"].append("已核对 "+local["package"]+" 目录内的 "+local["version"]+
                                         " 烧录程序和全部依赖，复用已验证程序。备份固定版本包可选 cache。")
                if item["installed"]=="matched" and (not local["ready"] or item["reused"]):
                    # A matching CLI by itself does not verify the runtime dependencies.
                    item["installed"]="incomplete"
                    if not local["ready"]:
                        plan["blocked"].append("ST-LINK 程序或依赖文件校验失败。请核对 programmer.issues 后修复。")
            plan["packages"].append(dict(item,id=key))
            if (item["installed"]=="missing" and not item.get("reused") if action=="install" else item["cache"]!="verified"):
                plan["changes"].append(key)
        _ready(plan,selection)
        plan["notes"].append("已装状态 matched 核对关键文件。新包按归档、全目录内容双重校验，未运行厂商安装程序。")
    plan["can_apply"]=not plan["blocked"]
    plan["ready"]=plan["can_apply"] and not plan["changes"] and action=="install"
    plan["plan_sha256"]=sdk.digest(plan)
    return plan


def environment(chip, board="", target="hardware", with_sdk=True, with_probe=False, action="install",
                offline=False, apply=False, expected_sha256=""):
    require(action in ("install","cache","rollback"),"action 须为 install、cache 或 rollback。")
    require(type(offline) is bool and type(apply) is bool, "offline、apply 须为布尔值。")
    request=_request(chip,board,target,with_sdk,with_probe)
    with core.exclusive() if apply else nullcontext():
        doc=sdk.catalog()
        result=_plan(doc,request,action,offline)
        if (chip, board)!=(request["chip"], request["board"]):
            result["input"]={"chip":chip,"board":board}
        if not apply:return result
        require(expected_sha256 and result["plan_sha256"]==expected_sha256,
                "计划或本机环境有变化，请复核新预览的 plan_sha256。")
        require(result["can_apply"],"操作被阻止。"+" ".join(result["blocked"]))
        update=sdk.apply_packages(result,doc["packages"])
        result.update(update)
        if action!="rollback":
            after=_plan(doc,request,action,offline)
            result.update(ready=after["ready"],can_apply=after["can_apply"],
                          pending=after["changes"],after=after["packages"])
            for key in ("toolchain","programmer","blocked","components"):
                if key in after:result[key]=after[key]
            result["ok"]=after["can_apply"] and not after["changes"]
        return result


_WORKSPACE_BUSY="workspace_busy: 后台构建工作区已占用，请等当前构建结束后重新预览。"
_STAGES=("environment","create","build","evidence","complete")


def _progress_path(name, suffix):
    import studio_board
    studio_board._check_name(name)
    return sdk._ordinary(sdk._child(core.HERE,"state","bringup")/(name+suffix),False)


@contextmanager
def _progress_lock(name, *, write):
    """A per-project OS lock lets a separate reader detect a lost writer without a timeout."""
    path=_progress_path(name,".lock")
    if write:
        path.parent.mkdir(parents=True,exist_ok=True)
    elif not path.exists():
        yield False
        return
    with path.open("a+b" if write else "r+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            require(not write,"已有同名建项操作，请查询 studio_sdk_job(action='status',name=工程名)。")
            yield True
            return
        try:
            yield False
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)


def _project_exists(name):
    return sdk._child(core.PROJECTS,name).is_dir()


def _save_progress(result,active):
    name=result["project"]
    row=dict(project=name,stage=result["stage"],active=active,
             project_exists=_project_exists(name),pending_review=not active and result["stage"]!="complete",
             updated_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
             plan_sha256=result["plan_sha256"])
    if result["environment"].get("job_id"):
        row["job_id"]=result["environment"]["job_id"]
    if result.get("workspace_busy"):
        row["workspace_busy"]=True
    core.atomic_data(_progress_path(name,".json"),row)


def bringup_status(name):
    """Read only the last operation for this name. Never infer current ELF validity from its stage."""
    path=_progress_path(name,".json")
    report=dict(ok=True,project=name,found=False,stage="not_found",active=False,successful=False)
    if path.is_file():
        with _progress_lock(name,write=False) as writer:
            require(path.stat().st_size<=4096,"建项记录超出范围，请检查本地状态。")
            row=json.loads(path.read_bytes())
            require(isinstance(row,dict) and row.get("project")==name and row.get("stage") in _STAGES
                    and type(row.get("active")) is bool and isinstance(row.get("updated_utc"),str)
                    and isinstance(row.get("plan_sha256"),str) and re.fullmatch("[0-9a-f]{64}",row["plan_sha256"])
                    and ("job_id" not in row or (isinstance(row["job_id"],str) and re.fullmatch("[0-9a-f]{32}",row["job_id"]))),
                    "建项进度记录无效，请核对本地状态。")
            report.update(found=True,updated_utc=row["updated_utc"],plan_sha256=row["plan_sha256"],
                          stage=row["stage"],active=row["active"] and writer)
            if "job_id" in row:report["job_id"]=row["job_id"]
            if row.get("workspace_busy") is True:report["workspace_busy"]=True
            if row["active"] and not writer:
                report.update(stage="interrupted",last_stage=row["stage"])
    exists=_project_exists(name)
    success=report["stage"]=="complete" and exists and not report["active"]
    report.update(project_exists=exists,successful=success,
                  pending_review=not (success or report["active"]) and (report["found"] or exists))
    if report["active"]:
        hint="正在执行，请稍后用同一 name 查询。不要重复提交。"
    elif success:
        hint="上次建项和编译已完成。当前固件与源码请用 studio_evidence 重新核对。"
    elif exists:
        hint="发现同名工程。核对 studio_projects 和 studio_diagnostics，保留工程，勿重复建项。"
    elif report["found"]:
        hint="检查已安装的包、工作区和工程登记后再重新预览。请勿直接重复写入。"
    else:
        hint="未找到该名称的建项记录。核对工程名和 studio_projects。"
    return dict(report,next_step=hint)


def bringup(name,chip,board,settings=None,with_sdk=False,with_probe=False,offline=False,
            apply=False,expected_sha256=""):
    """Prepare a fresh supported board project and a checked build, never a hardware session."""
    import studio_board
    import studio_evidence
    studio_board._check_name(name)
    require(type(apply) is bool,"apply 须为布尔值。")
    with core.exclusive() if apply else nullcontext():
        options=dict(chip=chip,board=board,target="hardware",with_sdk=with_sdk,
                     with_probe=with_probe,offline=offline)
        env=environment(**options)
        blocked=list(env["blocked"])
        board_plan=None
        if env["board_profile"]:
            board_plan=studio_board.create(name,chip,board,settings)
            board_plan.pop("next_step",None)
        elif not blocked:
            blocked.append("缺少已核验的实板模板，请核对 board_options 和板名。")
        busy=core.workspace_busy(core.HEADLESS)
        if busy:blocked.append(_WORKSPACE_BUSY)
        token=sdk.digest({"hardware":board_plan["plan_sha256"] if board_plan else None,
                          "project":name,"environment":env["plan_sha256"],"workspace_busy":busy,
                          "configuration":"Debug","compile":True})
        result={"ok":True,"applied":False,"stage":"preview","plan_sha256":token,"environment":env,
                "can_apply":not blocked,"blocked":blocked,"board_plan":board_plan,"workspace_busy":busy,
                "project":name,"hardware_accessed":False,"flashed":False}
        if not apply:
            result["next_step"]=("核对板型、引脚和组件。获准后对 studio_bringup 追加 apply=true 和 "
                                 "expected_sha256=此次顶层 plan_sha256。" if result["can_apply"] else
                                 "先处理 blocked 中的问题，再重新预览 studio_bringup。")
            return result
        require(result["can_apply"],"环境或目标受限，请先核对预览。"+" ".join(blocked))
        require(expected_sha256==token,"计划或目标已变化，请重新预览 studio_bringup。")
        with _progress_lock(name,write=True):
            result.update(ok=False,stage="environment")
            _save_progress(result,True)
            try:
                core._require_idle(core.HEADLESS)
                prepared=environment(**options,apply=True,expected_sha256=env["plan_sha256"])
                result.update(environment=prepared,applied=prepared["applied"])
                if not prepared["ok"] or not prepared["ready"]:
                    result.update(blocked=prepared["blocked"],next_step="请核对已安装组件，重新预览环境。")
                    return result
                result["stage"]="create"
                _save_progress(result,True)
                core._require_idle(core.HEADLESS)
                created=studio_board.create(name,chip,board,settings,True,board_plan["plan_sha256"],_require_idle=True)
                created.pop("next_step",None)
                result.update(stage="build",applied=True,board_plan=created)
                _save_progress(result,True)
                studio_board.identify(name)
                built=core.build(name,"Debug")
                result["build"]={k:built.get(k) for k in
                                 ("ok","summary","artifacts","diagnostics","reasons","log","seconds")}
                if not built["ok"]:
                    result["next_step"]="保留新工程。查 studio_diagnostics 后用 studio_build 复核，勿重复建项。"
                    return result
                result["stage"]="evidence"
                _save_progress(result,True)
                proof=studio_evidence.evidence(name)
                if proof["target"]!="hardware_project" or not proof["reference_consistent"] or not proof["link_audit"]["clean"]:
                    result.update(evidence=proof,next_step="保留现有项目，核查标准版来源、工程登记和链接映射。")
                    return result
                result.update(ok=True,stage="complete",evidence=proof,
                              next_step="核对引脚和上板条件。未连接或烧录硬件。")
            except (ValueError,RuntimeError,OSError) as exc:
                if isinstance(exc,core.WorkspaceBusy):
                    result.update(workspace_busy=True,can_apply=False,blocked=[_WORKSPACE_BUSY])
                result.update(error=str(exc)[:320],next_step="检查现有安装和新工程，保留现场。不要直接重发写入。")
            finally:
                _save_progress(result,False)
                result.update(project_exists=_project_exists(name),pending_review=not result["ok"])
            return result
