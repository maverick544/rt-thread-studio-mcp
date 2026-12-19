"""Offline, one-shot Cortex-M4 debugger for locally verified Studio training images."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from contextlib import contextmanager
import subprocess as sp
from pathlib import Path
import os
import re
import tempfile
import time

import studio_core as core

class _JobLimits(ct.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ct.c_longlong),
        ("PerJobUserTimeLimit", ct.c_longlong),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ct.c_size_t),
        ("MaximumWorkingSetSize", ct.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ct.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]

class _ExtendedLimits(ct.Structure):
    _fields_ = [("BasicLimitInformation", _JobLimits),
                ("IoInfo", ct.c_ulonglong * 6),
                ("MemoryLimits", ct.c_size_t * 4)]

class _Accounting(ct.Structure):
    _fields_ = [("Times", ct.c_longlong * 4), ("PageFaults", wt.DWORD),
                ("TotalProcesses", wt.DWORD), ("ActiveProcesses", wt.DWORD),
                ("TerminatedProcesses", wt.DWORD)]


@contextmanager
def _debug_job():
    """A private Windows job containing only this GDB and its piped emulator."""
    api = ct.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
    api.CreateJobObjectW.restype = wt.HANDLE
    api.SetInformationJobObject.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD]
    api.SetInformationJobObject.restype = wt.BOOL
    api.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    api.AssignProcessToJobObject.restype = wt.BOOL
    api.QueryInformationJobObject.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, wt.LPVOID]
    api.QueryInformationJobObject.restype = wt.BOOL
    api.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    api.TerminateJobObject.restype = wt.BOOL
    api.CloseHandle.argtypes = [wt.HANDLE]
    api.CloseHandle.restype = wt.BOOL
    job = api.CreateJobObjectW(None, None)
    if not job:
        raise ct.WinError(ct.get_last_error())
    try:
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
        if not api.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits)):
            raise ct.WinError(ct.get_last_error())
        def attach(proc):
            if not api.AssignProcessToJobObject(job, int(proc._handle)):
                raise ct.WinError(ct.get_last_error())
        try:
            yield attach
        finally:
            # On timeout Windows may still hold the emulator's current directory
            # after its parent exits. Drain this private job before image cleanup.
            accounting = _Accounting()
            deadline = time.monotonic() + 5
            stopping = False
            while True:
                if not api.QueryInformationJobObject(job, 1, ct.byref(accounting), ct.sizeof(accounting), None):
                    raise ct.WinError(ct.get_last_error())
                if accounting.ActiveProcesses == 0:
                    break
                if not stopping:
                    if not api.TerminateJobObject(job, 1):
                        raise ct.WinError(ct.get_last_error())
                    stopping = True
                if time.monotonic() >= deadline:
                    raise RuntimeError("Private GDB job took too long to shut down.")
                time.sleep(.025)
    finally:
        api.CloseHandle(job)
# Each target is an existing function in this simulation BSP. No expressions,
# external commands, paths or addresses are accepted from the MCP client.
SITES = {
    "main": "applications/main.c",
    "producer": "applications/main.c",
    "blink_tick": "applications/led_pf9.c",
    "led_write": "applications/led_pf9.c",
    "pf9_setup": "applications/led_pf9.c",
    "SysTick_Handler": "board/board_sim.c",
    "rt_hw_board_init": "board/board_sim.c",
}
_COUNTERS = ("sent", "received", "gaps", "failures", "automatic", "transitions", "rt_tick")
_REGISTERS = ("pc", "sp", "lr", "r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7",
              "r8", "r9", "r10", "r11", "r12")
_TIMEOUT = 15
_OUTPUT_LIMIT = 96 * 1024


def _check_symbols(nm: Path, elf: Path, site: str, work: Path):
    """Require this target and all visible counters before starting a VM."""
    data = sp.run([nm, "-n", "-S", "--defined-only", elf], cwd=work, timeout=8,
                  capture_output=True, check=True, creationflags=core.NO_WINDOW).stdout
    symbols = {}
    for row in data.decode("ascii", "replace").splitlines():
        fields = row.split()
        if len(fields) != 4 or fields[3] not in (site, *_COUNTERS):
            continue
        address, size, section, name = fields
        if name in symbols:
            raise ValueError(f"Ambiguous Debug symbol: {name}")
        start, length = int(address, 16), int(size, 16)
        if name == site:
            valid = section in ("t", "T") and 0x08000000 <= start < start + length <= 0x08100000
        else:
            valid = (section in ("b", "B", "d", "D") and length == 4 and start % 4 == 0
                     and 0x20000000 <= start <= 0x2001fffc)
        if not valid:
            raise ValueError(f"Unexpected Debug symbol or address: {name}")
        symbols[name] = start, length
    missing = sorted(set((site, *_COUNTERS)) - symbols.keys())
    if missing:
        raise ValueError("This Debug image lacks demo symbols: " + ", ".join(missing))
    return symbols[site]


def _capture(label: str, depth: int):
    def fields(tag, names, prefix, fmt):
        template = " ".join(name+"="+fmt for name in names)
        args = ",".join(prefix+name for name in names)
        return f'printf "{tag} {template}\\n",{args}'
    return [
        f"echo SNAP_{label}_START\\n",
        fields("REGS", _REGISTERS, "$", "%08x"),
        fields("VARS", _COUNTERS, "", "%u"),
        r'printf "PORT MODER=%08x ODR=%08x\n",*(unsigned int*)0x40021400,*(unsigned int*)0x40021414',
        "info line *$pc",
        "x/i $pc",
        f"bt {depth}",
        f"echo SNAP_{label}_END\\n",
    ]


def _commands(qemu: Path, site: str, step: bool, image_folder: str):
    if not re.fullmatch(r"firmware-[a-z0-9_]{5,24}", image_folder):
        raise ValueError("Unexpected temporary firmware directory")
    # GDB's Windows pipe implementation takes a command string. Keep its only
    # executable inside the installed package and reject shell metacharacters.
    exe = qemu.resolve(strict=True)
    if (exe.name.lower() != "qemu-system-arm.exe" or
            not exe.is_relative_to((core.IDE/"repo/Extract/Debugger_Support_Packages").resolve())
            or not re.fullmatch(r"[A-Za-z]:/[A-Za-z0-9_./+-]+", exe.as_posix())):
        raise ValueError("Unsupported Studio QEMU path for a direct GDB pipe.")
    # Thread entries use a synthetic return address. Avoid unwinding beyond
    # thread entry or past the SysTick exception on this legacy GDB.
    depth = {"main": 2, "producer": 1, "SysTick_Handler": 1,
             "rt_hw_board_init": 3}.get(site, 5)
    lines = [
        "set confirm off", "set history save off", "set pagination off", "set width 0",
        "set height 0", "set remotetimeout 4", "set breakpoint pending off",
        "set print frame-arguments none", "set prompt",
        f"target remote | {exe.as_posix()} -M stm32f407-atk-explorer -S -display none "
        f"-monitor none -serial null -nic none -no-reboot -no-user-config -kernel {image_folder}/rtthread.bin -gdb stdio",
        "tbreak "+site, "continue", *_capture("HIT", depth),
    ]
    if step:
        lines.extend(["stepi", *_capture("STEP", depth)])
    # This ends only the private inferior attached via the stdio pipe.
    lines.extend(["kill", "quit", ""])
    return "\n".join(lines).encode("ascii")


def _execute(gdb: Path, elf: Path, binary: Path, commands: bytes):
    """Start the private job before GDB is given commands that can start QEMU."""
    proc = None
    env = dict(os.environ, LC_ALL="C", LANG="C", HOME=str(binary.parent))
    with tempfile.TemporaryFile(dir=binary.parent) as out:
        try:
            with _debug_job() as attach:
                proc = sp.Popen([gdb, "-q", "-nx", "-iex", "set auto-load off", elf],
                                stdin=sp.PIPE, stdout=out, stderr=sp.STDOUT, cwd=binary.parent.parent,
                                creationflags=core.NO_WINDOW, close_fds=True, env=env)
                attach(proc)
                try:
                    proc.communicate(commands, timeout=_TIMEOUT)
                except sp.TimeoutExpired as exc:
                    raise TimeoutError("The demo did not reach the requested breakpoint in time.") from exc
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=5)
                proc.stdin.close()
        out.seek(0)
        data = out.read(_OUTPUT_LIMIT + 1)
        if len(data) > _OUTPUT_LIMIT or proc.returncode:
            raise RuntimeError("Studio GDB returned excessive output or reported a failure.")
        return data.decode("ascii", "replace").replace("\r", "")


def _words(text: str, tag: str, required, base: int):
    line = re.search(r"^"+tag+r" (.+)$", text, re.M)
    pairs = re.findall(r"(\w+)=([0-9A-Fa-f]+)", line[1]) if line else []
    if tuple(k for k, _ in pairs) != required:
        raise RuntimeError(f"Missing {tag} in the GDB response.")
    return {k: int(v, base) for k, v in pairs}


def _source(path: str):
    file = path.replace("\\", "/").removeprefix("../")
    if re.fullmatch(r"(?:applications|board|rt-thread)/[a-zA-Z0-9_./-]+", file) and ".." not in file:
        return file
    return None


def _parse(text: str, label: str, site: str, symbol: tuple[int, int]):
    part = re.search(r"^SNAP_"+label+r"_START\n(.*?)^SNAP_"+label+r"_END$", text, re.S|re.M)
    if not part:
        raise RuntimeError(f"Missing {label} breakpoint data from Studio GDB.")
    part = part[1]
    regs = _words(part, "REGS", _REGISTERS, 16)
    variables = _words(part, "VARS", _COUNTERS, 10)
    port = _words(part, "PORT", ("MODER", "ODR"), 16)
    address = regs["pc"]
    start, length = symbol
    if label == "HIT" and not start <= address < start + length:
        raise RuntimeError("The stopped PC does not match the selected ELF symbol.")
    loc = re.search(r'^Line (\d+) of "([^"]+)" starts at address ', part, re.M)
    instruction = re.search(r"^=>\s+(0x[0-9a-fA-F]+)\s+<([^>]+)>:\s*([^\n]+)", part, re.M)
    if not loc or not instruction or int(instruction[1], 16) != address:
        raise RuntimeError("Unable to map the program counter to a source line and instruction.")
    source = _source(loc[2])
    if source is None or (label == "HIT" and source != SITES[site]):
        raise RuntimeError("Unexpected source path for the simulation breakpoint.")
    frames = []
    for raw in part.splitlines():
        if not raw.startswith("#"):
            continue
        frame = re.match(r"^#(\d+)\s+(?:(0x[0-9A-Fa-f]+) in )?([\w.]+)\s+\(.*?\)(?:\s+at (.+):(\d+))?$", raw)
        if not frame:
            break
        entry = {"index": int(frame[1]), "function": frame[3]}
        if frame[2]:
            entry["address"] = frame[2]
        if frame[4] and _source(frame[4]):
            entry.update(file=_source(frame[4]), line=int(frame[5]))
        frames.append(entry)
        if entry["function"] in ("producer", "main_thread_entry", "SysTick_Handler", "Reset_Handler"):
            break
    if not frames or (label == "HIT" and frames[0]["function"] != site):
        raise RuntimeError("The selected function was not at the top of the GDB stack.")
    mode = (port["MODER"] >> 18) & 3
    odr = (port["ODR"] >> 9) & 1
    return {
        "function": frames[0]["function"], "file": source, "line": int(loc[1]),
        "instruction": instruction[3].strip()[:150],
        "registers": {k: f"0x{v:08x}" for k, v in regs.items()},
        "variables": variables, "backtrace": frames,
        "unwind_stopped": "Backtrace stopped:" in part,
        "gpio": {"GPIOF_MODER": f"0x{port['MODER']:08x}", "GPIOF_ODR": f"0x{port['ODR']:08x}",
                 "pf9_mode": mode, "pf9_odr": odr, "led": ("OFF" if odr else "ON") if mode == 1 else None},
    }


def debug_snapshot(project: str=core.DEMO, breakpoint: str="blink_tick", step: bool=False) -> dict:
    """Run one approved function breakpoint in a fresh QEMU process, optionally one stepi."""
    if not isinstance(breakpoint, str) or breakpoint not in SITES:
        raise ValueError("Choose an existing demo breakpoint: " + ", ".join(SITES))
    if not isinstance(step, bool):
        raise ValueError("step must be true or false")
    start = time.monotonic()
    with core.exclusive():
        elf, meta = core.checked_demo(project)
        tools = core.tool_paths()
        gcc = tools["gcc"]
        with core.prepared_image(elf, gcc.with_name("arm-none-eabi-objcopy.exe")) as (binary, identity):
            script = _commands(tools["qemu"], breakpoint, step, binary.parent.name)
            if identity["sha256"] != meta["elf_hashes"]["rtthread.elf"]:
                raise RuntimeError("Debug image changed during setup.")
            symbol = _check_symbols(gcc.with_name("arm-none-eabi-nm.exe"), elf, breakpoint, binary.parent)
            text = _execute(gcc.with_name("arm-none-eabi-gdb.exe"), elf, binary, script)
            if not re.search(r"^Temporary breakpoint \d+, "+re.escape(breakpoint)+r"\s+\(", text, re.M):
                raise RuntimeError("GDB did not report the requested temporary breakpoint.")
            if "Program received signal" in text or "QEMU: Terminated via GDBstub" not in text:
                raise RuntimeError("Unexpected stop or incomplete debugger shutdown.")
            hit = _parse(text, "HIT", breakpoint, symbol)
            after = _parse(text, "STEP", breakpoint, symbol) if step else None
            if after and hit["registers"]["pc"] == after["registers"]["pc"]:
                raise RuntimeError("A single instruction did not advance the program counter.")
            if core.file_sha256(binary) != identity["raw_sha256"] or core.checked_demo(project) != (elf, meta):
                raise RuntimeError("Project changed during debugging. Rebuild and retry.")
    return {"ok": True, "project": project, "configuration": "Debug",
            "target": "stm32f407-atk-explorer", "simulation_only": True,
            "transport": "GDB / QEMU stdio", "breakpoint": breakpoint, "hit": hit,
            "step_kind": "instruction" if step else None, "after_step": after,
            "elf_sha256": identity["sha256"], "raw_sha256": identity["raw_sha256"],
            "seconds": round(time.monotonic()-start, 2),
            "note": "独立仿真已结束。调用栈只显示可解析的当前上下文，最多五帧。"}
