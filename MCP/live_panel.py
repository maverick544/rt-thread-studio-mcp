"""A local, live view of QEMU. No demo values are synthesized by the GUI."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import json, time, threading, queue, re, traceback, os
import subprocess as sp
import tkinter as tk
import studio_core as core
import gpio_sample
from studio_panel_trace import Timeline, digest
from virtual_board import Board, ODR, MODER, FAULT
import panel_api as ipc

from virtual_board import symbols

def worker(key, project, inbox, output, done):
    base={"session":key,"session_id":key,"running":False,"pid":os.getpid(),"project":project}
    board=None
    try:
        elf,meta=core.checked_demo(project)
        tools=core.tool_paths()
        src=tools["gcc"]
        addresses=symbols(src.with_name("arm-none-eabi-nm.exe"),elf)
        base.update(elf_sha256=meta["elf_hashes"]["rtthread.elf"],build_time=meta["timestamp"],
                    input_sha256=meta["input_hash"])
        with core.prepared_image(elf,src.with_name("arm-none-eabi-objcopy.exe")) as (binary,ident):
            if ident["sha256"]!=base["elf_sha256"]: raise RuntimeError("Image changed while preparing the board")
            base["image_sha256"]=ident["raw_sha256"]
            board=Board(tools["qemu"],binary)
            board.ready()
            if (project+" | STM32F407 | simulation only") not in board.data or "5.2.1 build" not in board.data:
                raise RuntimeError("Unexpected firmware boot message")
        # QEMU has loaded the kernel. Release the temporary image before entering the UI loop.
        ack=None
        timeline=Timeline()
        echo=board.command("status")
        stamp=time.strftime("%H:%M:%S")
        last_push=0
        while not done.is_set():
            request=ipc.load(ipc.REQUEST)
            action=None
            event=None
            origin="gui"
            if (request.get("session")==key and request.get("id")!=ack and
                request.get("expires",0)>time.time() and request.get("action") in ("on","off","auto","capture","close")):
                action=request["action"]
                ack=request["id"]
                origin="mcp"
            else:
                try: action=inbox.get_nowait()
                except queue.Empty: pass
            if action=="close":
                done.set()
                break
            if action in ("on","off","auto"):
                if output.qsize()<8: output.put({"sending":action})
                event=timeline.issue(action,origin)
                echo=board.command(action)
                timeline.reply(event,echo)
                stamp=time.strftime("%H:%M:%S")
            values,_=gpio_sample.read_stable(board.read_word_values,addresses,ODR,MODER)
            if FAULT.search(board.data): raise RuntimeError("Fault reported by simulated firmware")
            regs={name:values[addr] for name,addr in addresses.items()}
            pin=(values[ODR]>>9)&1
            mode=(values[MODER]>>18)&3
            if mode!=1 or regs["automatic"] not in (0,1): raise RuntimeError("Invalid GPIOF or mode response")
            row=dict(base, running=True, ack=ack, sample_time=time.time(), tick=regs["rt_tick"],
                     command=echo, command_time=stamp, GPIOF_ODR=f"0x{values[ODR]:08x}",
                     GPIOF_MODER=f"0x{values[MODER]:08x}",led="OFF" if pin else "ON",
                     odr=pin, mode=mode, auto=regs["automatic"], flips=regs["transitions"],
                     sent=regs["sent"], received=regs["received"], gaps=regs["gaps"], errors=regs["failures"])
            timeline.append(row,event)
            if action=="capture":
                packet=timeline.packet(row)
                ipc.publish(ipc.CAPTURE,packet)
                base["capture_sha256"]=row["capture_sha256"]=digest(packet)
            if output.qsize()<8: output.put(row)
            if action or time.monotonic()-last_push>.45:
                ipc.publish(ipc.STATUS,row)
                last_push=time.monotonic()
            done.wait(.080)
    except Exception as error:
        traceback.print_exc()
        base["error"]=str(error)[:220]
        output.put({"error":base["error"]})
    finally:
        if board: board.close()
        ipc.publish(ipc.STATUS,dict(base,running=False,sample_time=time.time()))
        done.set()

BG="#0e151e"
CARD="#172434"
LINE="#2b3b50"
FG="#f3f7fc"
SUB="#a8bbd2"
CYAN="#59e1c4"
BLUE="#71bbff"
MUTED="#23364b"

class Panel:
    def __init__(self,key,project):
        self.inbox=queue.Queue(maxsize=1)
        self.events=queue.Queue()
        self.done=threading.Event()
        self.window=tk.Tk()
        win=self.window
        win.title(project+"  ·  STM32F407 仿真")
        width,height=490,564
        sw,sh=win.winfo_screenwidth(),win.winfo_screenheight()
        win.geometry(f"{width}x{height}+{max(0,sw-width-45)}+{max(12,min(113,sh-height-72))}")
        win.resizable(False,False)
        win.configure(bg=BG)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self.c=tk.Canvas(win,bg=BG,width=width,height=height,highlightthickness=0)
        self.c.pack()
        c=self.c
        def label(x,y,s,size=15,color=FG,bold=False,mono=False,anchor="w"):
            return c.create_text(x,y,text=s,fill=color,anchor=anchor,
                    font=("Consolas" if mono else "Microsoft YaHei UI",-size,"bold" if bold else "normal"))
        self.label=label
        self.indicator=c.create_oval(22,23,30,31,fill=SUB,outline="")
        self.status=label(39,27,"正在启动虚拟板",13,SUB,True)
        label(468,27,"RT-Thread 5.2.1  /  QEMU",13,SUB,False,True,"e")
        label(21,62,"STM32F407",25,FG,True,True)
        label(468,62,project if len(project)<28 else project[:24]+"…",16,BLUE,True,True,"e")
        c.create_rectangle(20,90,470,236,fill=CARD,outline=LINE)
        self.halo=c.create_oval(40,111,114,185,fill=MUTED,outline="")
        self.bulb=c.create_oval(51,122,103,174,fill=BG,outline=SUB,width=2)
        self.pin=label(77,207,"PF9",15,FG,True,True,"center")
        self.light=label(136,124,"等待读取 GPIOF",19,FG,True)
        self.mode=label(136,155,"正在加载固件",14,SUB)
        self.word=label(136,184,"GPIOF_ODR  —",15,BLUE,False,True)
        self.pulses=label(136,210,"定时翻转  —",14,SUB)
        self.buttons={}
        for j,(a,name) in enumerate((("on","点亮"),("off","熄灭"),("auto","自动闪烁"))):
            button=tk.Button(win,text=name,command=lambda s=a:self.send(s),bg=MUTED,fg=FG,
                             activebackground=CYAN,activeforeground=BG,relief="flat",borderwidth=0,
                             font=("Microsoft YaHei UI",-15,"bold"),cursor="hand2",state="disabled",
                             highlightthickness=0,disabledforeground=SUB)
            self.buttons[a]=button
            c.create_window(20+j*153,249,width=144,height=40,anchor="nw",window=button)
        label(21,323,"消息队列",16,FG,True)
        label(467,323,"stamp  →  samples  →  main",14,SUB,False,True,"e")
        c.create_rectangle(20,344,470,424,fill=CARD,outline=LINE)
        self.counters={}
        for i,(name,title) in enumerate((("sent","已发送"),("received","已接收"),("gaps","序号异常"),("errors","收发错误"))):
            x=76+i*112
            if i: c.create_line(x-56,359,x-56,409,fill=LINE)
            label(x,363,title,13,SUB,False,False,"center")
            self.counters[name]=label(x,396,"—",23,FG,True,True,"center")
        label(21,454,"上次 FinSH 回读",14,FG,True)
        self.clock=label(467,454,"",13,SUB,False,True,"e")
        self.echo=label(21,485,"等待串口返回…",14,CYAN,False,True)
        c.create_line(20,512,470,512,fill=LINE)
        self.image=label(21,539,"",13,SUB,False,True)
        label(468,539,"仅仿真  ·  关闭本窗口即停止",12,SUB,False,False,"e")
        self.thread=threading.Thread(target=worker,args=(key,project,self.inbox,self.events,self.done))
        self.thread.start()
        self.error=False
        self.sent=False
        self.last_sample=None
        win.after(70,self.update)
        win.mainloop()
        self.done.set()
        self.thread.join()

    def send(self,action):
        if self.sent or self.done.is_set(): return
        self.sent=True
        for b in self.buttons.values(): b.config(state="disabled")
        self.inbox.put_nowait(action)

    def close(self):
        self.done.set()
        self.window.destroy()

    def update(self):
        while not self.events.empty():
            row=self.events.get_nowait()
            c=self.c
            if "error" in row:
                self.error=True
                c.itemconfig(self.status,text="仿真已停止",fill="#ff9e8c")
                c.itemconfig(self.indicator,fill="#ff9e8c")
                c.itemconfig(self.echo,text=row["error"][:50],fill="#ff9e8c")
                for b in self.buttons.values(): b.config(state="disabled")
                self.window.after(4800,self.close)
                continue
            if "sending" in row:
                c.itemconfig(self.echo,text="msh > led "+row["sending"]+"  …")
                for b in self.buttons.values(): b.config(state="disabled")
                continue
            self.last_sample=time.monotonic()
            self.sent=False
            on=row["odr"]==0
            auto=row["auto"]==1
            c.itemconfig(self.indicator,fill=CYAN)
            c.itemconfig(self.status,text="仿真运行中",fill=CYAN)
            c.itemconfig(self.halo,fill="#125344" if on else MUTED)
            c.itemconfig(self.bulb,fill="#69f3ae" if on else BG,outline="#aafbd5" if on else "#687d96")
            c.itemconfig(self.light,text="LED  已点亮" if on else "LED  已熄灭",fill=CYAN if on else FG)
            c.itemconfig(self.mode,text=("自动闪烁" if auto else "手动控制")+"   /   "+("低电平" if on else "高电平"))
            c.itemconfig(self.word,text=f"GPIOF_ODR   {row['GPIOF_ODR']}    PF9 = {row['odr']}")
            c.itemconfig(self.pulses,text=f"定时翻转  {row['flips']:,} 次")
            for a,b in self.buttons.items():
                selected=a==("auto" if auto else ("on" if on else "off"))
                b.config(bg=CYAN if selected else MUTED,fg=BG if selected else FG,state="normal")
            for name,item in self.counters.items():
                value=row[name]
                color=FG if name=="sent" else CYAN
                if name in ("errors","gaps") and value: color="#ff9e8c"
                c.itemconfig(item,text=str(value),fill=color)
            r=row["command"]
            c.itemconfig(self.clock,text=f"tick {row['tick']}")
            c.itemconfig(self.echo,text=f"{row['command_time']}   led {r['command']}   odr={r['odr']}  {r['led']}  auto={r['auto']}")
            c.itemconfig(self.image,text="ELF "+row["elf_sha256"][:10]+"  /  ID "+row["session_id"][:8])
        if self.done.is_set() and not self.error:
            self.close()
        else:
            if self.last_sample and time.monotonic()-self.last_sample>3 and not self.error:
                self.c.itemconfig(self.status,text="等待虚拟板回读",fill=SUB)
            self.window.after(70,self.update)

if __name__=="__main__":
    if len(sys.argv) not in (2,3) or not re.fullmatch(r"[a-f0-9]{32}",sys.argv[1]): raise ValueError("Use studio_panel through MCP")
    with ipc.unique():
        Panel(sys.argv[1],sys.argv[2] if len(sys.argv)>2 else core.DEMO)
