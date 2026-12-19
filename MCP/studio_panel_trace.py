"""Bounded PF9 capture from one already-running panel. Never starts another QEMU."""
from __future__ import annotations

from collections import deque
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time


LIMIT = 240
COLUMNS = ("sample", "host_ms", "tick", "pf9", "auto", "flips", "sent", "received", "gaps", "errors", "output_mode")
EVENT_FIELDS = ("action", "origin", "issued_utc", "issued_ms", "reply_ms", "reply_pf9", "reply_auto", "reply_flips")
IDENTITY = ("project", "session_id", "elf_sha256", "image_sha256", "input_sha256", "build_time")
HEX32 = re.compile("[0-9a-f]{32}")
HEX64 = re.compile("[0-9a-f]{64}")


def _json(data):
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("ascii")


def digest(data):
    return hashlib.sha256(_json(data)).hexdigest()


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Timeline:
    """Keep events attached to their first post-reply sample so eviction is atomic."""
    def __init__(self):
        self.start = time.monotonic()
        self.rows = deque(maxlen=LIMIT)
        self.index = 0

    def clock_ms(self):
        return round((time.monotonic()-self.start)*1000)

    def issue(self, action, origin):
        return dict(action=action, origin=origin, issued_utc=_utc(), issued_ms=self.clock_ms())

    def reply(self, event, echo):
        event.update(reply_ms=self.clock_ms(), reply_pf9=echo["odr"], reply_auto=echo["auto"],
                     reply_flips=echo["flips"])

    def append(self, row, event=None):
        if self.rows and row["tick"] < self.rows[-1][0][2]:
            self.rows.clear()  # Don't draw a connection over a 32-bit kernel tick wrap.
        self.index += 1
        values = [self.index, self.clock_ms(), row["tick"], row["odr"], row["auto"], row["flips"],
                  row["sent"], row["received"], row["gaps"], row["errors"], row["mode"]]
        self.rows.append((values, event))

    def packet(self, row):
        result = {k:row[k] for k in IDENTITY}
        result.update(ack=row["ack"], captured_utc=_utc(), points=[p for p,_ in self.rows],
                      events=[dict(event, sample=p[0], tick=p[2]) for p,event in self.rows if event])
        return result


def _valid_timestamp(value):
    return isinstance(value,str) and bool(
        re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}\.[0-9]{3}\+00:00", value))


def _integer(value, hi=0xffffffff):
    return type(value) is int and 0 <= value <= hi


def _check(packet, status):
    if (not isinstance(packet, dict) or set(packet) != set(IDENTITY) | {"ack", "captured_utc", "points", "events"}
            or status.get("capture_sha256") != digest(packet) or not status.get("running")
            or any(packet[k] != status.get(k) for k in IDENTITY+("ack",))
            or packet["session_id"] != status.get("session")
            or not HEX32.fullmatch(packet["session_id"]) or not HEX32.fullmatch(packet["ack"])
            or not all(HEX64.fullmatch(packet[k]) for k in ("elf_sha256","image_sha256","input_sha256"))
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}",packet["project"])
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:]{8}",packet["build_time"])
            or not _valid_timestamp(packet["captured_utc"])):
        raise ValueError("Panel snapshot does not match the requested session and build.")
    rows, events = packet["points"], packet["events"]
    if (not isinstance(rows, list) or not 2 <= len(rows) <= LIMIT
            or not isinstance(events, list) or len(events) > len(rows)):
        raise ValueError("Panel capture needs 2–240 samples. Wait for the next tick and retry.")
    for i,row in enumerate(rows):
        if (not isinstance(row,list) or len(row) != len(COLUMNS) or not _integer(row[0]) or row[0] < 1
                or not _integer(row[1], 2**53-1) or not all(_integer(n) for n in row[2:])
                or row[3] > 1 or row[4] > 1 or row[10] != 1):
            raise ValueError("Invalid PF9 capture sample.")
        if i and (row[0] != rows[i-1][0]+1 or row[1] < rows[i-1][1] or row[2] < rows[i-1][2]):
            raise ValueError("Panel samples are out of order.")
    previous = rows[0][0]-1
    for e in events:
        if (not isinstance(e, dict) or set(e) != set(EVENT_FIELDS) | {"sample","tick"}
                or e["action"] not in ("on", "off", "auto") or e["origin"] not in ("gui", "mcp")
                or not _valid_timestamp(e["issued_utc"]) or not _integer(e["sample"])
                or not previous < e["sample"] <= rows[-1][0] or not _integer(e["tick"])
                or not _integer(e["reply_pf9"],1) or not _integer(e["reply_auto"],1)
                or not _integer(e["reply_flips"]) or not _integer(e["issued_ms"],2**53-1)
                or not _integer(e["reply_ms"],2**53-1)):
            raise ValueError("Invalid panel command marker.")
        index = e["sample"]-rows[0][0]
        point = rows[index]
        if (point[2] != e["tick"] or not e["issued_ms"] <= e["reply_ms"] <= point[1]
                or (index and e["issued_ms"] < rows[index-1][1])):
            raise ValueError("Command and panel timeline disagree.")
        previous = e["sample"]


def describe(packet, status):
    """Validate IPC again before creating HTML, CSV or an agent-facing response."""
    try:
        _check(packet, status)
    except (TypeError, KeyError, RecursionError) as exc:
        raise ValueError("Invalid panel capture metadata.") from exc
    rows = packet["points"]
    event_map = {e["sample"]:e for e in packet["events"]}
    uncertain = []
    mismatches = []
    for a,b in zip(rows, rows[1:]):
        flips = (b[5]-a[5]) & 0xffffffff
        if b[0] in event_map:
            # Manual commands can change the output without incrementing the timer counter.
            uncertain.append(b[0])
        elif flips > 1 or ((flips & 1) != (a[3] ^ b[3])) or a[4] != b[4] or b[1]-a[1] > 500:
            uncertain.append(b[0])
    csv_out = io.StringIO(newline="")
    writer = csv.writer(csv_out, lineterminator="\n")
    writer.writerow(("project","session_id","elf_sha256")+COLUMNS+EVENT_FIELDS)
    for row in rows:
        event = event_map.get(row[0],{})
        if event:
            auto = event["action"]=="auto"
            if (event["reply_auto"] != auto or row[4] != auto or
                    (not auto and (event["reply_pf9"] != (event["action"]=="off") or row[3]!=event["reply_pf9"]))):
                mismatches.append(row[0])
        writer.writerow([packet["project"],packet["session_id"],packet["elf_sha256"],*row,
                         *(event.get(k,"") for k in EVENT_FIELDS)])
    raw = csv_out.getvalue().encode("ascii")
    note = ("同一面板实例的历史快照。命令时间按主机发送与 FinSH 应答记录，标记落在应答后首次采样，"
            "不代表精确边沿。阴影区间可能漏采。仿真数据不能代替实板测量。")
    result = dict(packet)
    del result["ack"]
    result.update(ok=True, simulation_only=True, source="live_panel", action="capture",
                  samples=len(rows), columns=list(COLUMNS), changes_seen=sum(a[3]!=b[3] for a,b in zip(rows,rows[1:])),
                  span_ticks=rows[-1][2]-rows[0][2], span_ms=rows[-1][1]-rows[0][1],
                  discarded_samples=rows[0][0]-1, uncertain_before=uncertain,
                  command_mismatch_samples=mismatches, queue_fault_seen=any(r[8] or r[9] for r in rows),
                  csv_sha256=hashlib.sha256(raw).hexdigest(), note=note)
    return result, raw


def export(packet, status):
    """Save one immutable, content-addressed export separate from studio_trace records."""
    import studio_core as core
    import studio_artifacts as art
    result, raw = describe(packet, status)
    # describe accepts only numbers and constrained identifiers/timestamps as external fields.
    page = _PAGE.replace("@@DATA@@", _json(result).decode("ascii")).encode("utf8")
    files = {"panel.html":page, "panel.csv":raw, "panel.json":_json(result)+b"\n"}
    hashes = {name:hashlib.sha256(data).hexdigest() for name,data in files.items()}
    parent = core.HERE
    for piece in ("exports", "panel", result["project"]):
        parent = parent/piece
        art._mkdir_checked(parent)
    destination = parent/hashes["panel.html"][:32]
    if destination.is_symlink() or destination.is_junction():
        raise ValueError("Unexpected linked panel export folder.")
    if not destination.exists():
        with TemporaryDirectory(dir=parent,prefix=".capture-") as tmp:
            staging = Path(tmp)/"ready"
            staging.mkdir()
            for name, data in files.items():
                (staging/name).write_bytes(data)
            staging.rename(destination)
    if not destination.is_dir() or {p.name for p in destination.iterdir()} != set(files):
        raise ValueError("Unexpected existing panel export.")
    for name, expected in hashes.items():
        if core.file_sha256(art._file(destination/name, destination)) != expected:
            raise ValueError("Panel export differs from the recorded bytes. No files overwritten.")
    return dict(result, html=str(destination/"panel.html"), csv=str(destination/"panel.csv"),
                trace_json=str(destination/"panel.json"), html_sha256=hashes["panel.html"],
                trace_sha256=hashes["panel.json"])


_PAGE = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PF9 面板波形 · RT-Thread Studio</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101822;color:#f1f8ff;font:15px/1.6 "Segoe UI","Microsoft YaHei UI",sans-serif}
main{max-width:1160px;margin:auto;padding:30px 24px 42px}
header,.between{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
h1{font-size:clamp(23px,3vw,31px);margin:4px 0 16px}h2{font-size:18px;margin:0}
p{margin:5px 0}.meta,small{font-size:13px;color:#acbfd4}
.cyan{color:#6ce4ce}.warn{color:#ffd181}code{font:14px/1.6 Consolas,monospace;overflow-wrap:anywhere}
section{background:#172536;border:1px solid #31455c;border-radius:14px;padding:19px 22px;margin:12px 0}
.chart,.scroll{overflow:auto}.scroll{max-height:275px}svg{display:block;width:100%;touch-action:pan-y}
.legend{display:flex;flex-wrap:wrap;gap:4px 18px;color:#b3c6da;font-size:13px;margin-bottom:5px}
.legend i{display:inline-block;width:14px;height:10px;margin-right:5px;border-radius:2px}
[hidden]{display:none!important}
svg text{fill:#b3c6da;font:14px "Segoe UI","Microsoft YaHei UI",sans-serif}svg .accent{fill:#ffd181;font-weight:bold}
input{width:100%;accent-color:#6ce4ce;cursor:ew-resize}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:8px 0 14px}
.grid div{background:#101d2c;border-radius:8px;padding:10px 14px;min-width:0}
b{display:block;font:600 19px/1.45 Consolas,"Microsoft YaHei UI",monospace;overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse;min-width:685px;font-size:14px;text-align:left}
th,td{white-space:nowrap;border-bottom:1px solid #30455a;padding:8px 9px}
th{color:#b9cde1;background:#172536;position:sticky;top:0}
button{cursor:pointer;border:1px solid #425b74;background:#1d344b;color:#e2f5ff;border-radius:6px;padding:6px 10px}
button:hover,button.active,button:focus-visible{background:#71e0ca;color:#102534}
details{margin-top:18px;color:#acc0d6}summary{cursor:pointer;color:#e4f1ff}
@media(max-width:850px){
table,tbody{display:block;min-width:0}thead{display:none}.scroll{max-height:390px}
tr{display:grid;grid-template-columns:1fr 1fr;border-bottom:1px solid #30455a;padding:7px 0}
td{padding:3px;white-space:normal;overflow-wrap:anywhere;border:0}
td:first-child{grid-column:1/-1}td:not(:first-child):before{display:block;content:attr(data-label);color:#b3c6da;font-size:12px}}
@media(max-width:700px){main{padding:14px}section{padding:15px}.grid{grid-template-columns:repeat(2,1fr);gap:8px}
svg text{font-size:12px}.grid div{padding:8px}.legend{font-size:12px}}
</style>
<main>
<header><div class="cyan">RT-Thread Studio　/　QEMU 同一会话</div><code id="sid"></code></header>
<h1>PF9 面板波形</h1>
<div class="between"><code id="project"></code><span class="meta" id="time"></span></div>
<section>
<div class="between"><h2>引脚电平与控制模式</h2><span class="meta" id="scope"></span></div>
<div class="chart"><svg viewBox="0 0 940 232" id="wave" aria-label="PF9 电平，横轴为主机毫秒，阴影处采样可能不连续"></svg></div>
<div class="legend"><span>横轴　面板开始记录后的主机时间 / ms</span>
<span><i style="background:#76baff"></i>自动</span><span><i style="background:#ddae69"></i>手动</span>
<span><i style="background:#725849"></i>命令期间或采样间隔较大</span></div>
<input type="range" aria-label="逐点检查" id="range" min="0" step="1">
<div class="between meta"><span>移动指针或拖动滑块查看。用方向键逐点检查。</span><span id="point"></span></div>
<div class="grid">
<div><small>主机时间　ms</small><b id="host"></b></div>
<div><small>内核节拍　tick</small><b id="tick"></b></div>
<div><small>PF9　/　LED</small><b class="cyan" id="led"></b></div>
<div><small>控制模式</small><b id="mode"></b></div>
</div>
<div class="between"><div id="queue"></div><small id="flips"></small></div>
<p class="warn" id="alert"></p>
</section>
<section><div class="between"><h2>操作记录</h2><small id="total"></small></div>
<p class="meta">点序号可定位首次回读。主机时间从面板开始记录时起算。</p>
<div class="scroll"><table id="commands"><thead><tr><th>采样点</th><th>来源</th><th>命令</th>
<th>发出 → 应答　ms</th><th>回读 tick</th><th>应答 PF9</th><th>回读 PF9</th></tr></thead><tbody id="rows"></tbody></table></div>
<p id="empty" class="meta">此段没有操作。请在面板中点亮、熄灭或恢复自动后再次采集。</p>
</section>
<p id="note" class="meta"></p>
<details><summary>核对固件与记录</summary><p>会话　<code id="fullsid"></code></p>
<p>ELF　<code id="elf"></code></p><p>CSV　<code id="csv"></code></p>
<p>固件构建时间　<span id="build"></span></p></details>
</main>
<script>
"use strict";
const data=@@DATA@@,pts=data.points,events=data.events,doc=document;
const el=id=>doc.getElementById(id), set=(id,value)=>el(id).textContent=value;
const start=pts[0][1], end=pts[pts.length-1][1], span=Math.max(1,end-start), first=pts[0][0];
let px,cursor,dot,width;
const py=pin=>pin?64:145;
set('sid','会话 '+data.session_id.slice(0,12)); set('fullsid',data.session_id);
set('project',data.project+'　·　ELF '+data.elf_sha256.slice(0,12));
set('time','快照 '+new Date(data.captured_utc).toLocaleString('zh-CN'));
set('build',data.build_time);set('csv',data.csv_sha256);set('elf',data.elf_sha256);
set('scope',pts.length+' 个采样点　·　'+data.changes_seen+' 次可见电平变化　·　'+data.span_ticks+' tick');
set('note',data.note+' 最多保留最近 240 点，本次窗口之前有 '+data.discarded_samples+' 点未收录。');
set('total',events.length+' 条命令');
let warnings=[];
if(data.queue_fault_seen) warnings.push('收发或序号计数中存在异常');
if(data.command_mismatch_samples.length) warnings.push('请复核命令与回读不一致的采样点 '+data.command_mismatch_samples.join('、'));
if(!data.span_ticks) warnings.push('尚未观察到内核节拍推进');
set('alert',warnings.join('。'));
function shape(name,attrs,label){
 const node=doc.createElementNS('http://www.w3.org/2000/svg',name);
 for (const [key,val] of Object.entries(attrs))node.setAttribute(key,val);
 if(label!==undefined)node.textContent=label;
 el('wave').appendChild(node);return node;
}
const line=(x1,y1,x2,y2,stroke,w=1)=>shape('line',{x1,y1,x2,y2,stroke,'stroke-width':w});
function draw(){
const svg=el('wave');
width=Math.max(280,Math.min(1000,svg.clientWidth));
svg.setAttribute('viewBox','0 0 '+width+' 232');svg.replaceChildren();
const left=52,right=width-38,n=Math.max(2,Math.min(6,Math.floor((right-left)/90)));
px=t=>left+(right-left)*(t-start)/span;
for(let i=0;i<=n;i++){
 const t=start+span*i/n,x=px(t);
 line(x,36,x,195,'#34495e');shape('text',{x,y:218,'text-anchor':'middle'},Math.round(t));
}
for(const pin of [0,1]){
 line(left,py(pin),right,py(pin),'#465b72');
 shape('text',{x:8,y:py(pin)+5},pin?'1  灭':'0  亮');
}
shape('text',{x:8,y:186},'模式');
const uncertain=new Set(data.uncertain_before);
for(let i=0;i<pts.length;i++){
 const b=pts[i], x=px(b[1]),y=py(b[3]);
 if(i){
  const a=pts[i-1],prev=px(a[1]);
  if(uncertain.has(b[0])){
   shape('rect',{x:prev,y:37,width:x-prev,height:158,fill:'#efb271',opacity:.18});
  }else{
   shape('path',{d:'M'+prev+' '+py(a[3])+' H'+x+' V'+y,stroke:'#6ce4ce','stroke-width':2.8,fill:'none'});
   line(prev,181,x,181,a[4]?'#76baff':'#ddae69',8);
  }
 }
 shape('circle',{cx:x,cy:y,r:2.3,fill:'#89f0d6'});
 shape('circle',{cx:x,cy:181,r:3,fill:b[4]?'#76baff':'#ddae69'});
}
let last=-100;
for(let [index,e] of events.entries()){
 const p=pts[e.sample-first],x=px(p[1]);
 line(x,31,x,195,'#d9ae66',1.5);
 if(x-last>10+10*String(index+1).length){shape('text',{x,y:23,'text-anchor':'middle',class:'accent'},'#'+(index+1));last=x;}
}
cursor=line(left,32,left,196,'#f5f8ff',1.4);
dot=shape('circle',{r:5.4,fill:'#ffd181',stroke:'#172536','stroke-width':2});
}
draw();
const buttons=[];
for(const [index,e] of events.entries()){
 const tr=el('rows').insertRow(),btn=doc.createElement('button');
 btn.textContent='#'+(index+1)+'  ·  '+e.sample;
 btn.onclick=()=>show(e.sample-first);btn.title='发出时间 '+e.issued_utc;tr.insertCell().appendChild(btn);
 buttons.push(btn);
 for(const value of [e.origin==='gui'?'桌面按钮':'MCP',({on:'点亮',off:'熄灭',auto:'自动'})[e.action],
  e.issued_ms+' → '+e.reply_ms,e.tick,e.reply_pf9,pts[e.sample-first][3]]){
  const cell=tr.insertCell();cell.dataset.label=el('commands').tHead.rows[0].cells[cell.cellIndex].textContent;
  cell.textContent=value;
 }
}
el('commands').hidden=!events.length;el('empty').hidden=!!events.length;
el('range').max=pts.length-1;
function show(i){
 const [seq,h,t,p,a,f,s,r,g,e]=pts[i],x=px(h);
 cursor.setAttribute('x1',x);cursor.setAttribute('x2',x);
 dot.setAttribute('cx',x);dot.setAttribute('cy',py(p));
 set('point','采样点 '+seq+'　/　窗口内 '+(i+1)+' / '+pts.length);
 set('host',h);set('tick',t);set('mode',a?'自动':'手动');set('led',p?'1 · 熄灭':'0 · 点亮');
 set('queue','收到 / 发送　'+r+' / '+s+'　　 序号异常 '+g+'　错误 '+e);
 set('flips','自动翻转计数 '+f);
 buttons.forEach((b,j)=>b.classList.toggle('active',events[j].sample===seq));
 el('range').value=i;
}
el('range').oninput=()=>show(Number(el('range').value));
el('wave').onpointermove=ev=>{
 const r=el('wave').getBoundingClientRect(),x=(ev.clientX-r.left)*width/r.width;
 let best=0;
 for(let i=1;i<pts.length;i++)if(Math.abs(px(pts[i][1])-x)<Math.abs(px(pts[best][1])-x))best=i;
 show(best);
};
window.addEventListener('resize',()=>{draw();show(Number(el('range').value));});
show(pts.length-1);
</script></html>"""
