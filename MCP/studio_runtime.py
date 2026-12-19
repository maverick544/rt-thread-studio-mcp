"""Bounded FinSH observations and trace capture from independent Studio QEMU instances."""
from __future__ import annotations
from contextlib import contextmanager
import csv
import json
import os
import re
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
import studio_core as core
import gpio_sample
from virtual_board import Board,LED,MODER,ODR,SAFE_COMMANDS,STATS,FAULT,snapshot,symbols

DEFAULT=("list thread","list timer","list device","list msgqueue","free","stats","led status")

@contextmanager
def _session(project):
    with core.exclusive():
        elf,meta=core.checked_demo(project)
        tools=core.tool_paths()
        with core.prepared_image(elf,tools["gcc"].with_name("arm-none-eabi-objcopy.exe")) as (img,ident):
            if ident["sha256"]!=meta["elf_hashes"]["rtthread.elf"]: raise ValueError("ELF changed before boot.")
            b=Board(tools["qemu"],img)
            try:
                b.ready()
                if project+" | STM32F407 | simulation only" not in b.data or "5.2.1 build" not in b.data:
                    raise RuntimeError("Unexpected virtual target or firmware version.")
                yield b,elf,ident,tools
            finally:
                b.close()
            if FAULT.search(b.data) or any(not row.endswith("warning: nic stm32f4xx_mac.0 has no peer") for row in b.diagnostics.splitlines()):
                raise RuntimeError("Virtual board reported an exception or unexpected diagnostics.")
            if core.file_sha256(img)!=ident["raw_sha256"] or core.checked_demo(project)!=(elf,meta):
                raise RuntimeError("Inputs changed during simulation. Rebuild and retry.")

def _save(path,text):
    path=core.under(path,core.LOGS)
    with NamedTemporaryFile(dir=path.parent,delete=False,suffix=".tmp") as stream:
        tmp=Path(stream.name)
        stream.write(text.encode("utf-8"))
    try: os.replace(tmp,path)
    finally: tmp.unlink(missing_ok=True)

def _parse(cmd,body):
    if cmd=="list thread":
        rows=[]
        for line in body.splitlines():
            cols=line.split()
            if len(cols)<9 or not cols[1].isdigit() or not re.fullmatch(r"[0-9]+%",cols[5]):continue
            used=int(cols[5][:-1])
            rows.append(dict(name=cols[0],priority=int(cols[1]),state=cols[2],stack_bytes=int(cols[4],16),
                             peak_used_percent=used,remaining_percent=100-used,warning=used>=80,last_error=cols[7]))
        if not rows: raise RuntimeError("Thread table not recognized.")
        return rows
    if cmd=="list timer":
        rows=[]
        for m in re.finditer(r"(?m)^(\S+)\s+(0x\w+)\s+(0x\w+)\s+(activated|deactivated)\s+(one shot|periodic)",body):
            rows.append(dict(name=m[1],period_ticks=int(m[2],16),next_tick=int(m[3],16),
                             running=m[4]=="activated",mode=m[5]))
        if not rows: raise RuntimeError("Timer table not recognized.")
        return rows
    if cmd=="free":
        data={k:int(v) for k,v in re.findall(r"(?m)^(total|used|maximum|available)\s*:\s*(\d+)",body)}
        if len(data)!=4 or data["used"]+data["available"]!=data["total"]: raise RuntimeError("Invalid heap report.")
        return data
    if cmd=="stats":
        m=STATS.search(body)
        if not m: raise RuntimeError("Invalid queue counters.")
        return dict(zip(("sent","received","gaps","errors"),map(int,m.groups())))
    if cmd=="led status":
        m=LED.search(body)
        if not m: raise RuntimeError("Incomplete PF9 status.")
        return snapshot(m)
    if cmd=="list device":
        return [dict(name=m[1],type=m[2].strip(),references=int(m[3])) for m in
                re.finditer(r"(?m)^(\S+)[ \t]+(.+?)[ \t]+(\d+)[ \t]*$",body)]
    if cmd=="list msgqueue":
        return [dict(name=m[1],queued=int(m[2]),waiters=int(m[3]),first_waiter=m[4]) for m in
                re.finditer(r"(?m)^(\w+)\s+(\d+)\s+(\d+)(?::([^\s]+))?",body)]
    return body[:1800]

def console(project=core.DEMO,commands=None,include_text=False):
    cmds=list(DEFAULT) if commands is None else commands
    if (not isinstance(cmds,list) or not 1<=len(cmds)<=len(SAFE_COMMANDS) or
        not all(isinstance(c,str) and c in SAFE_COMMANDS for c in cmds) or len(set(cmds))!=len(cmds)):
        raise ValueError("Select distinct read-only FinSH commands from: "+", ".join(SAFE_COMMANDS))
    with core.exclusive():
        with _session(project) as (board,_,ident,_tools):
            raw={cmd:board.console(cmd) for cmd in cmds}
            result={cmd:_parse(cmd,body) for cmd,body in raw.items()}
            text=board.data.replace("\r","").strip()+"\n"
        path=core.simulation_logs(project)/"console-uart.log"
        _save(path,text)
        info={"ok":True,"simulation_only":True,"fresh_instance":True,"project":project,"elf_sha256":ident["sha256"],
              "serial_log":str(path),"log_sha256":core.file_sha256(path),"observations":result,
              "stack_warnings":[t["name"] for t in result.get("list thread",[]) if t["warning"]],
              "note":"新启动的仿真实例。线程栈按 FinSH 的最大使用百分比报告，80% 为本工具提示线。堆用量与链接器静态 RAM 分开统计。"}
        if include_text:info["serial_text"]=text[:14000]
        return info

def trace(project=core.DEMO,duration_ms=3200,interval_ms=60):
    """Sample RAM and GPIOF at bounded intervals; use guest ticks, never wall time, for observed transitions."""
    if not 1000<=duration_ms<=12000 or not 30<=interval_ms<=400 or duration_ms//interval_ms>240:
        raise ValueError("Use 1000..12000 ms duration, 30..400 ms interval, at most 240 samples.")
    with core.exclusive():
        with _session(project) as (board,elf,ident,t):
            addresses=symbols(t["gcc"].with_name("arm-none-eabi-nm.exe"),elf)
            timers=_parse("list timer",board.console("list timer"))
            timer=next((x for x in timers if x["name"]=="blink9" and x["running"]),None)
            if not timer:raise RuntimeError("The requested demo has no active blink9 timer.")
            samples=[]
            read_retries=0
            begin=time.monotonic()
            for _ in range(duration_ms//interval_ms):
                data,retries=gpio_sample.read_stable(board.read_word_values,addresses,ODR,MODER)
                read_retries+=retries
                r={name:data[addr] for name,addr in addresses.items()}
                samples.append(dict(host_ms=round((time.monotonic()-begin)*1000),tick=r["rt_tick"],
                                    pf9=(data[ODR]>>9)&1,output_mode=(data[MODER]>>18)&3,auto=r["automatic"],
                                    flips=r["transitions"],sent=r["sent"],received=r["received"],
                                    gaps=r["gaps"],errors=r["failures"]))
                if len(samples)>1 and samples[-1]["host_ms"]>=duration_ms:break
                target=begin+len(samples)*interval_ms*.001
                time.sleep(max(0,target-time.monotonic()))
            end=board.command("stats")
        if len(samples)<2: raise RuntimeError("Insufficient independent samples.")
        transitions=[{"after_tick":a["tick"],"by_tick":b["tick"],"pf9":b["pf9"]} for a,b in zip(samples,samples[1:]) if a["pf9"]!=b["pf9"]]
        missed=sum(max(0,b["flips"]-a["flips"]-1) for a,b in zip(samples,samples[1:]))
        checks={"clock_moves":samples[-1]["tick"]>samples[0]["tick"],
                "configured":all(x["output_mode"]==1 and x["auto"]==1 for x in samples),
                "queue_advances":end["received"]>samples[0]["received"],
                "queue_ok":not any(x["gaps"] or x["errors"] for x in samples) and end["gaps"]==end["errors"]==0,
                "counter_matches_pin":gpio_sample.counts_agree(samples),
                "edges_observed":len(transitions)>0}
        path=core.simulation_logs(project)/"scope.csv"
        import io
        buf=io.StringIO()
        writer=csv.DictWriter(buf,fieldnames=list(samples[0])+["elf_sha256"],lineterminator="\n")
        writer.writeheader()
        writer.writerows(dict(r,elf_sha256=ident["sha256"]) for r in samples)
        _save(path,buf.getvalue())
        _,meta=core.checked_demo(project)
        if meta["elf_hashes"]["rtthread.elf"]!=ident["sha256"]:raise ValueError("Image changed during capture.")
        summary={"build_time":meta["timestamp"],"input_hash":meta["input_hash"],"ok":True,"observations_passed":all(checks.values()),"project":project,"simulation_only":True,
                 "fresh_instance":True,"elf_sha256":ident["sha256"],"samples":len(samples),"csv":str(path),
                 "csv_sha256":core.file_sha256(path),"first":samples[0],"last":samples[-1],"queue_after":end,
                 "configured_half_period_ticks":timer["period_ticks"],"changes_seen":len(transitions),
                 "monitor_read_retries":read_retries,"missed_flip_estimate":missed,"transition_windows":transitions[:15],"checks":checks,
                 "note":"独立虚拟板。逐项读取，前后复查 PF9 和翻转计数，读数变化时整组重读。时间区间按 guest tick 估算。采样可能错过短脉冲，无法代替真实示波器。"}
        _save(path.with_suffix(".json"),json.dumps(summary,ensure_ascii=False,indent=2)+"\n")
        return summary
