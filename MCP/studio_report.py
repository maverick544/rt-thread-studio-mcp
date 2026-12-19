"""Self-contained HTML evidence from the current, checked Studio QEMU runs. No server or network."""
from __future__ import annotations
import csv
import hashlib
import html
import io
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import studio_core as core
import studio_runtime as runtime
import studio_audit as audit
import studio_artifacts as art
import studio_catalog as catalog
import studio_startup as start

def _read(path,limit=1024*1024):
    art._file(path,core.LOGS)
    with path.open("rb") as handle: raw=handle.read(limit+1)
    if len(raw)>limit:raise ValueError("Evidence is too large.")
    return raw

def _trace(rows,scope,meta,project):
    sha=meta["elf_hashes"]["rtthread.elf"]
    if not (scope.get("project")==project and scope.get("input_hash")==meta.get("input_hash") and
            scope.get("build_time")==meta["timestamp"] and scope.get("observations_passed") is True and
            scope.get("elf_sha256")==sha and hashlib.sha256(rows).hexdigest()==scope.get("csv_sha256")):
        raise ValueError("Missing or stale trace. Run studio_report(capture=true).")
    table=[]
    for row in csv.DictReader(io.StringIO(rows.decode("utf-8"))):
        if len(table)>=240 or row.get("elf_sha256")!=sha:raise ValueError("Unexpected trace image or size.")
        sample={key:int(row[key]) for key in ("tick","pf9","sent","received","flips","gaps","errors","output_mode","auto")}
        if (not all(0<=v<2**32 for v in sample.values()) or sample["pf9"] not in (0,1)
            or sample["output_mode"]!=1 or sample["auto"]!=1 or sample["errors"] or sample["gaps"]):
            raise ValueError("Invalid or failed samples.")
        table.append([sample[n] for n in ("tick","pf9","sent","received","flips")])
    if len(table)<2 or scope["samples"]!=len(table) or table[-1][0]<=table[0][0]:
        raise ValueError("Insufficient trace range.")
    if any(any(a[i]>b[i] for i in (0,2,3,4)) for a,b in zip(table,table[1:])):
        raise ValueError("Out-of-order sample counters.")
    edges=sum(a[1]!=b[1] for a,b in zip(table,table[1:]))
    if edges!=scope["changes_seen"] or not edges:raise ValueError("Trace edges do not agree with the report.")
    return table

def _render(data,fields):
    begin=data[0][0]
    span=data[-1][0]-begin
    pos=lambda t:60+(t-begin)*900/span
    grid=[]
    for i in range(6):
        tick=begin+round(i*span/5)
        x=pos(tick)
        grid.append(f'<path d="M{x:.1f} 10 V132" stroke="#274550"/>')
        grid.append(f'<text text-anchor="middle" x="{x:.1f}" y="158">{tick}</text>')
    for y,value,label in ((30,1,"灭"),(112,0,"亮")):
        grid.append(f'<path d="M60 {y} H960" stroke="#3b5662" stroke-dasharray="4 4"/>')
        grid.append(f'<text x="6" y="{y+5}">{value} · {label}</text>')
    height=lambda pin:30 if pin else 112
    first=data[0]
    curve=[f"M60 {height(first[1])}"]
    for tick,pin,*_ in data[1:]:
        curve.append(f"H{pos(tick):.2f} V{height(pin)}")
    fields.update(N=len(data),LAST=len(data)-1,SPAN=f"{span:,}",Y0=height(first[1]),T0=first[0],TEND=data[-1][0],
                  F0=first[4],P0="1 · 灭" if first[1] else "0 · 亮",Q0=f"{first[3]} / {first[2]}")
    values={k:html.escape(str(v),quote=True) for k,v in fields.items()}
    # Only validated integers or locally generated numeric SVG reach markup or JavaScript.
    values.update(DATA=json.dumps(data,separators=(",",":")),WAVE=" ".join(curve),GRID="\n".join(grid))
    source=Path(__file__).with_name("report_template.html").read_text(encoding="utf-8")
    return re.sub(r"@@([0-9A-Z_]+)@@",lambda m:values[m[1]],source).encode("utf-8")

def _save(page,rows,project,digests):
    folder=art.EXPORTS
    for part in ("","reports",project):
        if part:folder=folder/part
        art._mkdir_checked(folder)
    root=folder/digests["report.html"][:32]
    if root.is_symlink() or root.is_junction():raise ValueError("Linked report folder.")
    if not root.exists():
        with TemporaryDirectory(dir=folder,prefix=".working-") as temp:
            target=Path(temp)/"ready"
            target.mkdir()
            (target/"report.html").write_bytes(page)
            (target/"scope.csv").write_bytes(rows)
            target.rename(root)
    if not root.is_dir() or {p.name for p in root.iterdir()}!=set(digests):
        raise ValueError("Unexpected existing report directory.")
    for name,sha in digests.items():
        if core.file_sha256(art._file(root/name,root))!=sha:
            raise ValueError("Report differs from the verified content. No files overwritten.")
    return root

def report(project=core.DEMO,capture=True):
    """Capture a waveform or reuse a verified one. Requires a current queue and LED test."""
    with core.exclusive():
        elf,meta=core.checked_demo(project)
        proof=core.demo_results(project)
        if not proof.get("all_passed"): raise ValueError("Run studio_verify before creating a report.")
        state=art.diagnostics(project)
        linked=audit.audit(project)
        if not (state.get("current_artifact") and linked.get("clean") and linked.get("log_verified") and linked.get("map_status")=="verified"):
            raise ValueError("Check studio_diagnostics and studio_audit before creating the report.")
        fw=art.firmware(project,limit=3)
        startup=start.startup(project)
        profile=catalog.inspect_project(project)
        if capture:runtime.trace(project,5450,55)
        folder=core.simulation_logs(project)
        if not (folder/"scope.json").is_file() or not (folder/"scope.csv").is_file():
            raise ValueError("No trace available. Specify capture=true.")
        scope=json.loads(_read(folder/"scope.json"))
        rows=_read(folder/"scope.csv")
        data=_trace(rows,scope,meta,project)
        q,led=[json.loads(_read(folder/(n+"-test.json"))) for n in ("queue","led")]
        if q["firmware"]["raw_sha256"]!=led["firmware"]["raw_sha256"]:raise ValueError("Test image mismatch.")
        check_count=sum(x["checks_passed"] for x in proof["tests"].values())
        sample=q["last_sample"]
        m=led["monitor"]
        status=state["summary"]
        missed=scope["missed_flip_estimate"]
        fields=dict(PROJECT=project,BUILD_TIME=proof["build_time"],KERNEL=profile["rtthread"]["source_version"],
                    COUNT=check_count,RECV=sample["received"],SENT=sample["sent"],GAPS=sample["gaps"],ERRORS=sample["errors"],
                    EDGES=scope["changes_seen"],HALF=scope["configured_half_period_ticks"],
                    FLASH=f"{fw['flash_bytes']:,}",RAM=f"{fw['ram_bytes']:,}",
                    BUILD_TEXT=f"{status['errors']} 错误 · {status['warnings']} 警告",
                    LINKED=linked["summary"].get("linked",0),SOURCES=linked["source_count"],
                    INITIALIZERS=startup["initialization"]["count"],COMMANDS=startup["finsh"]["count"],
                    ON=m["on"]["GPIOF_ODR"],OFF=m["off"]["GPIOF_ODR"],MODE=m["on"]["GPIOF_MODER"],
                    FLIPS=led["auto_flips_observed"],ELF=proof["elf_sha256"],INPUT=meta["input_hash"],
                    TRACE=scope["csv_sha256"],QUEUE_LOG=q["log_sha256"],LED_LOG=led["log_sha256"],
                    MISSED=f"有 {missed} 次翻转可能未单独采到。" if missed else "")
        page=_render(data,fields)
        sums={"report.html":hashlib.sha256(page).hexdigest(),"scope.csv":scope["csv_sha256"]}
        art._check_snapshot(project,"Debug",elf,meta)
        if core.demo_results(project)!=proof:raise ValueError("Unexpected changes during report generation.")
        root=_save(page,rows,project,sums)
        return dict(ok=True,project=project,simulation_only=True,html=str(root/"report.html"),csv=str(root/"scope.csv"),
                    sha256=sums,elf_sha256=proof["elf_sha256"],checks=check_count,samples=len(data),
                    observed_changes=scope["changes_seen"],fresh_trace=capture,
                    note="本地离线报告，滑块可逐点读取 PF9 与队列。构建、两项测试和采样使用同一 ELF。")
