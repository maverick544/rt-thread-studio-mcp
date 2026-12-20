"""Read-only checks and a local ARM compiler probe, independent of any user project."""
from __future__ import annotations

from pathlib import Path
import os
import struct
import subprocess
import tempfile
import time

import studio_core as core
import studio_sdk_install as sdk


# Digests from sdk-toolchain-GNU-ARM-Embedded tag 5.4.1, matching sdk-catalog.json.
# Include the backend, built-in and newlib headers, assembler, linker and the
# multilib directories selected by the supported Studio board templates.
# Header list from GCC -M on _PROBE for both ABIs, including newlib's nested includes.
_REQUIRED = {
    "common": {
        "lib/gcc/arm-none-eabi/5.4.1/cc1.exe": "c3afa33e59fbbdf2aa4e29869f378bd73b746d65f3a6648ddc63b0386ee81a80",
        "lib/gcc/arm-none-eabi/5.4.1/collect2.exe": "b41606c4eae2db242c01d10e54780d39536f39307c299ad6ed3fcd4557adbf14",
        "lib/gcc/arm-none-eabi/5.4.1/liblto_plugin-0.dll": "312935a7255d41dbf835edfeb77feede296bde7459c9d1b2901b7470228e134e",
        "lib/gcc/arm-none-eabi/5.4.1/include/stdint.h": "86a7914ab7d6a18465a6fb9a7b54f945cad604fdbf3ca0d10e4e0254e0037911",
        "lib/gcc/arm-none-eabi/5.4.1/include/stddef.h": "05ac36c1f3a4afa9b66464012456b216b3d8276875916cc4ae1fa26226619039",
        "lib/gcc/arm-none-eabi/5.4.1/include/stdarg.h": "709511d7e0dae024b3dc3fb380e8c296e0898cfb977d0011777b3f311bf96c84",
        "arm-none-eabi/bin/as.exe": "ee6b984a7b964a34b447be66896887462a6ae87e78388a6da2f881df7f0a3559",
        "arm-none-eabi/bin/ld.exe": "9f63ee65da34c3d16006e9b3b420eb3620430e8a49781fe60b3c774835903dcb",
        "arm-none-eabi/include/stdint.h": "11a4d31bc87aa92addaf41231cf599f232e46ca18adfc45fed68a1bd9068b5a5",
        "arm-none-eabi/include/stdio.h": "03b685c213bfb8fb1edae4659c79f264ba86f81b41e9ee1ffe6604b4a944d417",
        "arm-none-eabi/include/machine/_default_types.h": "76569c9dcd2ede45e1e2a132824af881785b17262cc805c8094149e4bab05f9b",
        "arm-none-eabi/include/sys/features.h": "abceed1ffb9d7b4554d2ad87e557a141ea2e625ddb79a03283c8147861f31ecb",
        "arm-none-eabi/include/_newlib_version.h": "a6aed3eb1c3fb8b2c8870298714f93ec2339260fb2cb918b15a0e218e0dd9c12",
        "arm-none-eabi/include/sys/_intsup.h": "9a21dd1fc64ced961b041fbf2d84500046b5741e4a0a5924bda96a9f682df5e3",
        "arm-none-eabi/include/sys/_stdint.h": "4113f09f14e554a609b821c35ef0576b599f22253d7033e9a4401b9802ca2954",
        "arm-none-eabi/include/string.h": "88f1603b1145bee9eb7501e965e62b9c33aea5f71a176e5ec2383f1ff665d859",
        "arm-none-eabi/include/_ansi.h": "41306f6f597c4d30e3f52d445c3944dc24c8e1f00316f2537261f40979b5f598",
        "arm-none-eabi/include/alloca.h": "eb4061b04c6da32c6a8e4bc4878f2b8a23ed4470ca0f25a7f4a9ae49ea81afac",
        "arm-none-eabi/include/ctype.h": "7d0798f4c47e95e8e358a5ca33114107d16f4c8d42d16b79bdfb1285e237febd",
        "arm-none-eabi/include/errno.h": "53d288d669b43f2341048bf58bc5e6e46a5cfbe68c6d296a3b2e2f1378ac3ca8",
        "arm-none-eabi/include/machine/_endian.h": "4b886bc7fadb6712ef700478167e0b2cf921563bbf5a0f0beacb4925ff016f31",
        "arm-none-eabi/include/machine/_types.h": "44544ecbbc10c8aa58ca2da6d0617ffeee5af847af24515ab108c8218d6d92c8",
        "arm-none-eabi/include/machine/endian.h": "c9cb16333e537785dde867ed059915ef2d09661dbab7cc8b4519b646735eace4",
        "arm-none-eabi/include/machine/ieeefp.h": "b11d6680608ec2aa58f52a041d7997694071aea21748aae3e4e59221c8e8c6cf",
        "arm-none-eabi/include/machine/stdlib.h": "43552e520d412993325ba62cb496839cd03fd46b0df67149a5ccbe1b95c45fdd",
        "arm-none-eabi/include/machine/types.h": "2979fad7fe3ef1fc01bd06640841114f0a0f3b5d33ada20e35a2bd38c27a4931",
        "arm-none-eabi/include/newlib.h": "6194f2ef59a69e798248c635b8d898308ee6b20559e0768472ce4ed405efcb1b",
        "arm-none-eabi/include/stdlib.h": "43cbb4d005b6ca8980818faea34790d12cbec0ca1cf9a541508fb016e2c0f99f",
        "arm-none-eabi/include/sys/_locale.h": "adc8e11513e5f83a0c73ac641c256815b0aa6cc8a09a43d2c97b1ee79db9f154",
        "arm-none-eabi/include/sys/_sigset.h": "16e78626ff97ef85ec70ba9898082fccf70b741b0c6586c57e4421fc60b9a07d",
        "arm-none-eabi/include/sys/_timespec.h": "5441000af785218d81879835ed0531582fb9723e01f478533e13a174389763bf",
        "arm-none-eabi/include/sys/_timeval.h": "7ce0f145b07ef9fbf8e23af8691eeaeae055a67e1ce5b04bdc7d4962a1a8f6d8",
        "arm-none-eabi/include/sys/_types.h": "e96c21453e427d876b8faf416460dcb808ad68ababacaecece39438250c87ee1",
        "arm-none-eabi/include/sys/cdefs.h": "32e313b4f2ff67250ff9770800665388e6d6986630db393b2ce7d5772057b2c6",
        "arm-none-eabi/include/sys/config.h": "b8b0b44618edbead26d51b7c3a7bdb6bc2f3a27b5eb0d069ceb5994b720d033b",
        "arm-none-eabi/include/sys/errno.h": "3c1be288bc1d4993cfbf90e85104126b9566647aeeee0adf47c67d67518183dc",
        "arm-none-eabi/include/sys/lock.h": "43587d2d60a176cf6ad5117dd9515246e207398ffdf8fc52bbc0d9435f215152",
        "arm-none-eabi/include/sys/reent.h": "269a83442d2f212851c6cc0482868d4c281934fc8300beedd2f093483ef24d1a",
        "arm-none-eabi/include/sys/select.h": "4323076f5be60e86b7c4da7fe6828c6126b5840c4e262cddb7e5bf107ae35ab0",
        "arm-none-eabi/include/sys/stdio.h": "385274f6dab269e62eaf01958ffda157098cab7c78ecec8f73d8e801af9527f6",
        "arm-none-eabi/include/sys/string.h": "b7164ee36ccb0a08bc27c7e381ea417c97d8c3fd3157de62b75d2a6bf7a0a589",
        "arm-none-eabi/include/sys/timespec.h": "c2c2dfdcf9deacccb8919ff633f212afa455e4779a2d12c47b9afa0eff7d73c1",
        "arm-none-eabi/include/sys/types.h": "88dd56d1aa6393d7d4b3faa497f141e0f81113a832adf6a7a23c0bac3564b8a1",
    },
    "armv7-m": {
        "lib/gcc/arm-none-eabi/5.4.1/armv7-m/libgcc.a": "504183bf4d2b56bfee504574eb1b1b9031592040bde6f9fea460794d135618cb",
        "arm-none-eabi/lib/armv7-m/libc.a": "bf791f1d20ff1042add7388d6b95f3bb212949b65dc16d87615880bb936b053e",
        "arm-none-eabi/lib/armv7-m/libc_nano.a": "d144f97fa80f71e8cc0015870d8881d8c1204b5a0a490d4d3292b199999885b0"
    },
    "armv7e-m/fpu": {
        "lib/gcc/arm-none-eabi/5.4.1/armv7e-m/fpu/libgcc.a": "37d144e4e6330799bd7374af6983407df9740d02cdf1d7fee970226cb0deb5ca",
        "arm-none-eabi/lib/armv7e-m/fpu/libc.a": "5e27769f699c68fcad40e7b9c113dd22d88646c66688d4d97bd0f3faa28e40b5",
        "arm-none-eabi/lib/armv7e-m/fpu/libc_nano.a": "7b7d296e2fa7da6ce233473940df2c9d1793edec0c3ab5b5eccb393bc595e3c4"
    }
}
_FLAGS = {
    "armv7-m": ("-mcpu=cortex-m3", "-mthumb", "-mfloat-abi=soft"),
    "armv7e-m/fpu": ("-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=hard", "-mfpu=fpv4-sp-d16"),
}
# Require real newlib and libgcc symbols. The resulting ELF is never executed.
_PROBE = b"""#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <ctype.h>
#include <errno.h>
static volatile uint64_t number = 25, divisor = 3;
char buffer[10];
void _start(void) {
    memcpy(buffer, "probe", 6);
    number /= divisor;
}
"""
_STEPS = (
    ("compile", ("-S", "-fno-builtin", "probe.c", "-o", "probe.s")),
    ("assemble", ("-c", "probe.s", "-o", "probe.o")),
    ("link", ("-nostdlib", "-Wl,-e,_start", "-Wl,-Ttext=0x08000000", "probe.o",
              "-lc_nano", "-lgcc", "-o", "probe.elf")),
)


def _multilib(chip):
    import studio_board
    board = studio_board.TARGETS.get(chip.strip().upper())
    if board:
        return "armv7e-m/fpu" if board["id"] == "STM32F407ZG" else "armv7-m"
    return None


def _path_risks(root):
    # This GCC locates its subprograms *before* Windows normalizes the ".."
    # segments. A short path to an existing file can still fail at execution.
    prefix = root.as_posix() + "/bin/../lib/gcc/arm-none-eabi/5.4.1/"
    problems = []
    for child in ("cc1.exe", "collect2.exe", "liblto_plugin-0.dll", "../../../../arm-none-eabi/bin/as.exe",
                  "../../../../arm-none-eabi/bin/ld.exe"):
        full = prefix + child
        try:
            length = len(full.encode("mbcs", errors="strict"))
        except UnicodeEncodeError:
            problems.append({"file": Path(child).name, "reason": "encoding"})
            continue
        if length >= 260:
            problems.append({"file": Path(child).name, "reason": "expanded_path", "bytes": length})
    return problems


def compiler_status(chip=""):
    """Check pinned compiler files without starting any executable or modifying state."""
    target = _multilib(chip)
    profiles = [target] if target else list(_FLAGS)
    missing, mismatched, risks, signatures = [], [], [], {}
    try:
        package = sdk.catalog()["packages"]["gcc"]
        root = sdk.install_path(package)
        if root / "bin/arm-none-eabi-gcc.exe" != core.tool_paths(())["gcc"]:
            raise ValueError("unexpected compiler location")
        risks = _path_risks(root)
        expected = {**package["markers"], **_REQUIRED["common"]}
        for abi in profiles:
            expected.update(_REQUIRED[abi])
        for name, digest in expected.items():
            try:
                file = sdk._marker(root, name)
                if not file.is_file():
                    missing.append(name)
                elif not 0 < file.stat().st_size <= 256 * sdk.BLOCK:
                    mismatched.append(name)
                else:
                    actual = core.file_sha256(file)
                    signatures[name] = actual
                    if actual != digest:
                        mismatched.append(name)
            except (OSError, ValueError):
                mismatched.append(name)
    except (OSError, ValueError, KeyError):
        mismatched.append("compiler_location")
    files_ok = not (missing or mismatched)
    if not files_ok:
        hint = "编译工具链缺件或与锁定版本不同。请核对 missing、mismatched，通过 Studio SDK 管理器修复。"
    elif risks:
        hint = "文件存在，旧版 GCC 可能无法定位子程序。请优先使用短英文 IDE 路径，可用 deep=true 实测。"
    else:
        hint = "编译工具链文件检查已通过，尚未实测编译。"
    return {"ready": files_ok and not risks, "files_ok": files_ok, "profiles": profiles,
            "checked": len(signatures), "missing": missing, "mismatched": mismatched,
            "path_risk": bool(risks), "path_diagnostics": risks, "compiler_verified": False,
            "fingerprint": sdk.digest(signatures), "hint": hint}


def _diagnose(stage, stderr, risk):
    lower = stderr.lower()
    if risk and (b"createprocess" in lower or b"liblto_plugin" in lower or b"cannot find" in lower):
        return "path_resolution", "子程序或插件文件存在，但 GCC 无法定位。优先核对 IDE 的实际路径长度。"
    if b"liblto_plugin" in lower:
        return "compiler_plugin", "GCC 找不到链接器插件，请核对工具链版本与路径。"
    if b"createprocess" in lower:
        return "compiler_child", "GCC 无法启动后端程序。检查工具链、路径和执行权限。"
    if b".h:" in lower or b"no include path" in lower:
        return "header", "标准头文件不可用，核对内置头文件、newlib 和 IDE 路径。"
    return {
        "compile": ("compile", "最小 C 程序编译失败，检查编译器后端和标准头文件。"),
        "assemble": ("assemble", "汇编失败，检查 ARM 汇编器和目标 CPU 参数。"),
        "link": ("link", "链接失败，检查 ld、libc_nano、libgcc 和对应的浮点 ABI。"),
    }[stage]


def _try_build(abi, risk):
    """Build a constant file with fixed flags and no project, user includes or shell."""
    gcc = core.tool_paths(("gcc",))["gcc"]
    steps = []
    temp = Path(tempfile.gettempdir()).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="rtt-check-", dir=temp) as folder:
        work = Path(folder).resolve(strict=True)
        if work.parent != temp or not work.name.startswith("rtt-check-"):
            raise ValueError("Unexpected compiler test directory.")
        (work / "probe.c").write_bytes(_PROBE)
        # Do not make a broken bundled toolchain appear to work via a system
        # compiler or user-supplied header and library overrides.
        env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "COMSPEC")}
        env.update(PATH=str(gcc.parent), TMP=str(work), TEMP=str(work))
        newlib = gcc.parent.parent / "arm-none-eabi/include"
        if len(str(newlib)) > 158:
            env["C_INCLUDE_PATH"] = str(newlib)
        for stage, args in _STEPS:
            start = time.monotonic()
            step = {"stage": stage, "ok": False}
            steps.append(step)
            try:
                result = subprocess.run([str(gcc), *_FLAGS[abi], *args], cwd=work, env=env,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE, timeout=15, creationflags=core.NO_WINDOW)
                step["exit_code"] = result.returncode
                if result.returncode:
                    step["reason"], step["hint"] = _diagnose(stage, result.stderr, risk)
                    break
                output = work / args[-1]
                if not output.is_file() or not output.stat().st_size:
                    step.update(reason="missing_output", hint="工具返回成功但未生成目标文件。")
                    break
                if stage == "link":
                    with output.open("rb") as stream:
                        header = stream.read(52)
                    if (len(header) != 52 or header[:7] != b"\x7fELF\x01\x01\x01"
                            or struct.unpack_from("<HH", header, 16) != (2, 40)):
                        step.update(reason="elf_format", hint="链接产物不是预期的 ARM ELF。")
                        break
                    step["elf_bytes"] = output.stat().st_size
                step["ok"] = True
            except subprocess.TimeoutExpired:
                step.update(reason="timeout", hint="编译自检单阶段超过 15 秒，检查工具链和本地运行环境。")
                break
            except OSError:
                step.update(reason="local_io", hint="自检无法启动工具或读取产物，检查临时目录和工具权限。")
                break
            finally:
                step["elapsed_ms"] = round(1000 * (time.monotonic() - start))
    return steps


def preflight(chip, board="", target="hardware", with_probe=False, deep=False):
    """Static by default. Opt in to a fixed, isolated compiler, assembler and linker trial."""
    import studio_environment as environment

    sdk.require(type(deep) is bool, "deep 须为布尔值。")
    request = environment._request(chip, board, target, False, with_probe)
    plan = environment.environment(chip, board, target, with_sdk=False, with_probe=with_probe, offline=True)
    abi = _multilib(request["chip"])
    issues = list(plan["blocked"])
    tools = plan.get("toolchain")
    if deep and not abi:
        issues.append("此型号没有已核验的 CPU 和 ABI 配置，不执行自检编译。")
    result = {"ok": False, "ready": False, "verified": False, "stage": "static",
              "chip": request["chip"], "chip_id": plan["chip_id"], "board": request["board"], "target": target, "deep": deep,
              "capabilities": plan["capabilities"], "candidates": plan["candidates"],
              "board_options": plan["board_options"], "toolchain": tools, "components": plan.get("components"),
              "programmer": plan.get("programmer"), "blocked": issues, "steps": [],
              "hardware_accessed": False, "flashed": False, "abi": abi,
              "scope": "仅核对基础工具和所选模板。未验证用户工程、Studio 实际构建、SDK 扩展包、仿真运行或实板。"}
    if "input" in plan:
        result["input"] = plan["input"]
    if not deep:
        result.update(ok=plan["ready"], ready=plan["ready"])
    elif abi and tools and tools["files_ok"] and not plan["target_blocked"]:
        try:
            with core.exclusive():
                # Preview readers do not hold the installation lock. Revalidate
                # before starting GCC as well as after the three build steps.
                before = compiler_status(request["chip"])
                steps = _try_build(abi, tools["path_risk"]) if before == tools else []
                after = compiler_status(request["chip"]) if steps else before
            result["steps"] = steps
            if tools != after or not steps:
                issues.append("自检期间工具链发生变化，本次结果无效。")
                result["stage"] = "changed"
                result["toolchain"] = after
            elif not steps[-1]["ok"]:
                issues.append(steps[-1]["hint"])
                tools.update(ready=False, hint=steps[-1]["hint"])
                result["stage"] = steps[-1]["stage"]
            else:
                tools.update(compiler_verified=True, hint="已完成内置最小样例的编译、汇编和链接。")
                result.update(verified=True, stage="complete", ready=plan["ready"], ok=plan["ready"])
        except (OSError, ValueError, RuntimeError):
            issues.append("自检无法完成。请核对临时目录、工具路径和后台操作。")
            result["stage"] = "local_io"
    result["next_step"] = (issues[0] if issues else
                           "最小程序已通过，仍需在实际工程中编译验证。" if result["verified"] else
                           "文件检查通过。需要验证工具链时使用 deep=true。" if abi else
                           "当前仅检查工具文件，此型号没有内置深度自检。")
    return result
