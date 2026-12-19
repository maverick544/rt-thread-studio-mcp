"""Local RT-Thread API and Studio guide lookup. Parses text only; no compiler, script or browser."""
from __future__ import annotations

import html
from pathlib import Path
import re
import stat

import studio_core as core

SITE = "https://www.rt-thread.io/document/site/"
STUDIO = SITE + "rtthread-studio/"
PROGRAM = SITE + "programming-manual/"
MANUAL = STUDIO + "um/studio-user-manual/"
FAQ = STUDIO + "faq/studio-faq/"
DRIVER = STUDIO + "drivers/drv-list/support-driver-list/"

# Chinese help is a concise workflow index, not a copy of a bundled or online manual.
# Page numbers apply to the 59-page Studio manual shipped in manual.doc_1.0.4.
# (keywords, title, pages, action, reference, related C symbol)
GUIDE = (
    ("安装studio|studio安装|安装软件|安装路径", "安装路径", "1-4",
     "请核对安装路径、项目目录和工具链路径。旧工具对空格及非 ASCII 路径可能有限制，先查看原始构建日志。", MANUAL, ""),
    ("新建|创建工程|创建项目|建工程|bsp|开发板", "选择目标并建工程", "5-9",
     "在新建项目向导中核对芯片、BSP 和内核版本。标准版项目应另查配置和实际参与构建的源码。", MANUAL, ""),
    ("导入|import|现有工程|已有工程|工作区", "导入现有工程", "53-54",
     "在项目资源管理器选择导入已有项目，指向含 .project 的工程根目录。分别核对桌面和后台工作区。", FAQ, ""),
    ("mdk|keil|uvprojx", "导入 MDK 项目", "",
     "先检查目标、分组、共享路径和构建前后命令，再通过 Studio 的 MDK 导入向导建工程。虚拟分组可能指向目录外源文件，启用同步前请先备份双方工程。", MANUAL, ""),
    ("软件包|添加包|包管理|package|依赖|包", "软件包与依赖", "22-25",
     "在 RT-Thread Settings 搜索包、检查依赖和版本，保存后核对下载结果与编译清单。仅有离线索引不代表源码已安装。", MANUAL, ""),
    ("组件|配置树|配置项目|settings|配置|内核配置", "组件设置", "10-11, 23-26",
     "在完整工程中打开 RT-Thread Settings，查看组件依赖和详细配置，保存后重新构建。裁剪工程可能不含配置树。", MANUAL, ""),
    ("kconfig|scons|menuconfig|env|rtconfig.h", "配置来源", "",
     "先确认 Kconfig 与 SConstruct 是否齐全。Env 工程宜从配置源生成 rtconfig.h，直接改自动生成文件可能在下一次保存时丢失。", PROGRAM+"env/env/", ""),
    ("sdk|芯片包|资源包|支持包", "SDK Manager", "46-48",
     "按芯片或开发板核对已安装的 BSP、芯片支持包、内核、编译器和调试器。工程自带版本可与 SDK 目录版本不同。", MANUAL, ""),
    ("编译|构建|build|宏定义|include|头文件|链接脚本|链接器|linker", "构建配置", "30-34",
     "先选中实际配置，在编译器设置检查头文件目录和宏，在链接器设置核对链接脚本。按控制台中最先出现的实际错误定位。", MANUAL, ""),
    ("没有编译|排除|未编译|未参与|exclude", "源文件未参与构建", "51-53",
     "查看当前构建配置下文件和上级目录是否被排除，刷新并检查编译日志中有没有该源文件的编译命令。", FAQ, ""),
    ("导出|hex|bin|固件|镜像", "生成固件", "54-55",
     "在构建后步骤配置转换，或从已核验的同一份 ELF 导出 BIN 和 Intel HEX。仿真示例不能直接用于烧录。", FAQ, ""),
    ("flash|ram|bss|text|静态占用|内存占用|大小分析", "核对占用", "",
     "核对 ELF 装载地址和运行地址。初始化数据通常同时占用 Flash 和 RAM。静态分区不代表线程运行时栈峰值。", FAQ, ""),
    ("下载程序|烧录|调试器|j-link|st-link|stlink|jlink", "选择调试器", "12-14, 35-36, 56-57",
     "检查目标芯片、接口、适配器和固件来源。虚拟板调试与实板下载是不同操作。本查询不会连接硬件。", MANUAL, ""),
    ("断点|单步|breakpoint|调试|debug|反汇编|gdb", "断点与单步", "37-38, 42",
     "先匹配源文件和带调试信息的 ELF。在编辑器行侧栏设置断点，继续运行到断点后看调用栈和变量，必要时再按指令单步。", MANUAL, ""),
    ("寄存器|变量|表达式|内存监视|peripheral|register|memory", "观察寄存器和变量", "38-42",
     "目标暂停后分开检查 CPU 寄存器、Peripherals、内存与变量。先确认该模型实现了目标外设，避免误解未实现寄存器的读数。", MANUAL, ""),
    ("finsh|msh|串口|终端|shell|命令行", "串口终端与 FinSH", "43-45, 56",
     "先核对控制台设备、串口参数和 FinSH 配置，再用当前固件实际支持的只读命令检查线程、设备与队列。", PROGRAM+"finsh/finsh/", "MSH_CMD_EXPORT"),
    ("线程|任务栈|调度|优先级|thread", "线程与栈", "",
     "对照线程入口、优先级和栈大小。动态创建还要检查堆配置及创建结果，运行后再看实际栈使用量。", PROGRAM+"thread/thread/", "rt_thread_create"),
    ("时钟节拍|定时器|定时回调|timer", "时钟与定时器", "",
     "核实 RT_TICK_PER_SECOND、定时参数单位及软硬定时器配置。硬定时器回调在中断上下文，避免执行阻塞调用。", PROGRAM+"timer/timer/", "rt_timer_init"),
    ("信号量|同步|semaphore", "线程同步", "",
     "先查信号量初始化和等待超时，再检查释放路径及等待的线程。中断路径不能阻塞等待。", PROGRAM+"ipc1/ipc1/", "rt_sem_take"),
    ("动态内存|堆内存|malloc|heap", "堆内存", "",
     "先检查堆的配置与初始化，再比较运行期间的使用量和最大值。逐个检查分配失败分支与释放路径。", PROGRAM+"memory/memory/", "rt_malloc"),
    ("消息队列|收发队列|队列|message queue", "消息队列接口", "",
     "检查 RT_USING_MESSAGEQUEUE 和工程内的返回类型。不同版本的接收接口可能按错误码或实际字节数判断结果。", PROGRAM+"ipc2/ipc2/", "rt_mq_recv"),
    ("gpio|pin|引脚|点灯|led", "PIN 设备", "",
     "确认 BSP、PIN 组件和驱动是否齐全，再查实际引脚映射及有效电平。直接读写 GPIO 寄存器的示例不一定有 rt_pin_write。", STUDIO+"drivers/pin/rtthread-studio-pin/", "rt_pin_write"),
    ("uart|adc|pwm|iic|i2c|spi|驱动|外设|设备框架", "外设驱动", "",
     "逐项检查器件支持、BSP 初始化、驱动宏、设备注册及实际引脚。设备框架存在不代表每个驱动已启用。", DRIVER, "rt_device_find"),
    ("cubemx|ioc", "CubeMX 与引脚配置", "",
     "检查工程是否带 .ioc 文件，核对芯片、引脚和时钟。重新生成前备份板级代码，之后检查变更和编译结果。", MANUAL, ""),
    ("搜索|导航|重构|跳转|快捷键", "源码导航", "26-30",
     "用项目搜索定位声明和调用点，结合当前构建配置确认实际使用的头文件。索引结果与编译器输出不一致时先检查包含路径。", MANUAL, ""),
    ("复位透视图|窗口布局|显示视图|视图丢失|透视图|行号", "恢复面板与视图", "15-20, 50-51",
     "通过窗口菜单重新显示缺失视图。布局错乱时可复位当前透视图，行号可以从编辑器边栏设置。", FAQ, ""),
    ("自动初始化|初始化顺序|自动注册|驱动没启动|init_app_export|rti_fn", "自动初始化排查", "",
     "先查 INIT_x_EXPORT 登记宏和链接映射中的 .rti_fn 分级表，再用断点检查是否执行。仿真示例可停在 pf9_setup。", PROGRAM+"basic/basic/", "INIT_APP_EXPORT"),
    ("命令注册|命令没生效|找不到命令|msh_cmd_export|fsymtab", "命令注册排查", "",
     "先检查命令宏、FinSH/MSH 的配置和固件符号表。确认命令已链接后再查询控制台。可执行命令受仿真配置限制。", PROGRAM+"finsh/finsh/", "MSH_CMD_EXPORT"),
    ("异常定位|故障地址|异常地址|hardfault|addr2line|pc|lr", "地址反查源码", "",
     "保留触发问题时的固件摘要和 PC、LR，用相同 ELF 的调试信息定位函数及行号。LR 的含义要结合异常上下文判断。", "https://www.sourceware.org/binutils/docs/binutils/addr2line.html", ""),
    ("波形|波形采集|翻转周期|示波器|trace|采样", "PF9 仿真采样", "",
     "先确认 blink9 的节拍周期，再采集 PF9、内核节拍和队列计数。采样窗口内的电平变化只能估算边沿范围，不能证明实体引脚时序。", PROGRAM+"timer/timer/", ""),
    ("验收|仿真报告|测试报告|仿真|自动测试|qemu", "仿真验收", "",
     "在本机 F407 示例或登记副本上编译、查链接、跑队列和 LED，核对结果是否仍有效。可再采集波形并生成本地报告。", MANUAL, ""),
    ("编译错误|报错|桌面日志|编译失败|旧固件|固件过期", "编译错误定位", "30-34",
     "分别查看后台和桌面的日志，确认工程名及构建配置。先解决第一处有效错误，保存后重建。只有 current_artifact 成立才能沿用后台构建。", FAQ, ""),
    ("撤销|恢复源码|版本回退|回滚|备份|源码历史", "回退源码", "",
     "先保存编辑器，按工程和原路径选历史版本，以当前 SHA-256 预览。确认差异后应用并刷新，重新构建。新建文件没有可恢复的上一个版本。", MANUAL, ""),
    ("utest|单元测试|测试用例", "UTest 前提检查", "",
     "先查 RT_USING_UTEST、用例导出和编译清单。仿真示例的队列与 LED 回归独立运行，不能据此推定 UTest 已启用。", PROGRAM+"utest/utest/", "RT_USING_UTEST"),

)

_IDENT = re.compile(r"[A-Za-z_]\w{0,89}", re.ASCII)
_RT_SYMBOL = re.compile(r"(?<![A-Za-z0-9_])(?:rt|rtd|msh|finsh|bsp|init|pkg|arch|drv|pin|gpio|get)_[a-z0-9_]{1,84}(?![A-Za-z0-9_])", re.I|re.ASCII)
_SENSITIVE = re.compile(r"(?:^|_)(?:SECRET|PASSWORD|PASSWD|PWD|TOKEN|ACCESSKEY|KEY|CREDENTIALS?|PSK|SSID|WIFI_KEY|PRIVATE|AUTH|CERT|CLIENT_ID|USERNAME|APIKEY)(?:_|$)",re.I)
_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*",re.S)
_DOC_ROW = re.compile(r'<tr class="memitem:([a-zA-Z0-9]+)">.*?<td class="memItemRight"[^>]*>\s*(?:<a\b[^>]*>)?([A-Za-z_][a-zA-Z0-9_]*)')
_TAG = re.compile(r"<[^>]{0,700}>")
_MAX = 256 * 1024

def _safe(root,rel,folder=False):
    """Require every component below a trusted root to be an ordinary non-linked item."""
    rel=Path(rel)
    if not rel.parts or rel.is_absolute() or rel.drive or ".." in rel.parts: return None
    here=root
    try:
        for component in rel.parts:
            if ":" in component: return None
            here=here/component
            st=here.stat(follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return None
        if folder: return here if stat.S_ISDIR(st.st_mode) else None
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>_MAX: return None
        return here
    except OSError: return None

def _text(root,rel):
    file=_safe(root,rel)
    if file is None: return ""
    try:
        with file.open("rb") as stream: data=stream.read(_MAX+1)
        return data.decode("utf-8-sig",errors="replace") if len(data)<=_MAX and b"\0" not in data else ""
    except OSError: return ""

def _manual(root, pattern):
    folder=_safe(root,"plugins",True)
    if not folder:return []
    return [p for p in sorted(folder.glob(pattern),reverse=True) if _safe(root,p.relative_to(root),True)]

def _kernel_version(text):
    values=dict(re.findall(r"(?m)^\s*#\s*define\s+(RT_VERSION_MAJOR|RT_VERSION_MINOR|RT_VERSION_PATCH|RT_VERSION|RT_SUBVERSION|RT_REVISION)\s+(\d+)[uUlL]*\b",text))
    for keys in (("RT_VERSION_MAJOR","RT_VERSION_MINOR","RT_VERSION_PATCH"),("RT_VERSION","RT_SUBVERSION","RT_REVISION")):
        if all(k in values for k in keys): return ".".join(values[k] for k in keys)
    return None

def _header_names(root,sdk=False):
    # Use RT-Thread public headers and board configuration. No user settings or arbitrary files.
    if not sdk:yield "rtconfig.h"
    for rel in ("rt-thread/include","rt-thread/components/drivers/include",
                "rt-thread/components/drivers/include/drivers","rt-thread/components/finsh","board"):
        if sdk:
            if rel=="board":continue
            rel=rel.removeprefix("rt-thread/")
        directory=_safe(root,rel,True)
        if not directory: continue
        paths=(x for x in directory.glob("*.h") if re.fullmatch(r"[\w-]{1,100}\.h",x.name,re.ASCII))
        for path in sorted(paths,key=lambda x: (x.name!="rtthread.h",x.name))[:128]:
            yield path.relative_to(root).as_posix()

def _desired(name,target):
    return name.casefold().startswith(target.casefold()) and not _SENSITIVE.search(name)

def _matches(root,target,version,sdk=False):
    config=_text(root,"rtconfig.h")
    defined=set(re.findall(r"(?m)^\s*#\s*define\s+([A-Za-z0-9_]+)",config))
    exact=[]
    partial=[]
    header_count=0
    for path in _header_names(root,sdk):
        raw=_text(root,path)
        if not raw: continue
        header_count+=1
        if target.lower() not in raw.lower(): continue
        text=_COMMENT.sub(lambda m:"\n"*m[0].count("\n")+" ",raw)
        guards=[]
        lines=text.splitlines()
        for i,line in enumerate(lines):
            pp=re.match(r"^\s*#\s*(if|ifdef|ifndef|else|elif|endif)\b(.*)",line)
            if pp:
                op,arg=pp[1],pp[2].strip()
                if op in ("else","elif","endif"):
                    if guards:
                        if op=="endif":guards.pop()
                        elif op=="else" and guards[-1]:
                            key,need=guards[-1]
                            guards[-1]=(key,not need)
                        else: guards[-1]=None
                else:
                    m=re.fullmatch(r"(RT_USING_[A-Za-z0-9_]+|BSP_USING_[A-Za-z0-9_]+|FINSH_USING_[A-Za-z0-9_]+)",arg)
                    guards.append((arg,op=="ifdef") if op in ("ifdef","ifndef") and m else None)
                continue
            if target.lower() not in line.lower(): continue
            macro=re.match(r"^\s*#\s*define\s+([A-Za-z_]\w*)(\([\w, .]*\))?(.*)",line, re.ASCII)
            if macro:
                name=macro[1]
                if not _desired(name,target):continue
                literal=macro[3].strip()
                # No string values, credentials, comments or arbitrary macro bodies.
                allow=re.fullmatch(r"(?:[-+]?(?:0[xX][a-fA-F0-9]+|\d+)[uUlL]*|GET_PIN\(\s*[A-K],\s*\d{1,2}\))",literal)
                sig=("#define "+name+(macro[2] or "")+(" "+literal if allow else "")).strip()
                kind="macro"
            else:
                decl=re.match(r"^\s*((?:[A-Za-z_]\w*\s+){1,6}\**\s*)([A-Za-z_]\w*)\s*\(",line,re.ASCII)
                if not decl or not _desired(decl[2],target):continue
                if decl[1].strip().split()[0] in ("return","if","while","else","for","switch","typedef"):continue
                name=decl[2]
                buf=" ".join(lines[i:i+18])[:1000]
                m=re.match(r"([\w\s*(),.\[\]]+?\))\s*(?:;|\{)",buf,re.ASCII)
                if not m:continue
                sig=" ".join(m[1].split())+";"
                kind="prototype"
            if len(sig)>330 or _SENSITIVE.search(name):continue
            row={"source":"project","path":path,"line":i+1,"symbol":name,"kind":kind,"signature":sig,"version":version}
            flags=[{"name":g[0],"requires_defined":g[1],"defined_in_rtconfig_h":g[0] in defined} for g in guards if g]
            if flags and not sdk:row["guards"]=flags[:5]
            bucket=exact if name.casefold()==target.casefold() else partial
            if len(bucket)<24:bucket.append(row)
    return exact,partial,header_count

def _installed_source(target):
    """Fallback to the latest numerically named installed source pack, never to Nano or Smart."""
    rel="repo/Extract/RT-Thread_Source_Code/RT-Thread"
    folder=_safe(core.IDE,rel,True)
    if folder is None:return []
    versions=[d for d in folder.iterdir() if re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}",d.name)]
    for path in sorted(versions,key=lambda d:tuple(int(x) for x in d.name.split(".")),reverse=True)[:1]:
        if not _safe(core.IDE,path.relative_to(core.IDE),True):continue
        version=_kernel_version(_text(path,"include/rtdef.h"))
        if version!=path.name:continue
        rows,_,_=_matches(path,target,version,sdk=True)
        for row in rows:
            row["source"]="studio_sdk"
            row["path"]=(path/row["path"]).relative_to(core.IDE).as_posix()
        return rows[:2]
    return []

def _offline(target):
    rows=[]
    for plugin in _manual(core.IDE,"org.rt-thread.studio.offline.rtosapi.doc_*")[:1]:
        for location,language in (("rtosapi/documentation/html","en"),("rtosapi/html","zh")):
            folder=_safe(plugin,location,True)
            if not folder:continue
            index=_text(plugin,location+"/index.html")
            m=re.search(r'<span id="projectnumber">\s*([\w. -]{1,32})\s*</span>',index)
            version=m[1] if m else None
            for file in sorted(folder.glob("group*.html"))[:300]:
                if not re.fullmatch(r"group[\w-]*\.html",file.name,re.ASCII): continue
                body=_text(plugin,file.relative_to(plugin))
                if target.casefold() not in body.casefold():continue
                for n,line in enumerate(body.splitlines(),1):
                    if len(line)>5500 or target.casefold() not in line.casefold():continue
                    match=_DOC_ROW.match(line)
                    if not match or match[2].casefold()!=target.casefold(): continue
                    sig=" ".join(html.unescape(_TAG.sub(" ",line)).split())
                    if len(sig)>330 or any(c in sig for c in ('"',"'","<",">","=")):continue
                    if not re.search(r"\b"+re.escape(match[2])+r"\s*\(",sig): continue
                    rows.append({"source":"studio_offline","version":version,"language":language,
                                 "path":file.relative_to(core.IDE).as_posix(),"line":n,"anchor":match[1],
                                 "symbol":match[2],"kind":"manual","signature":sig.rstrip(";")+";"})
                    break
                if rows and rows[-1]["language"]==language:break
    return rows

RECOMMENDED_TOOLS = {
  "安装路径": ["studio_status"],
  "选择目标并建工程": ["studio_sdk", "studio_create_project"],
  "导入现有工程": ["studio_projects", "studio_import", "studio_open"],
  "导入 MDK 项目": ["studio_mdk_check"],
  "软件包与依赖": ["studio_packages", "studio_inspect_project"],
  "组件设置": ["studio_inspect_project", "studio_configure"],
  "配置来源": ["studio_inspect_project"],
  "SDK Manager": ["studio_sdk"],
  "构建配置": ["studio_inspect_project", "studio_build", "studio_diagnostics"],
  "源文件未参与构建": ["studio_audit", "studio_find_source"],
  "生成固件": ["studio_firmware"],
  "核对占用": ["studio_firmware", "studio_console"],
  "选择调试器": ["studio_sdk"],
  "断点与单步": ["studio_debug_snapshot", "studio_addr2line"],
  "观察寄存器和变量": ["studio_debug_snapshot"],
  "串口终端与 FinSH": ["studio_console"],
  "线程与栈": ["studio_console", "studio_configure"],
  "时钟与定时器": ["studio_console", "studio_trace"],
  "线程同步": ["studio_console"],
  "堆内存": ["studio_console", "studio_firmware"],
  "消息队列接口": ["studio_test_queue", "studio_console"],
  "PIN 设备": ["studio_pinout", "studio_test_led", "studio_panel"],
  "外设驱动": ["studio_pinout", "studio_sdk", "studio_inspect_project"],
  "CubeMX 与引脚配置": ["studio_pinout"],
  "源码导航": ["studio_find_source", "studio_read_source"],
  "恢复面板与视图": ["studio_open"],
  "自动初始化排查": ["studio_startup", "studio_debug_snapshot"],
  "命令注册排查": ["studio_startup", "studio_console"],
  "地址反查源码": ["studio_addr2line", "studio_debug_snapshot"],
  "PF9 仿真采样": ["studio_trace", "studio_report"],
  "仿真验收": ["studio_verify", "studio_results", "studio_report"],
  "编译错误定位": ["studio_diagnostics", "studio_audit"],
  "回退源码": ["studio_history", "studio_restore_source"],
  "UTest 前提检查": ["studio_inspect_project", "studio_find_source"]
}

def _guide(query):
    clean=query.casefold().replace(" ","")
    ranked=[]
    for terms,title,pages,tip,url,related in GUIDE:
        score=0
        for key in terms.split("|"):
            key=key.replace(" ","")
            if clean==key:score=1000;break
            if key=="thread" and "rt-thread" in clean:continue
            if key.isascii():
                if not re.search(r"(?<![a-z0-9_])"+re.escape(key)+r"(?![a-z0-9_])",query.casefold()):continue
            elif len(key)<2 or key not in clean:continue
            score=max(score,len(key))
        if score:
            item={"source":"studio_guide","title":title,"action":tip,"url":url}
            item["tools"]=RECOMMENDED_TOOLS[title]
            if pages:item["pages"]=pages
            if related:item["related_symbol"]=related
            ranked.append((score,item))
    ranked.sort(key=lambda x:-x[0])
    return [i[1] for i in ranked[:3]]

def _return(row):
    if row["kind"]=="macro":return None
    return row["signature"].split(row["symbol"],1)[0].strip()

def lookup(query:str,project:str=core.DEMO,limit:int=6):
    """Look up an RT-Thread C identifier or a Studio task. A textual declaration does not prove linkage."""
    if not isinstance(query,str) or not 1<=len(query.strip())<=96 or not re.fullmatch(r"[\w \-+().?？、，,]{1,98}",query):
        raise ValueError("请输入 1 到 96 个字符的接口名或 Studio 操作关键词，无需路径或命令。")
    if isinstance(limit,bool) or not isinstance(limit,int) or not 1<=limit<=12:raise ValueError("limit 必须为 1 到 12。")
    if not isinstance(project,str) or not core.SAFE_NAME.fullmatch(project) or not _safe(core.PROJECTS,project,True):
        raise ValueError("请指定 Projects 下已有的本地工程名。")
    root=Path(core.project_info(project)["path"])
    if root!=core.PROJECTS/project:raise ValueError("工程目录必须是本地普通目录。")
    query=query.strip()
    symbol=_RT_SYMBOL.search(query)
    guide=_guide(query)
    if symbol:target=symbol[0]
    elif guide:target=guide[0].get("related_symbol","")
    else:target=query.removesuffix("()").strip() if _IDENT.fullmatch(query.removesuffix("()").strip()) else ""
    if target and _SENSITIVE.search(target):raise ValueError("该查询超出了接口检索范围。")
    if len(target)<3:target=""
    version=_kernel_version(_text(root,"rt-thread/include/rtdef.h"))
    notes=[]
    exact,partial,count=_matches(root,target,version) if target else ([],[],0)
    docs=_offline(target) if target else []
    sdk=_installed_source(target) if target and not exact and not partial else []
    if sdk:
        notes.append("studio_sdk 仅为本机已安装的另一份 RT-Thread 源码，未据此判定工程已启用该功能。")
    if target:
        if not exact and partial:notes.append("没有同名声明。列出公开头文件中相同前缀的其他符号。")
        elif not exact:notes.append("未在已检查的工程公开头文件中找到同名声明或宏。不能据离线文档推定项目支持该接口。")
        elif all(r["symbol"]!=target for r in exact):notes.append("符号大小写不同。C 代码请按工程中的实际拼写使用。")
        if docs and (not version or any(r["version"]!=version for r in docs)):
            notes.append("离线手册版本与工程版本不一致或未知。请以当前工程的声明和实现为准。")
        if exact:
            ret=_return(exact[0])
            if ret and any(_return(d) and _return(d)!=ret for d in docs):
                notes.append("工程声明和旧版文档的返回类型不同。请先检查当前版本的返回值约定。")
        notes.append("仅静态检索工程公开头文件与 rtconfig.h。未求值全部条件编译表达式，也未验证符号已链接。")
    elif not guide:notes.append("没有匹配项。可尝试 rt_mq_recv、RT_USING_MESSAGEQUEUE、断点、软件包、SDK 或 FinSH。")
    if symbol and exact: rows=exact+docs+guide
    elif symbol: rows=docs+sdk+partial+guide
    else: rows=guide+exact+docs+sdk+([] if exact or docs else partial)
    result={"ok":True,"project":project,"project_version":version,"symbol":target or None,
            "project_declaration_found":bool(exact) if target else None,"headers_checked":count,
            "hits":rows[:limit],"more":len(rows)>limit,"notes":notes}
    if any(r.get("pages") for r in result["hits"]):
        path="plugins/org.rt-thread.studio.manual.doc_1.0.4/manual/RT-Thread_Studio用户手册.pdf"
        folder=_safe(core.IDE,Path(path).parent,True)
        f=core.IDE/path
        if folder and f.is_file() and not f.is_symlink() and not f.is_junction():
            result["studio_manual"]={"path":path,"edition":"2020-01-15","pages":59,
              "notice":"页码对应随附的旧版中文手册，Studio 2.3.1 的菜单和支持范围可能有变化。"}
        else:
            for r in result["hits"]:r.pop("pages",None)
    return result
