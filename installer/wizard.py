"""Interactive setup. All long-running operations run outside the Tk event loop."""
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import tkinter.font as font

from changes import metadata, read
from profiles import CLIENTS, destinations, find_ide, local
from setup_service import HISTORY, RECORD, execute, message

PROMPT = "请用 rtthread_studio 检查环境并列出工程。只调用 studio_status 和 studio_projects，不创建工程，不启动 IDE。"
INK, SOFT, TEAL, BG = "#112d46", "#405b70", "#006e63", "#f3f7fa"


class Wizard:
    def __init__(self, window, default):
        self.win = win = window
        win.title("RT-Thread Studio  ·  MCP + Skill")
        win.configure(bg=BG)
        win.resizable(True, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self.busy = False
        self.events = queue.Queue()
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont"):
            font.nametofont(name).configure(family="Microsoft YaHei UI", size=10)
        self.controls = []
        self.root = tk.StringVar(value=str(default))
        try:
            saved = metadata(read(default / RECORD), {}).get("ide")
        except Exception:
            saved = None
        self.ide = tk.StringVar(value=saved or str(find_ide() or ""))
        win.columnconfigure(0, weight=1)
        head = tk.Frame(win, bg=INK, padx=24, pady=13)
        head.grid(row=0, column=0, sticky="ew")
        self.text(head, "RT-Thread Studio", 17, "white", True).pack(side="left")
        self.text(head, "MCP + Skill    /    Windows x64", 10, "#cee8ee").pack(side="right")
        body = tk.Frame(win, bg=BG, padx=23, pady=14)
        body.grid(row=1, column=0, sticky="ew")
        body.columnconfigure(1, weight=1)
        self.text(body, "1    选择要接入的智能体", 12, INK, True).grid(row=0, column=0, columnspan=3, sticky="w")
        panel = tk.Frame(body, bg="white", padx=10, pady=7, highlightthickness=1, highlightbackground="#d7e2e9")
        panel.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 4))
        self.selected = {}
        clients = destinations(default)
        for col in range(3):
            panel.columnconfigure(col, weight=1, uniform="columns")
        for i, (name, client) in enumerate(clients.items()):
            self.selected[name] = tk.BooleanVar(value=False)
            label = CLIENTS[name] + ("  ·  已检测" if client.detected else "")
            check = tk.Checkbutton(panel, text=label, variable=self.selected[name], anchor="w",
                                   bg="white", activebackground="#edf7f5", fg=INK, padx=3, pady=4)
            check.grid(row=i // 3, column=i % 3, sticky="ew")
            self.controls.append(check)
        self.text(body, "可多选。通用导出仅生成 Agent 文件夹。请先退出要配置的客户端。", 9, SOFT).grid(
            row=2, column=0, columnspan=3, sticky="w")
        self.text(body, "2    确认本机目录", 12, INK, True).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(13, 5))
        for n, (label, value) in enumerate([("Studio 目录", self.ide), ("服务目录", self.root)], 4):
            self.text(body, label, 10, INK).grid(row=n, column=0, sticky="w")
            entry = ttk.Entry(body, textvariable=value, width=53, font="TkTextFont")
            entry.grid(row=n, column=1, sticky="ew", padx=8, pady=4, ipady=3)
            browse = ttk.Button(body, text="浏览…", width=9, command=lambda v=value: self.browse(v))
            browse.grid(row=n, column=2, sticky="ew")
            self.controls.extend((browse, entry))
        self.text(body, "已实测 Studio 2.3.1。工具链可按需准备。服务目录请选英文空文件夹或原安装目录。", 9, SOFT).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(2, 11))
        self.bar = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.bar.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(0, 5))
        self.status = self.text(body, "安装前可先预览配置位置。首次安装需要联网下载依赖。", 10, SOFT)
        self.status.configure(justify="left", anchor="w", height=2, wraplength=640)
        self.status.grid(row=8, column=0, columnspan=3, sticky="ew")
        foot = tk.Frame(body, bg=BG)
        foot.grid(row=9, column=0, columnspan=3, sticky="ew", pady=(7, 0))
        for label, mode in [("预览", "dry-run"), ("检查", "check"), ("撤销上次接入", "undo")]:
            cmd = ttk.Button(foot, text=label, command=lambda m=mode: self.start(m), width=13 if mode == "undo" else 8)
            cmd.pack(side="left", padx=(0, 6), ipady=3)
            self.controls.append(cmd)
        install = tk.Button(foot, text="安装", command=lambda: self.start("install"), fg="white",
                            bg=TEAL, activebackground="#005d55", activeforeground="white",
                            font=("Microsoft YaHei UI", 11, "bold"), relief="flat", padx=28, pady=5)
        install.pack(side="right")
        self.controls.append(install)
        self.copy = ttk.Button(foot, text="复制验证口令", command=self.copy_prompt, width=13, state="disabled")
        self.copy.pack(side="right", padx=9, ipady=3)
        win.update_idletasks()
        win.minsize(win.winfo_reqwidth(), win.winfo_reqheight())

    @staticmethod
    def text(parent, text, size, color, bold=False):
        return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                        font=("Microsoft YaHei UI", size, "bold" if bold else "normal"))

    def browse(self, var):
        result = filedialog.askdirectory(parent=self.win, title="选择本地文件夹", mustexist=False)
        if result:
            var.set(str(Path(result)))

    def close(self):
        if self.busy:
            messagebox.showinfo("任务进行中", "请等当前操作完成后再关闭。", parent=self.win)
        else:
            self.win.destroy()

    def copy_prompt(self):
        self.win.clipboard_clear()
        self.win.clipboard_append(PROMPT)
        self.status.configure(text="已复制。重启所选客户端后在新对话粘贴，核对环境和工程列表。", fg=TEAL)

    def start(self, mode):
        if self.busy:
            return
        names = [k for k, v in self.selected.items() if v.get()]
        try:
            root = local(self.root.get().strip(), "服务目录")
            if mode == "undo":
                history = metadata(read(root / HISTORY), [])
                if not history:
                    raise ValueError()
                names = list(dict.fromkeys(r["host"] for r in history[-1]))
                labels = "、".join(CLIENTS[n] for n in names)
                if not messagebox.askyesno("撤销上次接入", f"要撤销上次对 {labels} 的接入吗？\n"
                                           "仅还原该批客户端文件，保留服务、工程和工作区。",
                                           default="no", parent=self.win):
                    return
            elif not names:
                self.status.configure(text="请先勾选一个或多个客户端，或选择通用导出。", fg="#95430b")
                return
        except Exception as exc:
            detail = "未找到可撤销的接入记录。" if isinstance(exc, ValueError) else message(exc)
            messagebox.showwarning("请检查服务目录", detail, parent=self.win)
            return
        ide = self.ide.get().strip() or None
        self.busy = True
        for widget in [*self.controls, self.copy]:
            widget.configure(state="disabled")
        self.bar.configure(mode="indeterminate", value=0)
        self.bar.start(16)
        self.status.configure(text="正在准备…", fg=SOFT)

        def work():
            try:
                result = execute(mode, names, root, ide, emit=lambda t: self.events.put(("progress", t)))
                self.events.put(("done", result))
            except Exception as exc:
                self.events.put(("problem", message(exc)))

        threading.Thread(target=work, daemon=False).start()
        self.win.after(70, self.poll)

    def poll(self):
        while not self.events.empty():
            kind, result = self.events.get_nowait()
            if kind == "progress":
                self.status.configure(text=result)
                continue
            self.bar.stop()
            self.bar.configure(mode="determinate", value=0 if kind == "problem" else 100)
            self.busy = False
            for widget in self.controls:
                widget.configure(state="normal")
            if kind == "problem":
                self.status.configure(text="未能完成，请按提示检查后重试。", fg="#a33f2e")
                messagebox.showerror("请检查安装条件", result, parent=self.win)
            else:
                self.success(result)
            return
        self.win.after(70, self.poll)

    def success(self, result):
        mode = result["mode"]
        if mode == "undo":
            text = "上次接入已撤销。重启相应客户端后生效。服务和工程仍在原目录。"
        elif mode == "dry-run":
            text = f"预览完成，计划变更 {result['planned']} 个客户端或导出文件。未写入这些文件。"
            details = "\n\n".join(f"{CLIENTS[k]}\n{v['config']}\n{v['skill']}" for k, v in result["agents"].items())
            messagebox.showinfo("MCP 和 Skill 的目标位置", details, parent=self.win)
        else:
            summary = "检查通过" if mode == "check" else "安装完成"
            text = f"{summary}，已发现 {result['tools']} 个工具。重启客户端，在新对话粘贴验证口令。"
            if "portable" in result["agents"]:
                text += "\n通用导出需自行导入服务目录下的 Agent 配置与 Skill。"
            self.copy.configure(state="normal")
        self.status.configure(text=text, fg=TEAL)


def show(default):
    window = tk.Tk()
    Wizard(window, default)
    window.mainloop()
    return 0
