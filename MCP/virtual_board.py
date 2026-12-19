"""Fixed STM32F407 demo target. FinSH on UART1, read-only QEMU monitor via stdio."""
from __future__ import annotations
import re
import subprocess as sp
import tempfile
import time
from threading import Condition, Thread

import studio_core as core

SAFE_COMMANDS=("version","list thread","list timer","list device","list msgqueue","list sem",
               "list mutex","list event","list mailbox","list mempool","free","stats","led status")
ODR = 0x40021414
MODER = 0x40021400
LED = re.compile(r"PF9 cmd=(on|off|auto|status) mode=(\d+) odr=([01]) led=(ON|OFF) auto=([01]) flips=(\d+)")
STATS = re.compile(r"sent=(\d+) received=(\d+) gaps=(\d+) errors=(\d+)")
FAULT = re.compile(r"assert failed|hard\s*fault|command not found|queue full|assertion failed|fatal error", re.I)

NAMES = ("sent","received","gaps","failures","transitions","automatic","rt_tick")

def symbols(nm, elf):
    data=sp.run([nm,"-S","-n",elf],capture_output=True,check=True,timeout=15,
                creationflags=core.NO_WINDOW).stdout.decode("ascii","replace")
    result={}
    for name in NAMES:
        rows=re.findall(r"^([0-9a-fA-F]+)\s+0*4\s+[bBdD]\s+"+name+r"\s*$",data,re.M)
        if len(rows)!=1: raise RuntimeError("Expected a unique 32-bit demo symbol: "+name)
        address=int(rows[0],16)
        if not 0x20000000<=address<=0x2001fffc or address%4: raise ValueError("Invalid SRAM address")
        result[name]=address
    return result

def snapshot(match):
    act, mode, pin, light, auto, count = match.groups()
    return dict(command=act, mode=int(mode), odr=int(pin), led=light, auto=int(auto), flips=int(count))

class Board:
    """One isolated emulator, bounded stdout buffer and fixed commands. No exposed TCP ports."""
    def __init__(self, emulator, binary):
        self.data = ""
        self.monitor = False
        self.cv = Condition()
        self.errors = tempfile.TemporaryFile()
        self.diagnostics = ""
        self.proc = sp.Popen([emulator, "-M", "stm32f407-atk-explorer", "-display", "none",
                              "-serial", "mon:stdio", "-nic", "none", "-no-reboot", "-kernel", binary],
                             stdin=sp.PIPE, stdout=sp.PIPE, stderr=self.errors, bufsize=0,
                             creationflags=core.NO_WINDOW)
        self.reader = Thread(target=self._pump, daemon=True)
        self.reader.start()

    def _pump(self):
        while True:
            block = self.proc.stdout.read(8192)
            if not block: return
            with self.cv:
                self.data += block.decode("ascii", "replace")
                self.cv.notify_all()

    def _wait(self, pattern, start, timeout=2.5):
        deadline = time.monotonic() + timeout
        with self.cv:
            while True:
                found = pattern.search(self.data, start)
                if found: return found
                left = deadline - time.monotonic()
                if self.proc.poll() is not None:
                    raise RuntimeError("QEMU exited before a response arrived")
                if left <= 0:
                    raise TimeoutError("No response from virtual board: " + pattern.pattern[:60])
                self.cv.wait(min(.15, left))

    def ready(self):
        self._wait(re.compile(r"seq=4 tick=\d+[\r\n]"), 0, 16)

    def _write(self, data):
        if self.proc.poll() is not None: raise RuntimeError("QEMU stopped")
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def _select(self, monitor):
        if self.monitor != monitor:
            offset = len(self.data)
            self._write(b"\x01c")
            if monitor: self._wait(re.compile(r"\(qemu\) "), offset)
            else: time.sleep(.12)
            self.monitor = monitor

    def console(self, command):
        if command not in SAFE_COMMANDS: raise ValueError("Select a supported read-only FinSH command.")
        self._select(False)
        start=len(self.data)
        for byte in (command+"\n").encode("ascii"):
            self._write(bytes((byte,)))
            time.sleep(.065)
        end=self._wait(re.compile(r"msh >"),start,4.0)
        raw=self.data[start:end.start()].replace("\r","").strip()
        if not raw.startswith(command+"\n") or FAULT.search(raw):
            raise RuntimeError("Unexpected or incomplete response to "+command)
        return raw.split("\n",1)[1].strip()[:5000]

    def command(self, action):
        if action not in ("on", "off", "auto", "status", "stats"): raise ValueError("Invalid demo command")
        self._select(False)
        line = action if action == "stats" else "led " + action
        pos = len(self.data)
        for byte in (line + "\n").encode("ascii"):
            self._write(bytes([byte]))
            time.sleep(.065)
        # Wait for a complete line so that a split final counter is never truncated.
        regex = STATS if action == "stats" else LED
        match = self._wait(re.compile(regex.pattern + r"(?=[\r\n])"), pos)
        if action == "stats":
            return dict(zip(("sent","received","gaps","errors"), map(int, match.groups())))
        record = snapshot(match)
        if record["command"] != action: raise RuntimeError("Unexpected FinSH response")
        return record

    def read_words(self, addresses):
        return dict(zip(addresses, self.read_word_values(addresses)))

    def read_word_values(self, addresses):
        """Retain duplicate addresses for snapshots bracketed by guard reads."""
        self._select(True)
        if not addresses or len(addresses) > 12: raise ValueError("Invalid monitor request")
        for a in addresses:
            if a not in (ODR, MODER) and not (0x20000000 <= a <= 0x2001fffc and a%4==0):
                raise ValueError("Unexpected demo address")
        with self.cv:
            if len(self.data) > 192000: self.data = self.data[-4096:]
            start = len(self.data)
        self._write("".join(f"xp /1wx 0x{a:08x}\n" for a in addresses).encode("ascii"))
        words = []
        for address in addresses:
            m = self._wait(re.compile(rf"0*{address:08x}:\s*0x([0-9a-f]{{8}})",re.I), start)
            words.append(int(m[1],16))
            start = m.end()
        return words

    def close(self):
        if self.proc.poll() is None: self.proc.terminate()
        try: self.proc.wait(timeout=5)
        except sp.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.reader.join(timeout=2)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.errors.seek(0)
        self.diagnostics = core.decode(self.errors.read(3000)).strip()
        self.errors.close()

def run_led_test(elf, binary, identity, emulator, uart_log):
    began = time.monotonic()
    board = Board(emulator, binary)
    rows, reads, lines = [], {}, []
    def command(action):
        row = board.command(action)
        rows.append(row)
        return row
    try:
        board.ready()
        initial = board.command("status")
        for _ in range(3):
            if not initial["auto"] or initial["flips"]>0: break
            time.sleep(.30)
            initial = board.command("status")
        rows.append(initial)
        for action in ("on", "off"):
            state = command(action)
            time.sleep(.65)
            values = board.read_words([ODR, MODER])
            reads[action] = {"GPIOF_ODR":f"0x{values[ODR]:08x}", "GPIOF_MODER":f"0x{values[MODER]:08x}"}
            # A second serial read checks the timer did not override the manual state.
            command("status")
        auto = command("auto")
        for _ in range(5):
            time.sleep(.37)
            current = command("status")
            if current["flips"] - auto["flips"] >= 2: break
        stats = board.command("stats")
    finally:
        board.close()
        for line in board.data.splitlines():
            if "\x1b" not in line and line.strip() not in ("", "(qemu)"):
                lines.append(line.rstrip())
        uart_log.write_text("\n".join(lines)+"\n", encoding="utf-8")
    def verify_manual(index, action, pin):
        x,y = rows[index:index+2]
        return (x["command"]==action and y["command"]=="status" and
                all(r["odr"]==pin and r["auto"]==0 for r in (x,y)) and x["flips"]==y["flips"])
    def word(act, register):
        return int(reads[act]["GPIOF_"+register], 16)
    checks = {
        "boot": "5.2.1 build" in board.data and (elf.parent.parent.name+" | STM32F407 | simulation only") in board.data,
        "automatic_start":initial["auto"]==1 and initial["flips"]>0,
        "gpio_output":all(r["mode"]==1 for r in rows) and all((word(a,"MODER")>>18)&3==1 for a in reads),
        "active_low":all(r["led"]==("OFF" if r["odr"] else "ON") for r in rows),
        "manual_on_held":verify_manual(1,"on",0),
        "manual_off_held":verify_manual(3,"off",1),
        "monitor_on":word("on","ODR")&0x200==0,
        "monitor_off":word("off","ODR")&0x200==0x200,
        "only_pf9_changed":word("on","ODR")^word("off","ODR")==0x200,
        "auto_resumes":current["flips"]-auto["flips"]>=2 and all(r["auto"]==1 for r in rows[5:]),
        "auto_polarity":all(r["odr"]==(auto["odr"]^((r["flips"]-auto["flips"])&1)) for r in rows[5:]),
        "queue_continues":stats["sent"]==stats["received"]>4 and stats["gaps"]==stats["errors"]==0,
        "no_fault":not FAULT.search(board.data),
        "no_unexpected_diagnostics":all(line.endswith("warning: nic stm32f4xx_mac.0 has no peer") for line in board.diagnostics.splitlines()),
        "same_raw_binary":core.file_sha256(binary)==identity["raw_sha256"],
        "same_executable":core.file_sha256(elf)==identity["sha256"],
    }
    return {"ok":all(checks.values()), "target":"Studio QEMU STM32F407 stm32f407-atk-explorer",
            "firmware":identity, "serial_log":str(uart_log), "seconds":round(time.monotonic()-began,2),
            "last_sample":stats, "checks":checks, "stderr":board.diagnostics, "observations":rows,
            "monitor":reads, "auto_flips_observed":current["flips"]-auto["flips"]}
