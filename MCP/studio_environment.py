"""Match a requested device to official Studio packages without guessing a pinout."""
from __future__ import annotations
import re
import shutil

import studio_core as core
import studio_sdk_install as sdk
from studio_sdk_install import require

# Full ordering codes covered by our board profile and by the reviewed BSP metadata.
# Unrecognised suffixes stay suggestions, including wildcard-like names from a CSP.
CODES={"STM32F407ZGT6":"STM32F407ZG", "STM32F407VGT6":"STM32F407VG",
       "STM32F103C8T6":"STM32F103C8", "STM32F103ZET6":"STM32F103ZE"}
BOARD_IDS={**CODES,"STM32F407ZGTX":"STM32F407ZG"}
F407="STM32F407ZG"
EXPLORER="STM32F407-ATK-EXPLORER"


def _request(chip, board, target, with_sdk, with_probe):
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
    families=[s for s in doc["chip_families"] if s.upper() in canonical or chip in s.upper()]
    import studio_board
    options=studio_board.options(chip) if request["target"]=="hardware" else None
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
    return {"selected":[] if blocked else selected,"blocked":blocked,"notes":notes,
            "chip_id":canonical if canonical in ids else None,"candidates":candidates,
            "exact_id":chip in ids,"chip_families":families,"board_candidates":examples,
            "index_board_names":related,"board_options":options,"board_profile":profile,
            "simulation_only":request["target"]=="qemu"}


def _ready(plan, selection):
    if plan["action"]=="rollback":return
    pending=plan["changes"]
    if selection["blocked"]:return
    if plan["action"]=="install":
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
        if plan["action"]=="install" and row["installed"] in ("incomplete","different"):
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
            plan["packages"].append(dict(item,id=key))
            if (item["installed"]=="missing" if action=="install" else item["cache"]!="verified"):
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
    request=_request(chip,board,target,with_sdk,with_probe)
    with core.exclusive():
        doc=sdk.catalog()
        result=_plan(doc,request,action,offline)
        if not apply:return result
        require(expected_sha256 and result["plan_sha256"]==expected_sha256,
                "计划或本机环境有变化，请复核新预览的 plan_sha256。")
        require(result["can_apply"],"操作被阻止。"+" ".join(result["blocked"]))
        update=sdk.apply_packages(result,doc["packages"])
        result.update(update)
        if action!="rollback":
            after=_plan(doc,request,action,offline)
            result.update(ready=after["ready"],pending=after["changes"],after=after["packages"])
            result["ok"]=after["can_apply"] and not after["changes"]
        return result


def bringup(name,chip,board,settings=None,with_sdk=False,with_probe=False,offline=False,
            apply=False,expected_sha256=""):
    """Prepare a fresh supported board project and a checked build, never a hardware session."""
    import studio_board
    import studio_evidence
    with core.exclusive():
        options=dict(chip=chip,board=board,target="hardware",with_sdk=with_sdk,
                     with_probe=with_probe,offline=offline)
        env=environment(**options)
        board_plan=studio_board.create(name,chip,board,settings)
        board_plan.pop("next_step",None)
        token=sdk.digest({"hardware":board_plan["plan_sha256"],"environment":env["plan_sha256"],
                          "configuration":"Debug","compile":True})
        result={"ok":True,"applied":False,"stage":"preview","plan_sha256":token,"environment":env,
                "can_apply":env["can_apply"] and env["board_profile"],"board_plan":board_plan,
                "project":name,"hardware_accessed":False,"flashed":False}
        if not apply:
            result["next_step"]=("核对板型、引脚和组件。获准后对 studio_bringup 追加 apply=true 和 "
                                 "expected_sha256=此次顶层 plan_sha256。" if result["can_apply"] else
                                 "先处理 environment.blocked 中的问题，再重新预览 studio_bringup。")
            return result
        require(result["can_apply"],"环境或目标受限，请先核对预览。"+" ".join(env["blocked"]))
        require(expected_sha256==token,"计划或目标已变化，请重新预览 studio_bringup。")
        result.update(ok=False,stage="environment")
        prepared=environment(**options,apply=True,expected_sha256=env["plan_sha256"])
        result.update(environment=prepared,applied=prepared["applied"])
        if not prepared["ok"] or not prepared["ready"]:return result
        result["stage"]="create"
        try:
            created=studio_board.create(name,chip,board,settings,True,board_plan["plan_sha256"])
            created.pop("next_step",None)
            result.update(stage="build",applied=True,board_plan=created)
            studio_board.identify(name)
            built=core.build(name,"Debug")
            result["build"]={k:built.get(k) for k in
                             ("ok","summary","artifacts","diagnostics","reasons","log","seconds")}
            if not built["ok"]:
                result["next_step"]="保留新工程。查 studio_diagnostics 后用 studio_build 复核，勿重复建项。"
                return result
            result["stage"]="evidence"
            proof=studio_evidence.evidence(name)
            if proof["target"]!="hardware_project" or not proof["reference_consistent"] or not proof["link_audit"]["clean"]:
                result.update(evidence=proof,next_step="保留现有项目，核查标准版来源、工程登记和链接映射。")
                return result
            return dict(result,ok=True,stage="complete",evidence=proof,
                        next_step="核对引脚和上板条件。未连接或烧录硬件。")
        except (ValueError,RuntimeError,OSError) as exc:
            return dict(result,error=str(exc)[:320],next_step="检查现有安装和新工程，保留现场。不要直接重发写入。")
