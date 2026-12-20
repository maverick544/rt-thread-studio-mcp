"""Small reproducible evidence report for a single current, checked ARM firmware."""
from __future__ import annotations
import hashlib
import html
import json
import os
from pathlib import Path
import re
import tempfile

import studio_artifacts as artifacts
import studio_audit as audit
import studio_board
import studio_catalog as catalog
import studio_core as core
import studio_hardware
import studio_project
import studio_startup

UPSTREAM="https://github.com/RT-Thread/rt-thread/tree/v5.2.1"
SYMBOLS=("rtthread_startup","rt_system_scheduler_start","rt_thread_startup","rt_thread_create",
         "rt_device_register","finsh_system_init","rt_mq_send","rt_mq_recv","rt_hw_board_init")
CORE_ENTRY={"rt_system_scheduler_start","rt_device_register","rt_thread_startup"}
CHECK_LABELS={"supported":"有依据","review":"需复核","pending":"待补充","not_applicable":"不适用"}
COMPETITION_SCOPE=("按提供的参赛要求整理证据。单片机须搭载 RT-Thread 标准版，Studio 为推荐环境。"
                   "5.2.1 仅为内置比对样本，版本不同可另附来源。以下结果不认定参赛资格。")


def _kernel(base, cpu):
    idx=core.HERE/"templates/queue-5.2.1.json"
    raw=idx.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=studio_project.INDEX_HASH:
        raise ValueError("Template manifest changed.")
    files={n:s for n,s in json.loads(raw).items() if n.startswith("rt-thread/")}
    if cpu=="cortex-m3":
        files={k:v for k,v in files.items() if "/cortex-m4/" not in k}
        for name,sha in studio_board.PORT_HASHES.items():
            files["rt-thread/libcpu/arm/cortex-m3/"+name]=sha
    mismatch=[]
    for name,want in files.items():
        path=catalog._path(base,name)
        if not path.is_file() or path.stat().st_nlink!=1 or core.file_sha256(path)!=want:
            mismatch.append(name)
    return {"reference":UPSTREAM,"files":len(files),"matched":len(files)-len(mismatch),
            "mismatch_count":len(mismatch),"review":mismatch[:8],
            "scope":"随附的 5.2.1 参考文件子集，含许可证。工程的其他文件不在此项比对范围内。"}


def _source(project,configuration,base):
    """Read only saved source/configuration. No build output or old runtime evidence."""
    inspect=catalog.inspect_project(project,configuration)
    warnings=list(inspect["warnings"])
    kernel=_kernel(base,inspect["build"].get("cpu"))
    if kernel["mismatch_count"]:
        warnings.append("部分内核文件与内置 5.2.1 样本不同。其他版本、修改和裁剪都需单独核对。")
    cfg=catalog._path(base,".settings/projcfg.ini")
    flags=re.findall(r"(?im)^\s*board_base_nano_proj\s*=\s*(true|false)\s*$",catalog._text(cfg))
    nano=flags[0].lower()=="true" if len(flags)==1 else None
    if nano:warnings.append("Studio 工程标记为 Nano，请停止标准版验收。")
    return dict(rtthread=inspect["rtthread"],studio_nano_flag=nano,reference_kernel=kernel,warnings=warnings)


def _serial_summary(capture_id,version,warnings):
    """Copy only the public numeric fields, even when a legacy file also contains the port."""
    sample=studio_hardware.read_capture(capture_id)
    serial={k:sample[k] for k in ("captured_utc","baud","duration_ms","byte_count","raw_sha256",
            "versions","thread_count","peak_stack_percent","fault_detected","truncated","simulation_marker",
            "heartbeat_count","tick_changed","last_heartbeat","metrics","health") if k in sample}
    serial.update(capture_id=capture_id,firmware_verified=False,legacy="health" not in sample)
    if serial["legacy"]:
        serial["health"]=dict(state="fault" if sample["fault_detected"] else "insufficient",
                              transport="unknown",timeline=[],uart_drops_last=sample["metrics"].get("uart_drops"))
        warnings.append("旧版采样仅保留摘要，无法还原全时段峰值、回退或趋势。")
    warnings.append("串口摘要由操作者指定，未与此 ELF、设备身份自动绑定。")
    if sample["simulation_marker"] or sample["fault_detected"] or sample["truncated"]:
        warnings.append("串口中有仿真标记、异常或截断，需人工核查。")
    health=serial["health"]
    if health.get("possible_resets"):
        warnings.append("计时与收发计数同时回退，疑似复位。请核对乱序、数据来源和复位原因寄存器。")
    if health.get("high_stack_threads"):
        warnings.append(f'线程栈峰值达到观察阈值 {health["stack_watch_percent"]}%，请复测最大负载。')
    if health["transport"] not in ("complete","unknown"):
        warnings.append("终端未完成所选命令，部分观察项可能缺失。")
    if sample["versions"]!=[version]:
        warnings.append("串口未观察到唯一匹配的内核版本。")
    return serial


def _competition(data):
    """Separate evidence quality from contest eligibility. Never infer a physical test."""
    checks=[]
    def add(key,label,status,detail):
        checks.append(dict(id=key,label=label,status=status,detail=detail))
    rt=data["rtthread"]
    ref=data["reference_kernel"]
    current=bool(data.get("elf_sha256"))
    exact=ref["files"]>0 and not ref["mismatch_count"]
    add("kernel_reference","内核来源","supported" if exact else "review",
        f'RT-Thread v5.2.1 参考子集匹配 {ref["matched"]}/{ref["files"]} 个文件。'+
        ("只比对随附文件。" if exact else "核对版本、裁剪说明与上游来源。"))
    markers=sorted(set(rt["variant_markers"]+rt["conditional_markers"]+rt["conflicts"]))
    macro_ok=(rt["edition"]=="standard_candidate" and not markers and data["studio_nano_flag"] is False
              and rt["source_version"] and rt["source_version"]==rt["rtconfig_version"])
    flag={False:"关闭",True:"开启",None:"未知"}[data["studio_nano_flag"]]
    msg=(f'内核 {rt["source_version"] or "未知"}，配置 {rt["rtconfig_version"] or "未知"}，Studio Nano 标记{flag}。')
    if markers:msg+="核对 "+"、".join(markers)+"。"
    else:msg+=("设备、堆和 FinSH 宏支持标准版判断。" if macro_ok else "请核对版本、变体及组件宏。")
    add("standard_config","标准版配置","supported" if macro_ok else "review",msg)
    audit_info=data.get("link_audit") or {}
    missing=sorted(CORE_ENTRY-set(data.get("linked_symbols",{})))
    code_ok=audit_info.get("clean") and audit_info.get("map_verified") and not missing
    add("code_link","代码与链接","pending" if not current else "supported" if code_ok else "review",
        "构建后复核 applications、board 和内核符号。" if not current else
        "应用与板级编译单元均保留在映射中，已检出调度、设备和线程启动符号。" if code_ok else
        "请用 studio_audit 核对源文件、目标文件与链接映射。"+("缺少 "+"、".join(missing)+"。" if missing else ""))
    counts=data.get("build_summary")
    verified=data.get("build_log_verified")
    if current:
        msg="构建日志摘要已核对。" if verified else "日志缺失或与构建记录不符。"
        msg+=(f'错误 {counts["errors"]}，警告 {counts["warnings"]}。' if counts else "未记录完整计数。")
        if counts and counts.get("reused_elf"):msg+="增量构建复用了 ELF。"
    clean=verified and counts and not any(counts.values())
    add("build_log","构建日志","pending" if not current else "supported" if clean else "review",
        msg if current else "等待当前源码对应的成功构建记录。")
    versions=data.get("build_versions") or {}
    tools_ok=bool(versions.get("gcc") and versions.get("make") and data.get("toolchain_sha256"))
    add("toolchain","工具链版本","pending" if not current else "supported" if tools_ok else "review",
        f'GCC {versions.get("gcc") or "未记录"}，Make {versions.get("make") or "未记录"}。'+
        ("工具摘要已核对。" if tools_ok else "构建后补齐版本和工具摘要。"))
    add("studio","Studio 环境 · 推荐","supported" if versions.get("studio") else "pending",
        "构建记录中的 Studio 版本为 "+versions["studio"]+"。" if versions.get("studio") else "未记录 Studio 版本。")
    add("firmware","当前固件","supported" if current else "pending",
        "选定配置的源码输入与 ELF 摘要均匹配。" if current else "尚无可核验的当前 ELF，请先保存并构建。")
    simulation=data.get("simulation")
    if data["target"]=="qemu":
        ok=simulation and simulation["passed"]
        checks_by_type=(simulation or {}).get("checks",{})
        add("simulation","QEMU 仿真","supported" if ok else "pending",
            f'当前映像通过队列 {checks_by_type.get("queue",0)} 项、LED {checks_by_type.get("led",0)} 项仿真，只覆盖虚拟板。'
            if ok else "缺少与此配置和映像匹配的完整仿真。")
    else:
        add("simulation","QEMU 仿真","not_applicable","此工程未登记为支持的 QEMU 模板。")
    serial=data.get("serial")
    if serial:
        state=serial["health"]["state"]
        msg={"observed":"已观察到递增心跳或自然回绕。","review":"采样有回退、重复、截断或其他待核项。",
             "fault":"窗口内出现异常、消息丢失或超时。","insufficient":"完整窗口或心跳证据不足。"}[state]
        add("serial","串口健康","supported" if state=="observed" else "review",msg+"未绑定当前固件。")
    else:
        sim=data["target"]=="qemu"
        add("serial","串口健康","not_applicable" if sim else "pending",
            "仿真工程不附加实物串口记录。" if sim else "未附加串口采样。")
    add("hardware","单片机实板验证","pending","核对芯片、接线、固件摘要和现场运行记录。仿真或串口摘要不能单独证明上板。")
    return dict(checks=checks,counts={s:sum(c["status"]==s for c in checks) for s in CHECK_LABELS},
                reference=ref["reference"],scope=COMPETITION_SCOPE,physical_run_verified=False)


def _build_fields(meta):
    """Never echo arbitrary fields from an on-disk build record into a shareable report."""
    def digest(value):
        return value if isinstance(value,str) and re.fullmatch(r"[0-9a-f]{64}",value) else None
    tools=meta.get("toolchain_sha256")
    if not isinstance(tools,dict) or not all(digest(tools.get(k)) for k in ("gcc","make")):
        tools=None
    else:
        tools={k:tools[k] for k in ("gcc","make")}
    counts=meta.get("build_summary")
    if (not isinstance(counts,dict) or not all(type(counts.get(k)) is int and counts[k]>=0 for k in ("warnings","errors"))
            or type(counts.get("reused_elf",False)) is not bool):
        counts=None
    else:
        counts={k:counts[k] for k in ("errors","warnings","reused_elf") if k in counts}
    versions=meta.get("build_versions")
    if isinstance(versions,dict) and versions:
        versions={k:v if isinstance(v:=versions.get(k),str) and re.fullmatch(r"\d{1,5}(?:\.\d{1,5}){1,3}",v) else None
                  for k in ("studio","gcc","make")}
    else:
        versions=None
    return tools,counts,versions,digest(meta.get("build_log_sha256"))


def _summarize(project,configuration,capture_id):
    elf,meta=core.checked_build(project,configuration)
    base=elf.parent.parent
    sim=core.is_sim_project(project)
    source=_source(project,configuration,base)
    rt=source["rtthread"]
    warnings=source["warnings"]
    raw=artifacts._arm("nm","--defined-only",elf)
    entry={s[2]:"0x"+s[0] for line in raw.splitlines() if len(s:=line.split())==3
           and s[1] in ("T","t") and s[2] in SYMBOLS and re.fullmatch(r"[0-9a-fA-F]{8}",s[0])}
    binary=artifacts.firmware(project,configuration,"analyze",3)
    build=audit.audit(project,configuration,12)
    reg=studio_startup.startup(project,configuration,12)
    if binary["elf"]["sha256"]!=reg["elf_sha256"]:
        raise ValueError("固件在核对期间发生变化。")
    profile=None
    if (core.HERE/"state/board-projects"/(project+".json")).is_file():
        try:
            recognized=studio_board.identify(project)
            profile={key:recognized[key] for key in ("chip","board","settings","pins","clock","profile")}
            warnings.extend(recognized["warnings"])
        except (ValueError,OSError,KeyError,TypeError):
            warnings.append("实板登记与现有配置不匹配，请核对修改记录。")
    kernel=source["reference_kernel"]
    nano=source["studio_nano_flag"]
    if not build["clean"]:warnings.append("部分源文件的实际链接状态需要核对。")
    tools,counts,versions,log_digest=_build_fields(meta)
    if not tools: warnings.append("此次构建没有保留编译工具摘要。")
    log_verified=bool(log_digest and build["log_verified"])
    if not log_verified:warnings.append("当前构建日志缺失或未通过摘要核对。")
    if not counts or not versions or not all(versions.values()):
        warnings.append("较早的构建没有保留完整的计数或工具版本。重新编译后再导出。")
    elif counts.get("reused_elf"):
        warnings.append("最近一次增量构建沿用了已有 ELF。错误与警告计数仅对应此次构建。")
    if counts and counts.get("warnings"):
        warnings.append("最近一次构建存在警告，请用 studio_diagnostics 查看详情。")
    saved=None
    if sim:
        if capture_id:raise ValueError("仿真验收不能附加实物串口证据。")
        # The existing simulator only runs Debug. Never attach that record to another configuration.
        res=core.demo_results(project) if configuration=="Debug" else {}
        matches=bool(res.get("current_build") and res.get("elf_sha256")==reg["elf_sha256"]
                     and res.get("build_time")==meta["timestamp"])
        saved={"current_build":matches,"passed":bool(matches and res.get("all_passed")),
               "checks":{kind:row.get("checks_passed",0) for kind,row in res.get("tests",{}).items()
                         if matches and row.get("current_and_passed")}}
        if not saved["passed"]:warnings.append("当前映像尚无完整的队列和 LED 仿真记录。")
    serial=None
    if capture_id:
        serial=_serial_summary(capture_id,rt["source_version"],warnings)
    flags_ok=(rt["edition"]=="standard_candidate" and nano is not True and not rt["conflicts"]
              and rt["source_version"]==rt["rtconfig_version"]=="5.2.1")
    reference_consistent=bool(flags_ok and not kernel["mismatch_count"] and reg["map_verified"]
                              and CORE_ENTRY<=entry.keys())
    result={"ok":True,"project":project,"configuration":configuration,
            "target":"qemu" if sim else "hardware_project" if profile else "unclassified",
            "profile":profile,"elf_sha256":reg["elf_sha256"],"input_sha256":meta["input_hash"],
            "build_time":meta["timestamp"],"toolchain_sha256":tools,
            "build_summary":counts,"build_versions":versions,"build_log_sha256":log_digest,"build_log_verified":log_verified,
            "rtthread":rt,"studio_nano_flag":nano,"reference_kernel":kernel,
            "reference_consistent":reference_consistent,"linked_symbols":entry,
            "link_audit":{"clean":build["clean"],"summary":build["summary"],"map_verified":reg["map_verified"],
                          "init_count":reg["initialization"]["count"],"finsh_count":reg["finsh"]["count"]},
            "memory":{k:binary[k] for k in ("flash_bytes","ram_bytes","regions","usage_note")},
            "simulation":saved,"serial":serial,"physical_run_verified":False,"warnings":warnings,
            "scope":"工程与构建证据。未确认实体板运行或赛事资格。导出的摘要不含原始串口日志，请自行核对工程名与配置后再分享。"}
    if binary.get("map_note"):warnings.append(binary["map_note"])
    result["competition"]=_competition(result)
    artifacts._check_snapshot(project,configuration,elf,meta)
    return result


def _html(data):
    def text(item):return html.escape(str(item))
    def row(key,value):return "<tr><th>"+text(key)+"</th><td>"+text(value)+"</td></tr>"
    def dump(obj):return "<pre>"+text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True))+"</pre>"
    kernel=data["reference_kernel"]
    m=data["memory"]
    contest=data["competition"]
    checks="".join(row(c["label"],CHECK_LABELS[c["status"]]+" · "+c["detail"]) for c in contest["checks"])
    sections=[
        ("比赛专项检查","<p>"+text(contest["scope"])+"</p><table>"+checks+
         row("参考来源",contest["reference"])+"</table>"),
        ("构建与文件", "<table>"+row("工程",data["project"]+" / "+data["configuration"])+
        row("构建时间",data["build_time"])+row("固件 SHA-256",data["elf_sha256"])+
        row("日志 SHA-256",data["build_log_sha256"] or "未记录")+
        row("输入 SHA-256",data["input_sha256"])+
        row("参考文件",f'{kernel["matched"]} / {kernel["files"]} 与内置 v5.2.1 子集相同')+
        row("标准版静态判断",data["rtthread"]["edition"])+
        row("构建与参考证据一致", "是" if data["reference_consistent"] else "待复核")+
        row("固件占用",f'Flash {m["flash_bytes"]:,} B，静态 RAM {m["ram_bytes"]:,} B')+"</table>"),
        ("需要核对","<ul>"+"".join("<li>"+text(w)+"</li>" for w in data["warnings"])+"</ul>")]
    for label,key in (("最近一次成功构建","build_summary"),("构建工具版本","build_versions"),
                      ("板级配置","profile"),("仿真记录","simulation"),("串口摘要 · 未绑定固件","serial"),
                      ("内核和配置","rtthread"),("链接核验","link_audit"),("已链接函数","linked_symbols"),
                      ("存储分区","memory"),("构建工具摘要","toolchain_sha256")):
        if data[key] is not None:sections.append((label,dump(data[key])))
    label={"hardware_project":"实板工程 · 仅构建","qemu":"QEMU 仿真工程","unclassified":"其他工程"}[data["target"]]
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RT-Thread 构建依据</title>
<style>body{max-width:900px;margin:32px auto;padding:0 5%;color:#193448;font:16px/1.7 system-ui,sans-serif}
h2{margin-top:28px;border-bottom:2px solid #cbe5de;color:#08645b;font-size:20px}
small{color:#007268;font-weight:bold}p{padding:14px;background:#fbf2e3}
table{border-collapse:collapse;width:100%}td,th{text-align:left;border-bottom:1px solid #d6e0e6;padding:8px}
th{width:28%}td,pre{overflow-wrap:anywhere}pre{font-size:14px;white-space:pre-wrap;padding:15px;background:#f3f7fa}
@media print{h2{break-after:avoid}body{font-size:11pt}pre{font-size:9pt}}</style>"""+
            "<small>RT-Thread　/　"+label+"</small><h1>"+text(data["project"])+" 构建依据</h1><p>"+
            text(data["scope"])+"</p>"+"".join("<h2>"+text(n)+"</h2>"+v for n,v in sections)+"</html>")


def _export_pair(kind,project,configuration,result,page):
    """Publish both files together and never overwrite a modified export."""
    if kind not in {"resources","evidence"} or not all(core.SAFE_NAME.fullmatch(x) for x in (project,configuration)):
        raise ValueError("Invalid local report path.")
    name=kind+".json"
    content={name:(json.dumps(result,indent=2,ensure_ascii=False,sort_keys=True)+"\n").encode(),
             "index.html":page.encode()}
    folder=artifacts.EXPORTS
    artifacts._mkdir_checked(folder)
    for part in (kind,project,configuration):
        folder=folder/part
        artifacts._mkdir_checked(folder)
    dest=folder/hashlib.sha256(content[name]+b"\0"+content["index.html"]).hexdigest()[:32]
    if not os.path.lexists(dest):
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            staging=Path(tmp)/"report"
            staging.mkdir()
            for k,v in content.items():(staging/k).write_bytes(v)
            core.publish_directory(staging,dest)
    artifacts._mkdir_checked(dest)
    if set(p.name for p in dest.iterdir())!=set(content) or any(
            core.file_sha256(artifacts._file(dest/k,dest))!=hashlib.sha256(v).hexdigest()
            for k,v in content.items()):
        raise FileExistsError("同名证据目录已有不同内容，保留现有文件。")
    return dict(result,export={"html":str(dest/"index.html"),"json":str(dest/name)})


def _check_options(capture_id,export):
    if type(export) is not bool or not isinstance(capture_id,str) or (
            capture_id and not re.fullmatch(r"[0-9a-f]{64}",capture_id)):
        raise ValueError("Expected a Boolean export and an empty or valid capture_id.")


def evidence(project,configuration="Debug",capture_id="",export=False):
    _check_options(capture_id,export)
    with core.exclusive():
        result=_summarize(project,configuration,capture_id)
        return _export_pair("evidence",project,configuration,result,_html(result)) if export else result
