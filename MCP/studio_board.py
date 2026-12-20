"""Generate a reviewed, self-contained STM32F4/F1 RT-Thread hardware project.

The chip and printed-circuit-board name are distinct inputs. No pin is inferred
from the board's name. This module never talks to a debug probe or serial port.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

PROFILE = "stm32f407zg-v1"

# Socket- and density-specific defaults. Package pins and SRAM are not shared.
_F4 = dict(id="STM32F407ZG", profile=PROFILE, hsi=16_000_000,
           boards=("custom-f407zg", "STM32F407-ATK-EXPLORER"), irqs=82, flash=1024, ram=128)
_C8 = dict(id="STM32F103C8", profile="stm32f103c8-v1", hsi=8_000_000,
           boards=("custom-f103c8", "STM32F103-UNKNOWN-BLUEPILL"), irqs=43, flash=64, ram=20)
_ZE = dict(id="STM32F103ZE", profile="stm32f103ze-v1", hsi=8_000_000,
           boards=("custom-f103ze", "STM32F103-ATK-WARSHIPV3"), irqs=60, flash=512, ram=64)
TARGETS = {part:target for target in (_F4, _C8, _ZE) for part in (target["id"], target["id"] + "T6")}
CHIPS = tuple(TARGETS)
BOARDS = tuple(board for t in (_F4, _C8, _ZE) for board in t["boards"])
DEFAULTS = {
    "clock_hz": 16_000_000, "hse_hz": 0,
    "uart_tx": "", "uart_rx": "", "baud": 115200,
    "led_pin": "", "led_active_low": False, "blink_ms": 500,
    "adc_pin": "", "pwm_pin": "", "pwm_hz": 0, "pwm_duty": 0,
}
UART_PAIRS = (("PA9", "PA10"), ("PB6", "PB7"))
ADC_CHANNELS = {**{"PA"+str(i): i for i in range(8)}, "PB0": 8, "PB1": 9,
                **{"PC"+str(i): 10+i for i in range(6)}}
# Exclude SWD/JTAG, BOOT1, USB data, low-drive/backup and oscillator pins.
RESERVED = {"PA11", "PA12", "PA13", "PA14", "PA15", "PB2", "PB3", "PB4",
            "PC13", "PC14", "PC15", "PH0", "PH1"}
TEMPLATE_HASHES = {
    "startup.c": "7f683dfdc4d4a5142a62581156fbf0de000240cbdb81b1a08dc43c9cc96594a4",
    "board.c": "a33644ed9bc38d0129dd239c0c400b63ba94b83487a6009a40e3a3ffed81c332",
    "main.c": "20b5d034aba0099d74c4e9fcf0d78d9d19bfcdac3899c9154dd3d62735210b1f",
}
PORT_HASHES = {
    "context_gcc.S": "2b4f20d2e187b9786cd73d0c65eb848733f1cedf2f3a9fa388fdff08c6c5f82d",
    "cpuport.c": "b78025339f8c017611e0c419146738edbf034cf7a173375db5f32c0a77d76f7b",
}
CRITICAL = (".project", ".cproject", ".settings/projcfg.ini", "rtconfig.h",
            "board/link.lds", "board/startup.c", "board/board.c", "board/board.h",
            "board/profile.json")


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _json(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _choice(value, options, label):
    if type(value) is str and len(value) <= 128 and value.strip().isascii():
        value = value.strip()
        for option in options:
            if value.lower() == option.lower():
                return option
    raise ValueError(label + " must be one of " + ", ".join(options))


def _timer(clock_hz, hz, duty):
    """Use only exact integer periods with 100 or more timer counts."""
    if not 1 <= hz <= 20000 or not 0 <= duty <= 100:
        raise ValueError("Set pwm_hz from 1 to 20000 and pwm_duty from 0 to 100 percent.")
    ticks, remainder = divmod(clock_hz, hz)
    if not remainder:
        for divisor in range((ticks+65534)//65535, min(65536, ticks//100)+1):
            period, rem = divmod(ticks, divisor)
            if not rem and period * duty % 100 == 0:
                return {"psc": divisor-1, "arr": period-1, "ccr": period*duty//100}
    raise ValueError("PWM period or duty cannot be represented exactly. Try 50 or 1000 Hz.")


def options(chip):
    """Machine-readable template choices, never a claim about actual board wiring."""
    target = TARGETS.get(chip)
    if not target:
        return None
    clocks = ([(16, 0), (84, 0), (84, 8), (84, 25)] if target is _F4
              else [(8, 0), (64, 0), (72, 8)])
    return {
        "chip": target["id"], "boards": list(target["boards"]), "kernel": "5.2.1",
        "clock_settings": [{"clock_hz": hz*1_000_000, "hse_hz": hse*1_000_000} for hz, hse in clocks],
        "uart_tx_rx": [list(pair) for pair in UART_PAIRS],
        "adc_pins": [p for p in ADC_CHANNELS if target is not _C8 or p[1] in "AB"],
        "pwm_pins": ["PA6"] if target is _C8 else ["PA6", "PC6"],
        "flash_bytes": target["flash"]*1024, "sram_bytes": target["ram"]*1024,
        "stlink_download": target is _F4,
        "default_settings": {"clock_hz": target["hsi"], "hse_hz": 0}, "external_io_by_default": False,
        "note": "只列出本模板可选项，不代表板上已接线。先确认板型和原理图，再预览 settings。"
    }


def validate(chip, board, settings=None):
    """Resolve an exact target and reject invalid, implicit or conflicting assignments."""
    chip = _choice(chip, CHIPS, "chip")
    target = TARGETS[chip]
    f1, small = target is not _F4, target is _C8
    board = _choice(board, target["boards"], "board")
    if settings is None:
        settings = {}
    if type(settings) is not dict or not settings.keys() <= DEFAULTS.keys():
        raise ValueError("Use an object with only these settings: " + ", ".join(DEFAULTS))
    cfg = {**DEFAULTS, "clock_hz":target["hsi"], **settings}
    for key, value in cfg.items():
        if type(value) is not type(DEFAULTS[key]):
            raise ValueError("Expected " + type(DEFAULTS[key]).__name__ + " for " + key)
        if isinstance(value, str):
            if value and not re.fullmatch(r"(?i:P[A-G])(?:[0-9]|1[0-5])", value, re.ASCII):
                raise ValueError(key+" must be a GPIO such as PA0 or PF9 on the selected MCU.")
            cfg[key] = value.upper()
    hz, hse = cfg["clock_hz"], cfg["hse_hz"]
    if f1:
        if (hz,hse) not in ((8_000_000,0),(64_000_000,0),(72_000_000,8_000_000)):
            raise ValueError("F103 uses 8000000 or 64000000 HSI, or 72000000 PLL with hse_hz=8000000.")
    elif hz not in (16_000_000, 84_000_000) or hse not in (0, 8_000_000, 25_000_000) or (hse and hz != 84_000_000):
        raise ValueError("Choose 16000000 HSI, or 84000000 PLL with hse_hz 0 (HSI), 8000000 or 25000000 (crystal).")
    pins = {}
    for key, role in (("uart_tx","UART1_TX"), ("uart_rx","UART1_RX"), ("adc_pin","ADC1_IN"),
                      ("pwm_pin","TIM3_CH1"), ("led_pin","LED")):
        pin = cfg[key]
        if small and pin and pin[1] not in "AB" and pin != "PC13":
            raise ValueError("The C8 profile exposes PA, PB and PC13 only.")
        if f1 and pin == "PC13" and key == "led_pin":
            if not cfg["led_active_low"]:
                raise ValueError("F103 PC13 requires a current-limited active-low LED.")
        elif pin in RESERVED or (f1 and pin in ("PD0","PD1")):
            raise ValueError(pin+" is reserved for debug, boot, USB or low-drive/oscillator functions.")
        if pin in pins:
            raise ValueError(f"Pin conflict on {pin}: {pins[pin]} and {role}.")
        if pin:
            pins[pin] = role
    if hse and f1:
        pins.update(OSC_IN="HSE_IN", OSC_OUT="HSE_OUT")
    elif hse:
        pins.update(PH0="HSE_IN", PH1="HSE_OUT")

    warnings = [
        "仅生成直启实板工程。板名不保证接线匹配，需按原理图核对供电、封装、晶振、引脚和外设。",
        "片内 Flash 起始地址为 0x08000000，不适用于保留前置引导程序的设备。工程未上板验证。"
    ]
    if f1:
        warnings.append("F103 仅提供生成、构建和串口观察。MCP 下载入口仅接受已登记的 F407 实板工程。")
    if cfg["led_pin"] == "PC13":
        warnings.append("PC13 使用 2 MHz 开漏输出，仅限外部限流的低有效电路。核对电流、负载电容及备份域占用。")
    tx, rx = cfg["uart_tx"], cfg["uart_rx"]
    if (tx or rx) and (tx, rx) not in UART_PAIRS:
        raise ValueError("Use uart_tx and uart_rx together as PA9/PA10 or PB6/PB7.")
    if cfg["baud"] not in (9600, 19200, 38400, 57600, 115200) or (not tx and cfg["baud"] != DEFAULTS["baud"]):
        raise ValueError("With UART enabled, use 9600, 19200, 38400, 57600 or 115200 baud.")
    if not tx:
        warnings.append("未选串口。控制台写入 RAM 的 board_log，FinSH 等待输入，不接收外部指令。")
    else:
        warnings.append("USART1 为 8N1。先确认板上电平和共地。FinSH 接收命令，仅连接可信终端。")
    if cfg["led_pin"] and "led_active_low" not in settings:
        raise ValueError("Specify led_active_low explicitly as true or false after checking LED wiring.")
    if not 20 <= cfg["blink_ms"] <= 60000:
        raise ValueError("blink_ms is a half-period of 20..60000 ms.")
    if not cfg["led_pin"] and (cfg["led_active_low"] or cfg["blink_ms"] != DEFAULTS["blink_ms"]):
        raise ValueError("Choose led_pin before changing LED options.")
    adc = cfg["adc_pin"]
    if adc and adc not in ADC_CHANNELS:
        raise ValueError("ADC1 accepts PA0..PA7, PB0..PB1 or PC0..PC5.")
    if adc:
        warnings.append("ADC1 为 12 位单端原始读数，输入电压需在板上 VSSA 与 VREF+ 之间。")
    timer = None
    if cfg["pwm_pin"]:
        if cfg["pwm_pin"] not in ("PA6","PC6"):
            raise ValueError("TIM3_CH1 accepts PA6 or PC6.")
        if not {"pwm_hz", "pwm_duty"} <= settings.keys():
            raise ValueError("Specify both pwm_hz and pwm_duty when enabling PWM.")
        timer = _timer(hz, cfg["pwm_hz"], cfg["pwm_duty"])
        warnings.append("TIM3_CH1 上电初始化后输出高有效 PWM。先断开功率负载，用示波器确认波形。")
    elif cfg["pwm_hz"] or cfg["pwm_duty"]:
        raise ValueError("Choose pwm_pin before changing PWM options.")
    pll = None
    if hz != target["hsi"]:
        if f1:
            pll = {"divider":1 if hse else 2, "multiplier":9 if hse else 16}
        else:
            pll = {"m": (hse or 16_000_000)//1_000_000, "n":336, "p":4, "q":7}
    adc_div = (6 if pll else 2) if f1 else 4
    clock = {"source": "HSE" if hse else "HSI", "sysclk_hz": hz, "ahb_hz": hz,
             "apb1_hz": hz//2 if pll else hz, "apb2_hz": hz,
             "systick_reload": hz//1000 - 1, "tim3_hz": hz, "adc_hz": hz//adc_div,
             "adc_prescaler":adc_div, "pll":pll}
    return {"ok": True, "hardware_only": True, "profile": target["profile"], "kernel":"5.2.1",
            "chip": chip, "board": board, "settings": cfg, "pins": pins, "clock": clock,
            "memory":{"flash_start":"0x08000000", "flash_bytes":target["flash"]*1024,
                      "sram_start":"0x20000000", "sram_bytes":target["ram"]*1024,
                      "unused_ccm_bytes":0 if f1 else 65536,
                      "interrupt_stack_bytes":2048 if small else 4096,
                      "min_heap_bytes":12288 if small else 16384},
            "adc_channel": ADC_CHANNELS.get(adc), "pwm":timer,
            "console":"uart1" if tx else "memlog", "warnings": warnings}


def _header(name, plan):
    cfg = plan["settings"]
    target = TARGETS[plan["chip"]]
    values = [
        "/* SPDX-License-Identifier: Apache-2.0 */",
        "#ifndef STUDIO_BOARD_H", "#define STUDIO_BOARD_H", "#include <stdint.h>",
        "#define REG32(addr) (*(volatile uint32_t *)(uintptr_t)(addr))",
        "#define GET_PIN(port,n) (PORT_##port * 16u + (n))",
        *(f"#define PORT_{letter} {i}u" for i, letter in enumerate("ABCDEFGH")),
        f'#define BOARD_PROJECT "{name}"',
        f'#define BOARD_CHIP "{target["id"]}"',
        f'#define BOARD_IRQ_COUNT {target["irqs"]}',
        f'#define BOARD_HSI_HZ {target["hsi"]}u',
        f'#define BOARD_HZ {cfg["clock_hz"]}u',
        f'#define BOARD_HSE_HZ {cfg["hse_hz"]}u',
    ]
    if target is not _F4:
        remap = (4 if cfg["uart_tx"] == "PB6" else 0) | (0xc00 if cfg["pwm_pin"] == "PC6" else 0)
        values.extend(["#define BOARD_F1 1", f"#define BOARD_F1_REMAP {remap}u",
                       "#define RCC_APB1ENR REG32(0x4002101cu)"])
    else:
        values.append("#define RCC_APB1ENR REG32(0x40023840u)")
    for pin, role in plan["pins"].items():
        if not pin.startswith("P"):
            continue
        values.append(f"#define {role}_PIN GET_PIN({pin[1]}, {pin[2:]})")
    if cfg["uart_tx"]:
        values.append(f'#define UART_DIV {(cfg["clock_hz"] + cfg["baud"]//2)//cfg["baud"]}u')
    if cfg["led_pin"]:
        values.extend([f'#define LED_ACTIVE_LOW {int(cfg["led_active_low"])}u',
                       f'#define LED_HALF_MS {cfg["blink_ms"]}u', "void board_led(int on);"])
    if cfg["adc_pin"]:
        values.append(f'#define ADC_CHANNEL {plan["adc_channel"]}u')
    if cfg["pwm_pin"]:
        values.extend(f"#define PWM_{key.upper()} {value}u" for key, value in plan["pwm"].items())
    values.extend(["extern uint32_t SystemCoreClock;",
                   "extern volatile uint32_t board_uart_drops, board_error;",
                   "int board_adc_read(void);",
                   "void board_stop(uint32_t reason) __attribute__((noreturn));",
                   "#endif", ""])
    return "\n".join(values).encode("ascii")


def _linker(raw, plan):
    text = raw.decode("utf-8").replace("\r\n","\n")
    text = re.sub(r"(?m)^    (RAM2 |MCUlcdgrambysram \(rw\)).*\n", "", text)
    text = re.sub(r"    \.MCUlcdgrambysram .*?> MCUlcdgrambysram\n", "", text, flags=re.S)
    memory = plan["memory"]
    text = re.sub(r"1024k /\* 1024KB flash \*/", f"{memory['flash_bytes']//1024}k", text)
    text = re.sub(r"128k /\* 128K sram \*/", f"{memory['sram_bytes']//1024}k", text)
    text = text.replace("_system_stack_size = 0x400;", f"_system_stack_size = {memory['interrupt_stack_bytes']};")
    # Preserve four-byte section alignment in the FinSH and RT-Thread tables.
    text = text.replace(". = ALIGN(4);\n        _sstack", ". = ALIGN(8);\n        _sstack")
    text = text.replace("        _ebss = . ;", "        . = ALIGN(8);\n        _ebss = . ;")
    text = text.replace("    _end = .;", """    _end = .;
    __heap_limit = ORIGIN(RAM1) + LENGTH(RAM1);
    /* .data uses AT(_sidata), so its load image also consumes flash. */
    ASSERT(LOADADDR(.data) + SIZEOF(.data) <= ORIGIN(CODE) + LENGTH(CODE), "Flash load image exceeds target")
    ASSERT(__heap_limit >= _ebss + {minimum}, "Insufficient space for the RT-Thread heap")
    ASSERT(_ebss % 8 == 0, "Heap must be 8-byte aligned")
    ASSERT(_estack % 8 == 0, "Initial MSP must be 8-byte aligned")""")
    text = text.replace("{minimum}", str(memory["min_heap_bytes"]))
    text = text.replace("linker script for STM32F4xx", "adapted linker script for "+TARGETS[plan["chip"]]["id"])
    if "MCUlcdgrambysram" in text or "__heap_limit" not in text:
        raise ValueError("Unexpected linker template.")
    return text.encode("utf-8")


def _readme(name, plan):
    cfg = plan["settings"]
    target = TARGETS[plan["chip"]]
    mem = plan["memory"]
    if target is _F4:
        manual = "rm0090-stm32f407-advanced-armbased-32bit-mcus-stmicroelectronics.pdf"
    else:
        manual = ("rm0008-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-"
                  "advanced-armbased-32bit-mcus-stmicroelectronics.pdf")
    rows = "\n".join(f"| {pin} | {role} |" for pin, role in plan["pins"].items()) or "| 无 | 外部引脚保持复位状态 |"
    warnings = "\n".join("- "+item for item in plan["warnings"])
    console = (
        f'将板上 USART1 TX 与适配器 RX 交叉连接，RX 与 TX 交叉连接。设置 {cfg["baud"]} 波特、8N1、无流控。'
        "在复位前开启监听。默认 FinSH 提示符为 msh >，可输入 version、list thread、list device、free、stats 或 hw_status。"
        if cfg["uart_tx"] else
        "未启用外部串口。可用调试器查看 board_log、board_log_head 和 board_error。"
    )
    return f"""# {name}

这是 {plan["chip"]} 的独立 RT-Thread 5.2.1 标准版精简工程，板型标识为 {plan["board"]}。
使用内置的最小板级实现，未集成厂商 HAL 和图形化配置系统。工程面向实物验证，不能用教学仿真代替上板实测。

## 先核对硬件

{warnings}

| 引脚 | 本工程用途 |
| --- | --- |
{rows}

系统时钟 {cfg["clock_hz"]} Hz，来源 {plan["clock"]["source"]}。外部晶振频率 {cfg["hse_hz"]} Hz，0 表示不启用。
外部时钟模式要求晶振，未支持外部时钟旁路。核对板上供电、BOOT 模式和 SWD 接口。
详细配置见 board/profile.json，实际宏见 board/board.h。为避免覆盖项目，变更板级配置时另建新工程，再迁移应用代码。

## 编译与验证

1. 保存磁盘文件。调用 studio_build(project="{name}", configuration="Debug", rebuild=false)。在 Studio 中可导入现有 Eclipse 工程。
2. 调用 studio_audit 和 studio_firmware 的 analyze 操作，核对应用、板级目标文件和 Flash / SRAM。Flash 从 0x08000000 起共 {target["flash"]} KiB，SRAM 为 {target["ram"]} KiB。链接脚本为异常栈预留 {mem["interrupt_stack_bytes"]//1024} KiB，为堆保留至少 {mem["min_heap_bytes"]//1024} KiB。实际余量以构建和运行结果为准。
3. 核对固件、探针和接线后再单独授权下载。{console}
4. 观察约每秒一行的 board tick、sent、received、gaps、errors、adc。ADC 为 0 至 4095 原始值，-1 表示未启用，-2 表示超时。核对节拍递增、队列无丢包，使用电压源和示波器分别验收已选 ADC、PWM 或 LED。
5. 时钟异常时先检查 board_error。2 至 5 是基础时钟或 Flash 检查失败，6 是外部晶振未就绪，7 至 8 是 PLL 或时钟切换失败。1 为意外中断，9 至 15 为系统或应用初始化、队列错误。16 为 F103 ADC 校准超时。

## 来源

- [RT-Thread v5.2.1](https://github.com/RT-Thread/rt-thread/tree/v5.2.1)，核心、FinSH、设备框架、对应的 Cortex-M 端口及修改前的链接脚本来自该版本，许可证见 rt-thread/LICENSE。
- [{target["id"]} 数据手册](https://www.st.com/resource/en/datasheet/{target["id"].lower()}.pdf)
- [芯片参考手册](https://www.st.com/resource/en/reference_manual/{manual})
""".encode("utf-8")


def _template(core, name, dest, plan):
    from studio_project import INDEX_HASH
    target = TARGETS[plan["chip"]]
    f1 = target is not _F4
    ident = target["id"].encode("ascii")
    root = core.HERE
    index = core.under(root/"templates/queue-5.2.1.json",root).read_bytes()
    if _hash(index) != INDEX_HASH:
        raise ValueError("Unexpected RT-Thread template manifest.")
    base = root/"templates/queue-5.2.1"
    files = {}
    for rel, expected in json.loads(index).items():
        if f1 and rel.startswith("rt-thread/libcpu/arm/cortex-m4/"):
            continue
        if rel in ("board/board_sim.c", "applications/led_pf9.c", "applications/main.c"):
            continue
        raw = core.under(base/rel, root).read_bytes()
        if _hash(raw) != expected:
            raise ValueError("Template mismatch: "+rel)
        if rel in (".project", ".cproject"):
            raw = raw.replace(core.DEMO.encode("ascii"), name.encode("ascii"))
            raw = raw.replace(b"Cortex-M4 queue demo | QEMU STM32F407 only", b"STM32F407ZG hardware")
            raw = raw.replace(b"QEMU STM32F407 simulation only", b"STM32F407ZG hardware")
            if f1:
                raw = raw.replace(b"STM32F407ZG",ident).replace(b"cortex-m4", b"cortex-m3")
                raw = raw.replace(b"arm.target.fpu.abi.hard", b"arm.target.fpu.abi.soft")
                raw = re.sub(rb'(?m)^ +<option .*name="FPU Type".*\n', b"", raw)
                if b"fpv4" in raw or b"cortex-m4" in raw:
                    raise ValueError("Cannot select Cortex-M3 compiler settings.")
        elif rel == ".settings/org.eclipse.cdt.core.prefs":
            # Studio inherits the selected toolchain path from the build process.
            raw = b"eclipse.preferences.version=1\n"
        elif rel == ".settings/projcfg.ini":
            values = {"board_name": plan["board"], "chip_name": target["id"],
                      "hardware_adapter":"", "project_base_rtt_bsp":"false",
                      "project_name":name, "output_project_path":dest.as_posix()}
            lines = ["#RT-Thread Studio Project Configuration"]
            for row in raw.decode("utf-8-sig").splitlines():
                k, sep, v = row.partition("=")
                if sep and k != "qemu_supported_board":
                    lines.append(k+"="+values.get(k,v))
            raw = ("\n".join(lines)+"\n").encode("utf-8")
        elif rel == "board/link.lds":
            raw = _linker(raw, plan)
        elif rel == "rtconfig.h":
            raw = (b"/* RT-Thread 5.2.1 standard, STM32F407ZG hardware.\n"
                   b" * SPDX-License-Identifier: Apache-2.0\n */\n" + raw[raw.index(b"#ifndef RT_CONFIG_H__"):])
            raw = raw.replace(b'"uart1"', ('"'+plan["console"]+'"').encode("ascii"))
            if f1:
                raw = raw.replace(b"STM32F407ZG",ident).replace(b"ARCH_ARM_CORTEX_M4",b"ARCH_ARM_CORTEX_M3")
            if plan["settings"]["uart_tx"]:
                raw = raw.replace(b'#define RT_USING_CONSOLE', b'#define BSP_USING_UART1\n#define RT_USING_CONSOLE')
        files[rel] = raw
    if f1:
        for filename, digest in PORT_HASHES.items():
            raw = core.under(root/"board_templates"/"cortex-m3"/filename, root).read_bytes()
            if _hash(raw) != digest:
                raise ValueError("Cortex-M3 port mismatch: "+filename)
            files["rt-thread/libcpu/arm/cortex-m3/"+filename] = raw
    for filename, digest in TEMPLATE_HASHES.items():
        raw = core.under(root/"board_templates"/filename, root).read_bytes().replace(b"\r\n", b"\n")
        if _hash(raw) != digest:
            raise ValueError("Hardware template mismatch: "+filename)
        files[("applications/" if filename=="main.c" else "board/")+filename] = raw
    files["board/board.h"] = _header(name, plan)
    files["board/profile.json"] = _json(dict(plan,project=name))
    files["README.md"] = _readme(name, plan)
    return files


def _check_name(name):
    if (type(name) is not str or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,39}", name) or
            re.fullmatch(r"(?i)CON|NUL|PRN|AUX|COM[1-9]|LPT[1-9]|RTT_QueueDemo", name)):
        raise ValueError("Use a fresh 2..40 character project name, starting with an ASCII letter.")


def _registry(core, project):
    for path in (core.HERE/"state", core.HERE/"state"/"board-projects", core.PROJECTS):
        if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_dir()):
            raise ValueError("Unexpected hardware registration or project directory.")
    return core.HERE/"state"/"board-projects"/(project+".json")


def _check_free(core, name, dest, record):
    state = core.HERE/"state"
    paths = (dest, record, state/"sim-projects"/(name+".json"), state/(name+"-Debug.json"),
             state/"source-history"/name, core.LOGS/"projects"/name, core.LOGS/("build-"+name+"-Debug.log"),
             *(ws/".metadata/.plugins/org.eclipse.core.resources/.projects"/name
               for ws in (core.HEADLESS,core.DESKTOP)))
    if any(os.path.lexists(path) for path in paths):
        raise FileExistsError("An existing project, workspace registration or retained record uses this name.")


def _unchanged(folder, files):
    current = set()
    parents = {folder/Path(rel).parent for rel in files}
    for path in folder.rglob("*"):
        if path.is_symlink() or path.is_junction():
            return False
        if path.is_dir():
            if not any(path == p or path in p.parents for p in parents):
                return False
        else:
            rel = path.relative_to(folder).as_posix()
            if rel not in files or path.stat().st_size != len(files[rel]) or path.read_bytes() != files[rel]:
                return False
            current.add(rel)
    return current == set(files)


def create(name, chip, board, settings=None, apply=False, expected_sha256="", *, _require_idle=False):
    """Preview or atomically publish a *new* project. Never overwrite or program hardware."""
    import studio_core as core
    _check_name(name)
    plan = validate(chip, board, settings)
    if type(apply) is not bool or not isinstance(expected_sha256, str):
        raise ValueError("Use a boolean apply and a text plan digest.")
    record = _registry(core, name)
    parent = core.PROJECTS.resolve(strict=True)
    dest = parent/name
    if dest.resolve().parent != parent:
        raise ValueError("Project must be a direct child of Projects.")
    _check_free(core, name, dest, record)
    files = _template(core, name, dest, plan)
    hashes = {key:_hash(value) for key,value in files.items()}
    digest = _hash(_json({"project": name, "path":str(dest), "files":hashes}))
    if (apply or expected_sha256) and expected_sha256.lower() != digest:
        raise ValueError("Preview the same hardware plan first and provide its plan_sha256 as expected_sha256.")
    result = dict(plan, applied=False, plan_sha256=digest, project=name, path=str(dest),
                  file_count=len(files), desktop_imported=False, simulation_only=False)
    if (chip, board) != (plan["chip"], plan["board"]):
        result["input"] = {"chip": chip, "board": board}
    if not apply:
        return dict(result, next_step=(
            "核对目标与引脚，获准创建后使用相同的 name、chip、board、settings 再次调用 "
            f'studio_create_board，传 apply=true 和 expected_sha256="{digest}"。'))
    registration = {"path":str(dest), "project":name, "profile":plan["profile"], "plan_sha256":digest,
                    "critical":{key:hashes[key] for key in CRITICAL}}
    with core.exclusive(), tempfile.TemporaryDirectory(dir=parent,prefix=".board-") as temp:
        staged = Path(temp)/name
        for rel,raw in files.items():
            target = core.under(staged/rel, staged)
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open("xb") as stream:
                stream.write(raw)
        if not _unchanged(staged, files):
            raise RuntimeError("Incomplete hardware project copy.")
        record.parent.mkdir(parents=True, exist_ok=True)
        _check_free(core, name, dest, _registry(core,name))
        def still_publishable():
            same = _unchanged(staged, files)
            if _require_idle:
                core._require_idle(core.HEADLESS)
            return same

        if _require_idle:
            core._require_idle(core.HEADLESS)
        core.publish_directory(staged, dest, verify=still_publishable)
        try:
            info = core.project_info(name)
            if not info["rtt_nature"] or "Debug" not in info["configurations"]:
                raise ValueError("Invalid generated Studio project.")
            with tempfile.TemporaryDirectory(dir=record.parent) as state_tmp:
                pending = Path(state_tmp)/record.name
                pending.write_bytes(_json(registration))
                pending.rename(record)
        except Exception:
            if not os.path.lexists(record) and _unchanged(dest, files):
                dest.rename(staged)
            raise
    return dict(result, applied=True,
                next_step=f"studio_build(project='{name}', configuration='Debug', rebuild=false)")


def identify(project):
    """Verify the hardware profile against the registration and project bytes.

    Application code may be edited. Call core.checked_build separately for the
    current binary and *all* source inputs before considering a device write.
    """
    import studio_core as core
    _check_name(project)
    with core.exclusive():
        record = _registry(core, project)
        if (core.is_sim_project(project) or record.is_symlink() or not record.is_file() or
                record.stat().st_nlink != 1 or record.stat().st_size > 16384):
            raise ValueError("No registered hardware profile for this project.")
        obj = json.loads(record.read_bytes())
        root = Path(core.project_info(project)["path"])
        if (not isinstance(obj,dict) or obj.get("profile") not in {t["profile"] for t in TARGETS.values()} or obj.get("project") != project
                or obj.get("path") != str(root) or not isinstance(obj.get("critical"),dict)
                or set(obj["critical"]) != set(CRITICAL) or os.path.lexists(root/"board/board_sim.c")):
            raise ValueError("Project does not match its hardware registration.")
        for rel in CRITICAL:
            path = root/rel
            if (path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink() or
                    not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 512*1024):
                raise ValueError("Unexpected board file: "+rel)
            raw = path.read_bytes()
            if _hash(raw) != obj["critical"][rel]:
                raise ValueError("Board configuration changed. Review the hardware profile: "+rel)
            if rel == "board/profile.json":
                profile = json.loads(raw)
        if not isinstance(profile, dict) or profile.get("project") != project or profile.get("profile") != obj["profile"]:
            raise ValueError("Hardware profile identity mismatch.")
        plan = validate(profile.get("chip"),profile.get("board"),profile.get("settings"))
        if plan["profile"] != obj["profile"]:
            raise ValueError("Chip and board profile do not match.")
        return dict(plan, project=project, path=str(root), plan_sha256=obj["plan_sha256"])
