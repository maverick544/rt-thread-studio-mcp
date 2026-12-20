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
_IOC = re.compile(r"(?i)^(P[A-K]\d{1,2}[^.=]{0,80}|OSC_(?:IN|OUT))\.(Signal|GPIO_Label)$")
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
    signal=signal.upper()
    bus,role=_bus(signal)
    if bus:
        directed = (role in {"TX","RX","SCL","SDA","SCK","MISO","MOSI","NSS","CTS","RTS"}
                    or (bus.startswith("TIM") and re.fullmatch(r"CH[1-9]\d?N?", role))
                    or (bus.startswith("ADC") and re.fullmatch(r"IN[0-9]{1,2}", role)))
        return bus+"_"+role if directed else bus
    if signal.startswith("GPIO_") or signal=="LED":return "GPIO"
    for side in ("IN","OUT"):
        if signal in {"HSE_"+side,"RCC_OSC_"+side,"RCC_HSE_"+side}:return "HSE_"+side
        if signal in {"LSE_"+side,"RCC_OSC32_"+side,"RCC_LSE_"+side}:return "LSE_"+side
    return signal


def _pin_signal(label):
    if _bus(label)[0]:return _pin_role(label)
    key=label.upper().removesuffix("_PIN")
    if key in ("HSE_IN","HSE_OUT","LSE_IN","LSE_OUT"):return key
    if re.search(r"(?:^|_)(?:LED|KEY|BUTTON|BUZZER)\d*(?:_|$)",key):return "GPIO"
    return ""


def _registration(project,root,add,warn):
    """Only trust a board profile after revalidating the registered project and critical files."""
    import studio_board
    record=core.HERE/"state"/"board-projects"/(project+".json")
    if not record.is_file():
        if (root/"board"/"profile.json").is_file():
            warn("profile_unregistered",None,None,None,"发现未登记的 board/profile.json，未采用其中的接线。")
        return None,[]
    try:
        board=studio_board.identify(project)
    except (OSError,ValueError,KeyError,TypeError):
        warn("profile_mismatch",None,None,None,"实板登记与当前工程不一致，未采用板级配置。请先核对关键文件。")
        return None,[]
    fields=("chip","board","profile","settings","clock","memory","pins","adc_channel","pwm","console")
    profile={key:board[key] for key in fields}
    profile["verified"]=True
    for pin,role in profile["pins"].items():
        signal=role+str(board["adc_channel"]) if role=="ADC1_IN" else role
        add(pin,"board_profile","board/profile.json",0,signal=signal)
    reserved=studio_board.RESERVED.copy()
    special={}
    if profile["chip"].startswith("STM32F103"):
        reserved.difference_update({"PH0","PH1"})
        reserved.update({"OSC_IN","OSC_OUT"})
        if profile["chip"].startswith("STM32F103ZE"):reserved.update({"PD0","PD1"})
        special["PC13"]="模板仅支持有限流的低有效 LED，需复核负载"
    reasons={"PA11":"USB","PA12":"USB","PB2":"启动配置","PC13":"备份域与驱动限制",
             "PC14":"低速晶振","PC15":"低速晶振","PD0":"晶振复用","PD1":"晶振复用",
             "PH0":"高速晶振","PH1":"高速晶振","OSC_IN":"高速晶振","OSC_OUT":"高速晶振"}
    reasons.update(special)
    entries=[dict(pin=pin,reason=reasons.get(pin,"调试接口"),role=profile["pins"].get(pin))
             for pin in sorted(reserved)]
    return profile,entries


def _allowed_reserved(pin,role):
    """A declared use of a reserved terminal must agree with that particular reservation."""
    if pin in ("PA11","PA12"):return role.startswith("USB")
    if pin in ("PA13","PA14","PA15","PB3","PB4"):return role.startswith(("SYS_J","SYS_SW","SYS_TRACE"))
    if pin=="PB2":return role.startswith(("BOOT","SYS_BOOT"))
    oscillator={"PH0":"HSE_IN","PH1":"HSE_OUT","PD0":"HSE_IN","PD1":"HSE_OUT",
                "OSC_IN":"HSE_IN","OSC_OUT":"HSE_OUT","PC14":"LSE_IN","PC15":"LSE_OUT"}
    return role==oscillator.get(pin)


def _role_locations(data):
    """Check remaps both ways. Generic GPIO labels and undirected bus names are not unique."""
    locations=defaultdict(set)
    for pin,items in data.items():
        for item in items:
            role=_pin_role(item.get("signal",""))
            bus,direction=_bus(role)
            if bus and direction and bus.startswith(("UART","LPUART","TIM","ADC","SPI","I2C")):
                locations[role].add(pin)
    return locations


def _collect_ioc(file,txt,add,warn):
    row={"file":file}
    signals={}
    pwm=set()
    for n,line in enumerate(txt.splitlines(),1):
        if len(line)>512 or "=" not in line: continue
        k,v=(s.strip() for s in line.split("=",1))
        if k in ("Mcu.CPN","Mcu.Name","Mcu.UserName") and re.fullmatch(r"STM32[A-Za-z0-9()_ /+.\-]{3,36}",v):
            row[k[4:]]=v
        if k=="Mcu.Package" and re.fullmatch(r"(?:[A-Z]{2,12})[0-9]{1,4}[A-Z0-9_-]{0,9}",v):row["package"]=v
        timer=re.fullmatch(r"(TIM[1-9]\d?)\.Channel-PWM Generation\d+ CH([1-9]\d?)",k)
        if timer and v=="TIM_CHANNEL_"+timer[2]:
            pwm.add(timer[1]+"_CH"+timer[2])
        key=_IOC.fullmatch(k)
        if not key:continue
        match=_PIN.match(key[1])
        pin=_pin(match[1],match[2]) if match else key[1].upper()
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
    if pwm:row["pwm_channels"]=sorted(pwm)[:32]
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
            add(pin,"GET_PIN",file,n,label=label,signal=_pin_signal(label))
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
                add(pin,"HAL_pair",file,n,label=label,signal=_pin_signal(label),port_line=linked[1])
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

    registration,reserved=_registration(project,root,add,warn)
    reservations={r["pin"]:r for r in reserved}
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
    if registration:
        notes.append("板级登记与关键文件已核对。保留项说明模板的使用限制，未列出的引脚不能据此判为空闲。")
        base_id=registration["chip"].removesuffix("T6")
        if chip and chip.upper().removesuffix("T6")!=base_id:
            warn("chip_mismatch",None,".settings/projcfg.ini",0,"Studio 目标与登记芯片不一致。")
        for row in ioc:
            part=row.get("CPN","").upper()
            if part and not part.startswith(base_id):
                warn("chip_mismatch",None,row["file"],0,"CubeMX 的芯片订货号与登记板型不同，请核对工程来源。")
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
    oscillators=[]
    locations=_role_locations(data)
    pwm={role for item in ioc for role in item.get("pwm_channels",[])}
    if registration and registration["pwm"]:pwm.add("TIM3_CH1")
    conflicts=[]
    for pin,items in data.items():
        signals=sorted({x["signal"] for x in items if x.get("signal")})
        labels=sorted({x["label"] for x in items if x.get("label")})
        roles={_pin_role(r["signal"]) for r in items if r.get("signal")}
        mux={r["signal"] for r in items if r["kind"]=="ioc"}
        board_role=registration["pins"].get(pin) if registration else None
        for signal in signals:
            bus=_bus(signal)[0]
            if bus:bybus[bus].add(pin)
        # E.g. an undirected HAL USART1 alternate does not contradict USART1_TX.
        keep={r for r in roles if not any(other.startswith(r+"_") for other in roles)}
        reasons=[]
        if len({_pin_role(m) if not m.startswith("GPIO_") else m for m in mux})>1:
            reasons.append("同一引脚有多条不同的 CubeMX 信号声明。")
        elif len(keep)>1:reasons.append("登记、源码或复用信号存在不同用途，需确认有效配置。")
        output=board_role=="LED" or any(re.search(r"(?:^|_)(?:LED|BUZZER)\d*(?:_|$)",s,re.I) for s in labels)
        button=any(re.search(r"(?:^|_)(?:KEY|BUTTON)\d*(?:_|$)",s,re.I) for s in labels)
        if ((output and (button or any(m.upper().startswith(("GPIO_INPUT","GPIO_ANALOG","GPIO_EXTI")) for m in mux)))
                or (button and any(m.upper().startswith("GPIO_OUTPUT") for m in mux))):
            reasons.append("常用 GPIO 输入与输出用途不一致，请核对按键、指示灯和工作模式。")
        for name in labels:
            if re.search(r"(?:^|_)PWM\d*(?:_|$)",name,re.I) and _pin_role(name) in locations:
                pwm.add(_pin_role(name))
        for role in sorted(keep):
            other=locations.get(role,set())-{pin}
            if other:
                reasons.append(role+" 同时映射到 "+"、".join(sorted(other)[:4])+"，请核对重映射和有效配置。")
        if pin in reservations and not board_role and not all(
                _allowed_reserved(pin,r) for r in keep or {""}):
            reasons.append("此引脚在当前模板中受限，请核对"+reservations[pin]["reason"]+"用途。")
        if reasons:
            warn("check_pin_mux",pin,None,None," ".join(reasons))
            conflicts.append(dict(pin=pin,reasons=reasons))
        # Keep both source and .ioc evidence visible even when one appears many times.
        evidence=[]
        for r in sorted(items,key=lambda r:(r["kind"] not in ("ioc","board_profile"),r["file"],r["line"])):
            if any((r["kind"],r["file"],r.get("signal"),r.get("label"))==
                   (e["kind"],e["file"],e.get("signal"),e.get("label")) for e in evidence): continue
            evidence.append(r)
            if len(evidence)>=5:break
        clocks=sorted(role for role in keep if role.startswith(("HSE_","LSE_")))
        if clocks or pin.startswith("OSC_"):
            oscillators.append(dict(pin=pin,roles=clocks,review=bool(reasons),evidence=evidence))
        if pin.startswith("OSC_"):continue  # F103 dedicated terminals are not GPIO ports.
        usage=("oscillator" if clocks else "gpio" if "GPIO" in keep else
               "peripheral" if any(_bus(r)[0] for r in keep) else "other")
        rows.append(dict(pin=pin,signals=signals[:6],labels=labels[:6],review=bool(reasons),
                         board_role=board_role,usage=usage,evidence=evidence))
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
        channels=sorted(r for r in locations if _bus(r)[0]==bus)
        peripherals.append(dict(bus=bus,pins=sorted(pins)[:16],channels=channels[:16],
                                pwm_channels=sorted(pwm.intersection(channels))[:16],bsp_flag=flag,bsp_enabled=enabled,
                                registered_in_source=direct,used_as_console=device_requested))
        if len(channels)>16 or len(pins)>16:scan["truncated"]=True
    if len(bybus)>32 or len(rows)>limit or len(warnings)>18 or len(conflicts)>32 or len(oscillators)>16:scan["truncated"]=True
    if scan["skipped"] or scan["truncated"]:notes.append("部分文件或结果按路径、大小、数量限制跳过或截断。")
    return {"ok":True,"project":project,"scope":"static","adapter":profile,"studio_chip":chip,
            "profile":registration,"reserved":reserved,"oscillators":oscillators[:16],
            "conflicts":conflicts[:32],"conflict_count":len(conflicts),
            "ioc":ioc,"pin_count":len(rows),"pins":rows[:limit],"peripherals":peripherals,
            "console":{"configured":sorted(declared)[:6],"selected":sorted(selected)[:6],"device_evidence":console},
            "warnings":warnings[:18],"review_count":len(warnings),"scan":scan,"notes":notes}
