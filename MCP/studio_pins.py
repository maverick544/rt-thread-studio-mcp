"""Read-only pin evidence from STM32 CubeMX and RT-Thread application and board sources."""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import re
import studio_core as core

_FILE_LIMIT = 512 * 1024
_MAX_TOTAL = 16 * 1024 * 1024
_SEGMENT = re.compile(r"[\w ()+.-]{1,110}")
_SOURCE = {".c", ".h", ".cc", ".cpp", ".hpp"}
_SHIELD = re.compile(r'//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'', re.S)
_DEFINE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w{0,79})(?:[ \t]+([^\n]*))?$")
_PIN = re.compile(r"(?i)^P([A-K])(\d{1,2})(?=$|_|-| |\()")
_IOC = re.compile(r"(?i)^(P[A-K]\d{1,2}[^.=]{0,80})\.(Signal|GPIO_Label)$")
_GET = re.compile(r"\bGET_PIN\s*\(\s*([A-K])\s*,\s*(\d{1,3})[uU]?\s*\)")
_HAL_PIN = re.compile(r"\bGPIO_PIN_(\d{1,3})\b")
_BUS = re.compile(r"(?:^|_)(USART|LPUART|UART|I2C|SPI|CAN|FDCAN|ADC|TIM)([1-9]\d?)(?:_([A-Z0-9]{1,12}))?(?:$|_)")
_SENSITIVE = re.compile(r"PASSWORD|PASSWD|SECRET|TOKEN|CREDENT|API_?KEY|PRIVATE|COOKIE|AUTH_|SSID|^PSK|^KEY_[A-Z0-9]{10}",re.I)
_DEVICE = r"(?:uart|usart|lpuart|i2c|spi|can|adc|pwm|vcom|cdc|ttyS|console|rtt|usb)[0-9]{0,3}"
_CFG_CONSOLE = re.compile(r'^#\s*define\s+RT_CONSOLE_DEVICE_NAME\s+"('+_DEVICE+r')"',re.I)
_USE_DEVICE = re.compile(r'\b(rt_device_find|rt_console_set_device|rt_device_register)\s*\(\s*(?:[^,();"\n]{1,64},\s*)?"('+_DEVICE+r')"',re.I)


def _safe_label(text):
    if not _SENSITIVE.search(text) and re.fullmatch(r"[\w+./() -]{1,42}", text) and not re.search(r"[A-Fa-f0-9]{16,}",text):
        return text
    return ""


def _valid_part(p):
    return _SEGMENT.fullmatch(p.name) and not p.is_symlink() and not p.is_junction()


def _files(root, scan):
    """Bound directory and file work, never descend via links or parse non-project files."""
    pending=[(root,0)]
    entries=0
    seen=0
    size=0
    while pending:
        folder,depth=pending.pop()
        try:
            paths=[]
            for p in folder.iterdir():
                entries+=1
                if entries>6000:
                    scan["truncated"]=True
                    break
                paths.append(p)
        except OSError:
            scan["skipped"]+=1
            continue
        for p in sorted(paths,key=lambda f:f.name.casefold()):
            name=p.name.casefold()
            if depth==0 and name not in {"applications","board","cubemx_config","cubemx","core","rtconfig.h",".settings"} and p.suffix.lower()!=".ioc":
                continue
            if folder.name.lower()==".settings" and name!="projcfg.ini": continue
            try:
                if not _valid_part(p):
                    scan["skipped"]+=1
                    continue
                if p.is_dir():
                    if depth<6 and name not in {"drivers","libraries","middlewares","debug","release",".git","build"}:
                        pending.append((p,depth+1))
                    else:scan["skipped"]+=1
                    continue
                ext=p.suffix.lower()
                if ext not in _SOURCE|{".ioc"} and name!="projcfg.ini":continue
                if name=="projcfg.ini" and folder!=root/".settings":continue
                if not p.is_file() or core.under(p,root)!=p:continue
                st=p.stat()
                if st.st_nlink!=1 or st.st_size>_FILE_LIMIT or len(p.relative_to(root).as_posix())>210:
                    scan["skipped"]+=1
                    continue
                if size+st.st_size>_MAX_TOTAL or seen>=800:
                    scan["truncated"]=True
                    return
                with p.open("rb") as file: raw=file.read(_FILE_LIMIT+1)
                if len(raw)>_FILE_LIMIT or b"\0" in raw:
                    scan["skipped"]+=1
                    continue
                size+=len(raw)
                seen+=1
                scan["files"]=seen
                yield p.relative_to(root).as_posix(),core.decode(raw)
            except (ValueError,OSError,RuntimeError):
                scan["skipped"]+=1


def _pin(bank,number):
    number=int(number)
    if number>15: return None
    return f"P{bank.upper()}{number}"


def _clean(text):
    # Preserve offsets and newlines. Quoted literals are masked when scanning C identifiers.
    def mask(m):return re.sub(r"[^\n]"," ",m[0])
    plain=_SHIELD.sub(lambda m:mask(m) if m[0].startswith("/") else m[0],text)
    code=_SHIELD.sub(mask,text)
    # Exclude literal #if 0 branches, including nested conditionals. Other branches
    # are static candidates, not claims about the preprocessor's active path.
    stack=[]
    for i,(line,src) in enumerate(zip(code.split("\n"),plain.split("\n")),1):
        if len(line)>4096:continue
        branch=re.match(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)",line)
        if branch:
            op,expression=branch.groups()
            zero=bool(re.fullmatch(r"\s*\(?\s*0[uUlL]*\s*\)?\s*",expression))
            if op in {"if","ifdef","ifndef"}:stack.append(op=="if" and zero)
            elif stack and op=="endif":stack.pop()
            elif stack:stack[-1]=(op=="elif" and zero)
            continue
        if not any(stack):yield i,line.strip(),src.strip()


def _bus(signal):
    match=_BUS.search(signal.upper())
    if not match:return "",""
    bus,num,role=match.groups()
    bus=("UART" if bus=="USART" else bus)+num
    return bus,role or ""


def _pin_role(signal):
    bus,role=_bus(signal)
    if bus:return bus+"_"+role if role in {"TX","RX","SCL","SDA","SCK","MISO","MOSI","NSS","CTS","RTS"} else bus
    if signal.startswith("GPIO_"): return "GPIO"
    return signal


def _collect_ioc(file,txt,add,warn):
    row={"file":file}
    signals={}
    for n,line in enumerate(txt.splitlines(),1):
        if len(line)>512 or "=" not in line: continue
        k,v=(s.strip() for s in line.split("=",1))
        if k in ("Mcu.CPN","Mcu.Name","Mcu.UserName") and re.fullmatch(r"STM32[A-Za-z0-9()_ /+.\-]{3,36}",v):
            row[k[4:]]=v
        if k=="Mcu.Package" and re.fullmatch(r"(?:[A-Z]{2,12})[0-9]{1,4}[A-Z0-9_-]{0,9}",v):row["package"]=v
        key=_IOC.fullmatch(k)
        if not key:continue
        match=_PIN.match(key[1])
        if not match:continue
        pin=_pin(match[1],match[2])
        if not pin:
            warn("invalid_pin",f"P{match[1].upper()}{match[2]}",file,n,"STM32 单组 GPIO 编号通常为 0 至 15，请核对。")
            continue
        v=_safe_label(v)
        if not v:continue
        if key[2].lower()=="signal":
            signals[pin]=v
            add(pin,"ioc",file,n,signal=v)
        elif not v.startswith((".","/")):add(pin,"ioc_label",file,n,label=v)
    row["signal_pins"]=len(signals)
    return row


def _collect_source(file,text,add,warn,flags,console,api,scan):
    definitions={}
    masks={}
    init={}
    direct_led=False
    for n,line,raw in _clean(text):
        if not line: continue
        define=_DEFINE.fullmatch(line)
        if define:
            key,body=define[1],(define[2] or "").strip()
            if file=="rtconfig.h" and re.fullmatch(r"(?:BSP_USING_(?:USART|UART|LPUART|SPI|I2C|ADC|CAN|PWM)\d*|RT_USING_(?:PIN|SERIAL|I2C|SPI|CONSOLE|DEVICE))",key):
                flags[key]=(body not in ("0","(0)","0U","0u","false"))
            if not _SENSITIVE.search(key):
                if re.fullmatch(r"(?:GPIO_PIN_\d{1,3}|GPIO[A-K])",body):
                    definitions[key]=(body,n)
                bit=re.fullmatch(r"P([A-K])(\d{1,2})",key)
                if bit and re.fullmatch(r"\(?\s*1[uUlL]*\s*<<\s*"+bit[2]+r"[uUlL]*\s*\)?",body):
                    masks[key]=(bit[1],n)
        cfg=_CFG_CONSOLE.match(raw)
        if cfg and file=="rtconfig.h":console.add(("macro",cfg[1].lower(),file,n))
        for m in _USE_DEVICE.finditer(raw):
            if line[m.start():m.start()+len(m[1])]==m[1]:
                console.add((m[1],m[2].lower(),file,n))
        if re.search(r"\brt_pin_(?:mode|write|read|attach_irq|irq_enable)\s*\(",line):
            api.setdefault("RT_USING_PIN",(file,n))
        if re.search(r"\b(?:led_write|led_is_on)\s*\(",line):direct_led=True
        for get in _GET.finditer(line):
            pin=_pin(*get.groups())
            if not pin:
                warn("invalid_pin","P"+get[1]+get[2],file,n,"GET_PIN 编号越界，请核对。")
                continue
            hint=define[1] if define else ""
            if not hint:
                match=re.search(r"\b([A-Za-z_]\w{0,40})\s*=\s*$",line[:get.start()])
                hint=match[1] if match else ""
            label=_safe_label(hint)
            add(pin,"GET_PIN",file,n,label=label,signal=_pin_role(label) if _bus(label)[0] else "")
        for found in re.finditer(r"\bP([A-K])(\d{1,2})\b",line):
            pin=found[0]
            if pin in masks and re.search(r"\bGPIO"+found[1]+r"(?:_ODR|_BSRR|->(?:ODR|BSRR))\b",line):
                if _pin(found[1],found[2]):
                    add(pin,"gpio_mask",file,n,signal="GPIO",label="LED" if direct_led and "led" in Path(file).stem.lower() else "",definition_line=masks[pin][1])
        for found in re.finditer(r"\bHAL_GPIO_(?:ReadPin|WritePin|TogglePin)\s*\(\s*GPIO([A-K])\s*,\s*GPIO_PIN_(\d{1,3})\b",line):
            pin=_pin(*found.groups())
            if pin:add(pin,"HAL_GPIO",file,n,signal="GPIO")
        assignment=re.search(r"\b(\w{1,50})\s*\.\s*(Pin|Alternate|Mode)\s*=\s*([^;]{1,210});",line)
        if assignment:
            variable,field,value=assignment.groups()
            if field=="Pin":
                init[variable]={"pins":_HAL_PIN.findall(value),"start":n}
            elif variable in init:
                if field=="Alternate":
                    alt=re.fullmatch(r"GPIO_AF\d+_([A-Z0-9_]{2,32})",value.strip())
                    if alt and _bus(alt[1])[0]:init[variable]["signal"]=_pin_role(alt[1])
                if field=="Mode" and re.match("GPIO_MODE_(?:INPUT|OUTPUT|IT_|EVT_)",value):
                    init[variable]["signal"]="GPIO"
        call=re.search(r"\bHAL_GPIO_Init\s*\(\s*GPIO([A-K])\s*,\s*&(\w{1,50})\s*\)",line)
        if call:
            rec=init.pop(call[2],{})
            if 0<=n-rec.get("start",-100)<24:
                for number in rec["pins"]:
                    pin=_pin(call[1],number)
                    if pin:add(pin,"HAL_GPIO_Init",file,n,signal=rec.get("signal",""),definition_line=rec["start"])
        if line=="}":init.clear()
    for key,(value,n) in definitions.items():
        hit=re.fullmatch(r"(.+?)(?:_Pin|_PIN)",key)
        if not hit or not _HAL_PIN.fullmatch(value):continue
        name=hit[1]
        for suffix in ("_GPIO_Port","_GPIO_PORT","_PORT"):
            linked=definitions.get(name+suffix)
            if not linked or not re.fullmatch(r"GPIO[A-K]",linked[0]):continue
            pin=_pin(linked[0][-1],value[9:])
            if pin:
                label=_safe_label(name)
                add(pin,"HAL_pair",file,n,label=label,signal=_pin_role(label) if _bus(label)[0] else "",port_line=linked[1])
            break


def pinout(project:str=core.DEMO,limit:int=36) -> dict:
    """Show bounded pin, console and bus evidence. No board access, generation or edits."""
    if type(limit) is not int or not 1<=limit<=80:raise ValueError("Use a pin limit from 1 to 80.")
    if not core.SAFE_NAME.fullmatch(project):raise ValueError("Invalid project.")
    base=core.PROJECTS/project
    if base.is_symlink() or base.is_junction():raise ValueError("Linked projects are not supported.")
    root=Path(core.project_info(project)["path"])
    if root!=base.resolve() or root.parent!=core.PROJECTS.resolve():raise ValueError("Not a local Studio project.")
    data=defaultdict(list)
    warnings=[]
    api,flags,devices={},{},set()
    ioc=[]
    scan={"files":0,"truncated":False,"skipped":0}
    chip=None
    profile=None
    config=False
    def add(pin,kind,file,line,**attrs):
        if len(data[pin])>=60:
            scan["truncated"]=True
            return
        rec={"kind":kind,"file":file,"line":line}
        rec.update({k:v for k,v in attrs.items() if v})
        data[pin].append(rec)
    def warn(kind,pin,file,line,reason):
        if len(warnings)>=48:
            scan["truncated"]=True
            return
        row={"code":kind,"message":reason}
        if pin:row["pin"]=pin
        if file:row.update(file=file,line=line)
        warnings.append(row)

    for file,txt in _files(root,scan):
        if file.lower().endswith(".ioc"):
            if len(ioc)<8:ioc.append(_collect_ioc(file,txt,add,warn))
            else:scan["truncated"]=True
        elif file.lower()==".settings/projcfg.ini":
            for line in txt.splitlines():
                name,_,value=line.partition("=")
                if name.strip()=="chip_name" and re.fullmatch(r"STM32[A-Za-z0-9]{3,20}",value.strip()):chip=value.strip()
                if name.strip()=="hardware_adapter" and value.strip()=="QEMU":profile="QEMU"
        else:
            config|=file=="rtconfig.h"
            _collect_source(file,txt,add,warn,flags,devices,api,scan)

    notes=["只检查已保存的静态声明，未展开所有条件编译、别名和重映射。多个用途须对照构建配置、原理图和实际接线复核。"]
    if not ioc:notes.append("未在受控目录找到可读取的 .ioc 文件，无法核对 CubeMX 复用配置。")
    if profile=="QEMU":notes.append("工程适配器为 QEMU，寄存器证据不代表实体板接线。")
    if len(ioc)>1:notes.append("检测到多个 .ioc 文件，映射可能对应不同板型或配置。")
    if config:
        for flag,(file,line) in api.items():
            if not flags.get(flag):warn("pin_api_without_flag",None,file,line,"发现 rt_pin_* 调用，rtconfig.h 未见启用 "+flag+"，请核对构建宏。")
    else:notes.append("未读取到 rtconfig.h，不判断 BSP 或 RT-Thread 宏。")
    declared={d for origin,d,_,_ in devices if origin=="macro"}
    selected={d for origin,d,_,_ in devices if origin=="rt_console_set_device"}
    registered={d for origin,d,_,_ in devices if origin=="rt_device_register"}
    if selected and declared and selected!=declared:
        warn("console_selection",None,None,None,"控制台设置调用与静态配置不同，可能存在主动切换。")
    console=[]
    bybus=defaultdict(set)
    for origin,d,file,line in sorted(devices):
        if len(console)<16:console.append(dict(device=d,source=origin,file=file,line=line))
        else:scan["truncated"]=True
        bus=_bus(d)[0]
        if bus:bybus[bus]
    rows=[]
    for pin,items in data.items():
        signals=sorted({x["signal"] for x in items if x.get("signal")})
        labels=sorted({x["label"] for x in items if x.get("label")})
        roles={_pin_role(r["signal"]) for r in items if r.get("signal") and r["kind"]!="HAL_GPIO"}
        mux={r["signal"] for r in items if r["kind"]=="ioc"}
        for signal in signals:
            bus=_bus(signal)[0]
            if bus:bybus[bus].add(pin)
        # E.g. an undirected HAL USART1 alternate does not contradict USART1_TX.
        keep={r for r in roles if not any(other.startswith(r+"_") for other in roles)}
        reasons=[]
        if len(mux)>1: reasons.append("同一引脚有多条不同的 CubeMX 信号声明。")
        elif len(keep)>1:reasons.append("静态源码和复用信号存在不同用途，需确认有效配置。")
        elif mux and not any(s.startswith("GPIO_") for s in mux) and any(
            x["kind"]=="GET_PIN" and re.search(r"(?:^|_)(?:LED|KEY|BUTTON|BUZZER)\d*(?:_|$)",x.get("label",""),re.I)
            for x in items):
            reasons.append("常用 GPIO 别名与非 GPIO 复用信号重叠，请核对当前用途。")
        if reasons:warn("check_pin_mux",pin,None,None," ".join(reasons))
        # Keep both source and .ioc evidence visible even when one appears many times.
        evidence=[]
        for r in sorted(items,key=lambda r:(r["kind"]!="ioc",r["file"],r["line"])):
            if any((r["kind"],r["file"],r.get("signal"),r.get("label"))==
                   (e["kind"],e["file"],e.get("signal"),e.get("label")) for e in evidence): continue
            evidence.append(r)
            if len(evidence)>=5:break
        rows.append(dict(pin=pin,signals=signals[:6],labels=labels[:6],review=bool(reasons),evidence=evidence))
    rows.sort(key=lambda r:(not r["review"],r["pin"][1],int(r["pin"][2:])))
    peripherals=[]
    for bus,pins in sorted(bybus.items())[:32]:
        flag="BSP_USING_"+bus
        enabled=flags.get(flag)
        if bus.startswith("UART"):
            alt="BSP_USING_USART"+bus[4:]
            if alt in flags and enabled is None:flag,enabled=alt,flags[alt]
        direct=any(_bus(d)[0]==bus for d in registered)
        device_requested=any(_bus(d)[0]==bus for d in declared|selected)
        if config and not direct and device_requested and bus.startswith(("UART","LPUART")) and not enabled:
            warn("console_driver_review",None,None,None,bus+" 作为控制台，但未见 "+flag+" 或同名直接设备注册，请检查驱动。")
        elif config and enabled is False and pins and not direct:
            warn("bus_flag_disabled",None,None,None,bus+" 存在引脚映射，rtconfig.h 中 "+flag+" 显式为 0，请核对是否需要该驱动。")
        peripherals.append(dict(bus=bus,pins=sorted(pins)[:16],bsp_flag=flag,bsp_enabled=enabled,
                                registered_in_source=direct,used_as_console=device_requested))
    if len(bybus)>32 or len(rows)>limit or len(warnings)>18:scan["truncated"]=True
    if scan["skipped"] or scan["truncated"]:notes.append("部分文件或结果按路径、大小、数量限制跳过或截断。")
    return {"ok":True,"project":project,"scope":"static","adapter":profile,"studio_chip":chip,
            "ioc":ioc,"pin_count":len(rows),"pins":rows[:limit],"peripherals":peripherals,
            "console":{"configured":sorted(declared)[:6],"selected":sorted(selected)[:6],"device_evidence":console},
            "warnings":warnings[:18],"review_count":len(warnings),"scan":scan,"notes":notes}
