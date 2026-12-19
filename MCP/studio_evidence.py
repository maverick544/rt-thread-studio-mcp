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


def _summarize(project,configuration,capture_id):
    elf,meta=core.checked_build(project,configuration)
    base=elf.parent.parent
    sim=core.is_sim_project(project)
    inspect=catalog.inspect_project(project,configuration)
    rt=inspect["rtthread"]
    warnings=list(inspect["warnings"])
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
        except (ValueError,OSError,KeyError):
            warnings.append("实板登记与现有配置不匹配，请核对修改记录。")
    kernel=_kernel(base,inspect["build"].get("cpu"))
    if kernel["mismatch_count"]:
        warnings.append("部分内核文件与内置 5.2.1 样本不同。其他版本、修改和裁剪都需单独核对。")
    cfg=catalog._path(base,".settings/projcfg.ini")
    flags=re.findall(r"(?im)^\s*board_base_nano_proj\s*=\s*(true|false)\s*$",catalog._text(cfg))
    nano=flags[0].lower()=="true" if len(flags)==1 else None
    if nano: warnings.append("Studio 工程标记为 Nano，请停止标准版验收。")
    if not build["clean"]:warnings.append("部分源文件的实际链接状态需要核对。")
    tools=meta.get("toolchain_sha256")
    if not tools: warnings.append("此次构建没有保留编译工具摘要。")
    counts=meta.get("build_summary")
    versions=meta.get("build_versions")
    if not counts or not versions:
        warnings.append("较早的构建没有保留完整的计数或工具版本。重新编译后再导出。")
    elif counts.get("reused_elf"):
        warnings.append("最近一次增量构建沿用了已有 ELF。错误与警告计数仅对应此次构建。")
    if counts and counts.get("warnings"):
        warnings.append("最近一次构建存在警告，请用 studio_diagnostics 查看详情。")
    saved=None
    if sim:
        if capture_id:raise ValueError("仿真验收不能附加实物串口证据。")
        res=core.demo_results(project)
        saved={"current_build":res["current_build"],"passed":res["all_passed"],
               "checks":{kind:row.get("checks_passed",0) for kind,row in res["tests"].items()
                         if row.get("current_and_passed")}}
        if not res["all_passed"]:warnings.append("当前映像尚无完整的队列和 LED 仿真记录。")
    serial=None
    if capture_id:
        sample=studio_hardware.read_capture(capture_id)
        serial={k:sample[k] for k in ("captured_utc","baud","duration_ms","byte_count","raw_sha256",
                "versions","thread_count","peak_stack_percent","fault_detected","truncated","simulation_marker",
                "heartbeat_count","tick_changed","last_heartbeat","metrics") if k in sample}
        serial.update(capture_id=capture_id,firmware_verified=False)
        warnings.append("串口摘要由操作者指定，未与此 ELF、设备身份自动绑定。")
        if sample.get("simulation_marker") or sample.get("fault_detected") or sample.get("truncated"):
            warnings.append("串口中有仿真标记、异常或截断，需人工核查。")
        if sample.get("versions")!=[rt["source_version"]]:
            warnings.append("串口未观察到唯一匹配的内核版本。")
    flags_ok=(rt["edition"]=="standard_candidate" and nano is not True and not rt["conflicts"]
              and rt["source_version"]==rt["rtconfig_version"]=="5.2.1")
    reference_consistent=bool(flags_ok and not kernel["mismatch_count"] and reg["map_verified"]
                              and {"rt_system_scheduler_start","rt_device_register","rt_thread_startup"}<=entry.keys())
    result={"ok":True,"project":project,"configuration":configuration,
            "target":"qemu" if sim else "hardware_project" if profile else "unclassified",
            "profile":profile,"elf_sha256":reg["elf_sha256"],"input_sha256":meta["input_hash"],
            "build_time":meta["timestamp"],"toolchain_sha256":tools,
            "build_summary":counts,"build_versions":versions,"build_log_sha256":meta.get("build_log_sha256"),
            "rtthread":rt,"studio_nano_flag":nano,"reference_kernel":kernel,
            "reference_consistent":reference_consistent,"linked_symbols":entry,
            "link_audit":{"clean":build["clean"],"summary":build["summary"],"map_verified":reg["map_verified"],
                          "init_count":reg["initialization"]["count"],"finsh_count":reg["finsh"]["count"]},
            "memory":{k:binary[k] for k in ("flash_bytes","ram_bytes","regions","usage_note")},
            "simulation":saved,"serial":serial,"physical_run_verified":False,"warnings":warnings,
            "scope":"工程与构建证据。未确认实体板运行或赛事资格。导出的摘要不含原始串口日志，请自行核对工程名与配置后再分享。"}
    if binary.get("map_note"):warnings.append(binary["map_note"])
    artifacts._check_snapshot(project,configuration,elf,meta)
    return result


def _html(data):
    def text(item):return html.escape(str(item))
    def row(key,value):return "<tr><th>"+text(key)+"</th><td>"+text(value)+"</td></tr>"
    def dump(obj):return "<pre>"+text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True))+"</pre>"
    kernel=data["reference_kernel"]
    m=data["memory"]
    sections=[
        ("构建与文件", "<table>"+row("工程",data["project"]+" / "+data["configuration"])+
        row("构建时间",data["build_time"])+row("固件 SHA-256",data["elf_sha256"])+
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


def evidence(project,configuration="Debug",capture_id="",export=False):
    with core.exclusive():
        result=_summarize(project,configuration,capture_id)
        if not export:return result
        content={"evidence.json":(json.dumps(result,indent=2,ensure_ascii=False,sort_keys=True)+"\n").encode(),
                 "index.html":_html(result).encode()}
        folder=artifacts.EXPORTS
        artifacts._mkdir_checked(folder)
        for part in ("evidence",project,configuration):
            folder=folder/part
            artifacts._mkdir_checked(folder)
        dest=folder/hashlib.sha256(content["evidence.json"]).hexdigest()[:32]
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
        return dict(result,export={"html":str(dest/"index.html"),"json":str(dest/"evidence.json")})
