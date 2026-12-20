"""Local, offline resource dashboard from a checked build and saved project declarations."""
from __future__ import annotations

import html
from pathlib import Path
from string import Template

import studio_artifacts as artifacts
import studio_core as core
import studio_evidence as evidence
import studio_pins as pins


_TARGETS={"hardware_project":"实板工程 · 未核实上板","qemu":"QEMU 虚拟板","unclassified":"未登记板型"}
_STATES={"observed":"已观察到心跳","fault":"出现异常","review":"需复核","insufficient":"证据不足"}
_TRANSPORT={"complete":"通信完成","missing_prompt":"未收到完整提示","rejected":"命令被拒","unknown":"旧版未记录"}
_CAPACITY={"linker_map":"已核验的链接分区","board_profile":"登记模板容量",None:"容量待核"}
_MEMORY_NOTE=("Flash 按 text + data 统计，静态 RAM 按 data + bss 统计。"
              "容量优先采用与该用量一致的主链接分区。未计入独立 CCM、外部存储或运行时堆栈余量。")
_SCOPE=("仅分析已保存的声明与可核验的构建。未访问开发板。"
        "串口摘要未与固件绑定，未列出的引脚或外设不能据此判断为空闲。")


def _memory(report,profile,warnings):
    """Never mix an ELF-wide byte count with arbitrary map banks or an unverified old map."""
    binary=report.get("memory") or {}
    verified=(report.get("link_audit") or {}).get("map_verified") is True
    regions=binary.get("regions",[]) if verified else []
    result={"usage_note":_MEMORY_NOTE,"regions":regions[:16]}
    for kind,origin,field in (("flash","0x08000000","flash_bytes"),("ram","0x20000000","sram_bytes")):
        used=binary.get(kind+"_bytes")
        template=(profile or {}).get("memory",{}).get(field)
        capacity=template
        source="board_profile" if template else None
        candidates=[r for r in regions if r["origin"].lower()==origin and r["capacity_bytes"]>0]
        if len(candidates)==1 and candidates[0]["used_bytes"]==used:
            capacity=candidates[0]["capacity_bytes"]
            source="linker_map"
            if template and template!=capacity:
                warnings.append(kind.upper()+" 主链接分区与登记容量不一致，请核对链接脚本和芯片。")
        elif used is not None:
            warnings.append(kind.upper()+" 缺少可对应的主分区。"+("容量按已核对的登记模板列出。" if template else "仅报告 ELF 用量。"))
        if used is not None and capacity and used>capacity:
            warnings.append(kind.upper()+" 用量超出所列容量，请核查分区和目标。")
        comparable=bool(capacity and used is not None)
        result[kind]={"used_bytes":used,"capacity_bytes":capacity,"capacity_source":source,
                      "used_source":"elf" if used is not None else None,
                      "remaining_bytes":capacity-used if comparable else None,
                      "used_percent":round(100*used/capacity,2) if comparable else None}
    return result


def _peripherals(mapping):
    """A timer channel alone doesn't establish that PWM mode is enabled."""
    profile=mapping["profile"] or {}
    cfg=profile.get("settings",{})
    result={"adc":[],"uart":[],"pwm":[],"timers":[],"other":[]}
    for row in mapping["peripherals"]:
        item={k:row[k] for k in ("bus","pins","channels","bsp_enabled","used_as_console","registered_in_source")}
        bus=row["bus"]
        if bus.startswith("ADC"):
            group="adc"
            if bus=="ADC1" and cfg.get("adc_pin"):
                item.update(pin=cfg["adc_pin"],channel=profile["adc_channel"],resolution_bits=12)
        elif bus.startswith(("UART","LPUART")):
            group="uart"
            if bus=="UART1" and cfg.get("uart_tx"):
                item.update(tx=cfg["uart_tx"],rx=cfg["uart_rx"],baud=cfg["baud"],format="8N1")
        elif bus=="TIM3" and cfg.get("pwm_pin"):
            group="pwm"
            item.update(pin=cfg["pwm_pin"],channel="TIM3_CH1",frequency_hz=cfg["pwm_hz"],duty_percent=cfg["pwm_duty"])
        elif bus.startswith("TIM") and row["pwm_channels"]:
            group="pwm"
            item["channels"]=row["pwm_channels"]
            item["pins"]=[pin["pin"] for pin in mapping["pins"]
                          if any(pins._pin_role(s) in item["channels"] for s in pin["signals"])]
        elif bus.startswith("TIM"):
            group="timers"
        else:
            group="other"
        result[group].append(item)
    return result


def _dashboard(project,configuration,capture_id):
    _,base,_,_,record=core.build_context(project,configuration)
    current=True
    # Only a missing/stale build falls back. Malformed captures and inconsistent reads must still fail.
    try:
        elf,meta=core.checked_build(project,configuration)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError):
        current=False
    mapping=pins.pinout(project,80)
    profile=mapping["profile"]
    if current:
        report=evidence._summarize(project,configuration,capture_id)
        build={"current":True,"status":"current","time":report["build_time"],"elf_sha256":report["elf_sha256"],
               "input_sha256":report["input_sha256"],"summary":report["build_summary"],
               "versions":report["build_versions"],"log_verified":report["build_log_verified"]}
    else:
        report=evidence._source(project,configuration,base)
        report["target"]="qemu" if core.is_sim_project(project) else "hardware_project" if profile else "unclassified"
        report["competition"]=evidence._competition(report)
        build={"current":False,"status":"unverified" if record.is_file() else "not_built"}
        report["warnings"].insert(0,"没有可核验的当前固件，仅列静态信息。请保存工程并通过 studio_build 构建。")
        if capture_id:report["warnings"].append("当前固件未核实，未读取所选串口摘要。")
    warnings=list(report["warnings"])
    warnings.extend((w.get("pin","")+" "+w["message"]).strip() for w in mapping["warnings"])
    if mapping["scan"]["truncated"] or mapping["scan"]["skipped"]:
        warnings.append("引脚扫描有跳过或截断，数量仅代表已识别项。")
    gpio={k:mapping[k] for k in ("pins","pin_count","conflict_count","conflicts","reserved","oscillators",
                                 "console","ioc","scan","notes")}
    gpio["digital_count"]=sum(r["usage"]=="gpio" for r in mapping["pins"])
    gpio["peripheral_pin_count"]=sum(r["usage"]=="peripheral" for r in mapping["pins"])
    result={"ok":True,"project":project,"configuration":configuration,"target":report["target"],
            "chip":profile["chip"] if profile else mapping["studio_chip"],"board":profile["board"] if profile else None,
            "build":build,"memory":_memory(report,profile,warnings),"gpio":gpio,
            "peripherals":_peripherals(mapping),"serial":report.get("serial"),"simulation":report.get("simulation"),
            "competition":report["competition"],"scope":_SCOPE,"physical_run_verified":False,
            "warnings":list(dict.fromkeys(warnings))}
    if current:artifacts._check_snapshot(project,configuration,elf,meta)
    return result


def _e(value):
    return html.escape(str(value),quote=True)


def _value(n,unit=""):
    return "未记录" if n is None else f"{n:,}"+unit


def _badge(text,tone="neutral"):
    return '<span class="badge '+tone+'">'+_e(text)+'</span>'


def _meter(title,item):
    percent=item["used_percent"]
    pct="待核" if percent is None else f"{percent:.2f}%"
    color="no-data" if percent is None else "overflow" if percent>100 else ""
    fill=min(100,max(0,percent or 0))
    used=_value(item["used_bytes"]," B") if item["used_bytes"] is not None else "待构建"
    cap=_value(item["capacity_bytes"]," B") if item["capacity_bytes"] else "未知"
    remaining="未计算余量" if percent is None else "余量 "+_value(item["remaining_bytes"]," B")
    return (f'<article class="meter {color}"><div class="line"><h3>{title}</h3><b>{pct}</b></div>'
            f'<p class="size">{used} <small>/ {cap}</small></p>'
            f'<div class="track"><div style="width:{fill:.2f}%"></div></div>'
            f'<div class="line minor"><span>{_CAPACITY[item["capacity_source"]]}</span><span>{remaining}</span></div></article>')


def _peripheral_cards(result):
    groups=result["peripherals"]
    cards=[]
    gpio=result["gpio"]
    for title,group in (("GPIO","gpio"),("ADC","adc"),("PWM","pwm"),("UART","uart")):
        labels=[]
        if group=="gpio":
            labels=[r["pin"]+" · "+(r["board_role"] or "、".join(r["labels"][:2]) or "数字引脚")
                    for r in gpio["pins"] if r["usage"]=="gpio"]
        for item in groups.get(group,[]):
            if "baud" in item:
                text=f'{item["bus"]} · {item["baud"]} 8N1<br>TX {item["tx"]}　RX {item["rx"]}'
            elif "frequency_hz" in item:
                text=f'{item["channel"]} · {item["pin"]}<br>{item["frequency_hz"]:,} Hz　{item["duty_percent"]}%'
            elif "resolution_bits" in item:
                text=f'{item["bus"]} · {item["pin"]}<br>通道 {item["channel"]}　{item["resolution_bits"]} 位'
            else:
                text=_e("、".join(item["channels"]) or item["bus"])+"<br>"+_e("、".join(item["pins"]) or "引脚未识别")
            labels.append(text)
        content="<br>".join(_e(l) if group=="gpio" else l for l in labels[:3])
        if len(labels)>3:content+=f"<br>另有 {len(labels)-3} 项"
        if not labels:
            content="未识别到声明"
            if group=="pwm" and groups["timers"]:content="存在定时器声明<br>需确认 PWM 模式"
        unit="个数字引脚" if group=="gpio" else "项声明"
        count=f"{len(labels)} {unit}" if labels else "待核"
        cards.append(f'<article class="peripheral"><h3>{title}</h3><strong>{count}</strong><p>{content}</p></article>')
    return "".join(cards)


def _pin_table(gpio):
    rows=[]
    labels={"board_profile":"登记","ioc":"CubeMX","ioc_label":"CubeMX 标签","GET_PIN":"引脚宏",
            "HAL_pair":"HAL 宏","gpio_mask":"寄存器","HAL_GPIO":"GPIO 操作","HAL_GPIO_Init":"HAL 初始化"}
    for row in gpio["pins"]:
        signals="、".join(row["signals"]) or "用途待核"
        refs=[]
        for ev in row["evidence"]:
            ref=labels.get(ev["kind"],"源码")
            if ev["line"]:ref+=" · "+ev["file"]+" #"+str(ev["line"])
            if ref not in refs:refs.append(ref)
        names="、".join(row["labels"])
        state=_badge("需复核","review") if row["review"] else _badge("已声明")
        rows.append(f'<tr><th>{_e(row["pin"])}</th><td>{_e(signals)}<small>{_e(names)}</small></td>'
                    f'<td>{"<br>".join(map(_e,refs))}</td><td>{state}</td></tr>')
    if rows:
        return ('<div class="scroll"><table><thead><tr><th>引脚</th><th>信号与标签</th><th>声明来源</th>'
                '<th>状态</th></tr></thead><tbody>'+"".join(rows)+'</tbody></table></div>')
    return '<p class="empty">未识别到可列出的 GPIO 声明，请核对源码或 CubeMX 配置。</p>'


def _reservations(gpio):
    osc=[" · ".join((item["pin"]," / ".join(item["roles"]) or "用途待核")) for item in gpio["oscillators"]]
    result="<p><b>晶振端子</b>　"+_e("，".join(osc) or "未识别到声明")+"</p>"
    groups={}
    for item in gpio["reserved"]:
        groups.setdefault(item["reason"],[]).append(item["pin"])
    reasons=["<li>"+_e(reason)+"　"+_e("、".join(group))+"</li>" for reason,group in groups.items()]
    if reasons:
        result+='<details><summary>模板限制与保留引脚</summary><ul>'+"".join(reasons)+"</ul></details>"
    else:result+='<p class="minor">没有已核实的板型登记，未推断保留引脚。</p>'
    return result+"".join('<p class="minor">'+_e(note)+"</p>" for note in gpio["notes"])


def _plot(rows,fields,label):
    """Use sample sequence as X. Ticks can reset. Keep disabled ADC and timeouts out of the curve."""
    valid=[r[key] for r in rows for key in fields if r[key]>=0]
    if not valid:
        return f'<figure><h3>{label}</h3><p class="empty">无有效读数</p></figure>'
    lo,hi=min(valid),max(valid)
    if lo==hi:
        lo=max(0,lo-1)
        hi+=1
    def x(row):return 96+424*(row["sample"]-1)/(rows[-1]["sample"]-1)
    def y(value):return 18+116*(hi-value)/(hi-lo)
    parts=[f'<figure><h3>{label}</h3><small class="scale">{hi:,}</small>',
           f'<svg viewBox="88 9 440 134" role="img" aria-label="{label}">',
           '<path class="grid" d="M96 18H520 M96 134H520"/>']
    for key in fields:
        prev=None
        for r in rows:
            val=r[key]
            if val<0:
                prev=None
                continue
            a,b=x(r),y(val)
            if prev:
                parts.append(f'<path class="{key}" d="M{prev[0]:.1f} {prev[1]:.1f}L{a:.1f} {b:.1f}"/>')
            parts.append(f'<circle class="{key}" cx="{a:.1f}" cy="{b:.1f}" r="3"><title>第 {r["sample"]} 帧 · {val}</title></circle>')
            prev=(a,b)
    parts.append(f'</svg><small class="scale">{lo:,}</small><div class="line minor"><span>第 1 帧</span>'
                 f'<span>第 {rows[-1]["sample"]} 帧</span></div>')
    legend={"sent":"发送","received":"接收","adc":"ADC 原始值"}
    parts.extend(f'<span class="key {key}">{legend[key]}</span>' for key in fields)
    return "".join(parts)+"</figure>"


def _serial_html(sample,current,simulation=False):
    if simulation:
        return '<p class="empty">QEMU 仿真工程不附加实物串口记录。仿真状态见下方比赛专项检查。</p>'
    if not sample:
        msg="未附加采样。可在构建有效时传入已保存的 capture_id。" if current else "仅有静态信息，未载入历史采样。"
        return '<p class="empty">'+msg+'</p>'
    health=sample["health"]
    state=health["state"]
    tone={"observed":"supported","insufficient":"neutral"}.get(state,"review")
    stamp=_e(sample["captured_utc"][:19].replace("T"," "))
    result=(_badge(_STATES[state],tone)+" "+_badge(_TRANSPORT[health["transport"]])+" "+_badge("未绑定固件")+
            f'<p class="minor">{stamp} UTC　{sample["baud"]} 波特　'
            f'{sample["duration_ms"]:,} ms　{sample["heartbeat_count"]:,} 个有效心跳</p>')
    last=sample["last_heartbeat"] or {}
    nums=[("疑似复位",health.get("possible_resets")),("消息间断峰值",health.get("gaps_peak")),
          ("错误计数峰值",health.get("errors_peak")),("ADC 超时",health.get("adc_timeouts")),
          ("串口丢包峰值",health.get("uart_drops_peak")),("串口丢包末值",health.get("uart_drops_last")),
          ("线程栈峰值",sample["peak_stack_percent"]),("观察到的线程",sample["thread_count"])]
    result+='<div class="metrics">'+"".join(
        f'<div><small>{name}</small><strong>{_value(n,"%" if name=="线程栈峰值" else "")}</strong></div>'
        for name,n in nums)+"</div>"
    if sample["legacy"]:
        return result+'<p class="minor">旧版摘要没有完整窗口，无法还原峰值和趋势。未记录的项目不能按零计算。</p>'
    result+=(f'<p>末帧发送 {_value(last.get("sent"))}，接收 {_value(last.get("received"))}。'
             f'重复帧 {health["duplicate_frames"]}，异常格式 {health["invalid_heartbeats"]}。'
             f'计时回退 {health["tick_regressions"]}，收发回退 {health["counter_regressions"]}，'
             f'计时自然回绕候选 {health["tick_wraps"]}，收发回绕候选 {health["counter_wraps"]}。</p>'
             f'<p class="minor">计时与收发同时回退只提示疑似复位，需复核乱序和复位原因。'
             f'栈使用率达到观察阈值 {health["stack_watch_percent"]}% 的线程有 {health["high_stack_threads"]} 个。</p>')
    rows=health["timeline"]
    if len(rows)>1:
        result+=('<div class="plots">'+_plot(rows,("sent","received"),"消息收发计数")+
                 _plot(rows,("adc",),"ADC 采样")+'</div>'
                 f'<p class="minor">横轴为心跳序号。展示 {len(rows)} 帧，省略 {health["omitted"]} 帧。'
                 '异常计数覆盖整个采样窗口。ADC 停用或超时的点不连线。</p>')
    else:result+='<p class="minor">至少需要两个有效心跳才能绘制趋势。</p>'
    return result


def _html(result):
    layout=Template(Path(__file__).with_name("resources_template.html").read_text(encoding="utf-8"))
    build=result["build"]
    gpio=result["gpio"]
    contest=result["competition"]
    checks="".join('<li>'+_badge(evidence.CHECK_LABELS[c["status"]],c["status"])+'<div><b>'+_e(c["label"])+
                   '</b><p>'+_e(c["detail"])+'</p></div></li>' for c in contest["checks"])
    warnings="".join("<li>"+_e(w)+"</li>" for w in result["warnings"]) or "<li>没有额外提示。</li>"
    memory=result["memory"]
    return layout.substitute(
        title=_e(result["project"]),configuration=_e(result["configuration"]),target=_TARGETS[result["target"]],
        chip=_e(result["chip"] or "芯片待核"),board=_e(result["board"] or "未指定实板"),
        mode="已核验当前构建" if build["current"] else "仅静态信息 · 待构建",
        stamp=_e(build.get("time") or "未引用历史构建"),scope=_e(result["scope"]),
        flash=_meter("Flash",memory["flash"]),ram=_meter("静态 RAM",memory["ram"]),
        memory_note=_e(memory["usage_note"]),peripherals=_peripheral_cards(result),
        pins=_pin_table(gpio),reserved=_reservations(gpio),conflicts=gpio["conflict_count"],
        serial=_serial_html(result["serial"],build["current"],result["target"]=="qemu"),
        checks=checks,contest_scope=_e(contest["scope"]),
        reference=_e(contest["reference"]),warnings=warnings,elf=_e(build.get("elf_sha256") or "待核验"))


def resources(project,configuration="Debug",capture_id="",export=False):
    """Return a bounded dashboard. No device access, simulation run, build or implicit report export."""
    evidence._check_options(capture_id,export)
    with core.exclusive():
        result=_dashboard(project,configuration,capture_id)
        return evidence._export_pair("resources",project,configuration,result,_html(result)) if export else result
