"""Deliberately narrow ST-LINK path for the generated F407ZG hardware project.

The serial interfaces are re-exported here. No Python package or user command is
executed on behalf of the target. Preview never calls a debugger or opens a port.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess as sp
from tempfile import TemporaryDirectory
import time

import studio_catalog as catalog
import studio_core as core
from studio_serial import serial, read_capture


# The Studio folder name alone is insufficient. The older 1.6.0 ZIP contains
# a different programmer (2.7.0); some existing installations were updated in place.
_STLINK = "repo/Extract/Debugger_Support_Packages/STMicroelectronics/ST-LINK_Debugger"
_PROGRAMMER = "bin/STM32_Programmer_CLI.exe"
_LEGACY = "060d36144b98f3b20bbc6fec39f6a85daa03e17e35bb12222adae7abe531ef60"
# RT-Thread-Studio/sdk-debuger-stlink tag v2.11.0, tools/ directory.
_FILES = {
    _PROGRAMMER: "e7e5c7ff2ebe20e41026dac527d0a5230f1575ed00ac93635b6f33ed19779076",
    "bin/libgcc_s_seh-1.dll": "48b9024d668d122c6133ad925e0313fa3b247aacd9c6eb9484c4d706fcb11f59",
    "bin/libstdc++-6.dll": "68b3a8f4851159bc6bde36d1a5e389f274ded9594237ec0756be6571a8812322",
    "bin/libwinpthread-1.dll": "93fd9e65f09aac10b031d64c187e6eea0e0bc23636357ce218c9bbd4b42f2aa8",
    "bin/Qt5Core.dll": "256c4098e065d82724803dfd4f16294328e484a4232cb210f70b1fd477e86835",
    "bin/Qt5SerialPort.dll": "b86d951ba9730e701938b5fe3d43dabe5f3b92e8642429691e8c0d13f58a8564",
    "bin/Qt5Xml.dll": "efddabd933a53fadddd6e99e157ef9f3fb461ad6894a8634faa9d58349828608",
    "bin/STLinkUSBDriver.dll": "89a1b067d5f8d4a1108dfa92ae3ea83a9766ba082a20c53ea97734b0b5684cdd",
    "bin/FlashLoader/0x413.stldr": "6c747cac767865cfd7eab504d8c6fef23a602679828d2a18e244764c69bfdd60",
    "Data_Base/STM32_Prog_DB_0x413.xml": "4e52d2810ec92bc10cd1894fc01b24ae2ce8827bb82044bbf157541de39a5b7b",
}
_FLASH = 0x08000000
_VECTORS = 16 + 82  # The hardware startup template assigns every external interrupt.
# End offsets, exclusive, in KiB. Keep the last sector untouched even on large images.
# RM0090, embedded Flash memory and device electronic signature.
_ENDS = tuple(k*1024 for k in (16, 32, 48, 64, 128, 256, 384, 512, 640, 768, 896, 1024))
_LIFETIME = 300
_HEX24 = re.compile(r"[0-9A-Fa-f]{24}")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _programmer():
    result = dict(ready=False, version=None, package=None, reason="missing", sha256=None)
    issues = []
    for package in ("2.11.0", "1.6.0"):
        name = _PROGRAMMER
        try:
            root = catalog._path(core.IDE, f"{_STLINK}/{package}/tools")
            cli = catalog._path(root, _PROGRAMMER)
            if not cli.is_file():
                if root.parent.exists():
                    issues.append(dict(package=package, file=name, reason="missing"))
                continue
            for name, digest in _FILES.items():
                path = catalog._path(root, name)
                if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 32*1024**2:
                    issues.append(dict(package=package, file=name, reason="missing_or_invalid"))
                    continue
                current = core.file_sha256(path)
                if name == _PROGRAMMER and current == _LEGACY:
                    result.update(version="2.7.0", package=package, reason="legacy_2.7.0", sha256=current)
                    issues.append(dict(package=package, file=name, reason="legacy_2.7.0"))
                    break
                if current != digest:
                    issues.append(dict(package=package, file=name, reason="different"))
            else:
                if any("bin/"+p.name not in _FILES for p in cli.parent.glob("*.dll")):
                    issues.append(dict(package=package, file="bin", reason="unexpected_library"))
                if any(row["package"] == package for row in issues):
                    result = dict(ready=False, version=None, package=package, reason="unverified_package", sha256=None)
                    continue
                verified = dict(ready=True, version="2.11.0", package=package, reason=None,
                                sha256=_FILES[_PROGRAMMER], checked_files=len(_FILES))
                if issues:
                    verified["issues"] = issues
                return cli, verified
        except (OSError, ValueError):
            issues.append(dict(package=package, file=name, reason="unreadable"))
            result = dict(ready=False, version=None, package=package, reason="unverified_package", sha256=None)
    if issues:
        result["issues"] = issues
    return None, result


def programmer_status():
    """Identify the local debugger by files. Does not run it or enumerate probes."""
    return _programmer()[1]


def _flash_image(data):
    """Build a bounded flat image directly from the ELF32 little-endian ARM PT_LOADs."""
    if (len(data) < 52 or data[:7] != b"\x7fELF\x01\x01\x01"
            or struct.unpack_from("<HHI", data, 16) != (2, 40, 1)):
        raise ValueError("Expected a little-endian Arm ELF32 executable.")
    entry, offset = struct.unpack_from("<II", data, 24)
    size, count = struct.unpack_from("<HH", data, 42)
    if size != 32 or not 1 <= count <= 32 or offset < 52 or offset+size*count > len(data):
        raise ValueError("Invalid ELF program headers.")
    segments = []
    code_ranges = []
    for i in range(count):
        kind, pos, vma, lma, n, mem, flags, _ = struct.unpack_from("<8I", data, offset+i*size)
        if kind != 1:
            continue
        ram = (0x20000000 <= vma and vma+mem <= 0x20020000) or (0x10000000 <= vma and vma+mem <= 0x10010000)
        rom = _FLASH <= vma == lma and vma+mem <= _FLASH+_ENDS[-2]
        if n > mem or not (ram or rom):
            raise ValueError("Load segment outside the supported F407ZG memory map.")
        if not n:
            continue
        if pos+n > len(data) or lma < _FLASH or lma+n > _FLASH+_ENDS[-2]:
            raise ValueError("Unsupported Flash range. The last sector must stay untouched.")
        if rom and (flags & 1):
            code_ranges.append((vma, vma+n))
        segments.append((lma-_FLASH, pos, n))
    if not segments or min(segments)[0] or min(segments)[2] < _VECTORS * 4:
        raise ValueError("Missing F407ZG vector table at the supported origin.")
    image = bytearray()
    for start, pos, n in sorted(segments):
        if start < len(image):
            raise ValueError("Overlapping load segments cannot be programmed.")
        image.extend(b"\0" * (start-len(image)))
        image.extend(data[pos:pos+n])
    vectors = struct.unpack_from(f"<{_VECTORS}I", image)
    if not 0x20000000 < vectors[0] <= 0x20020000 or vectors[0] % 8 or vectors[1] != entry:
        raise ValueError("Invalid F407ZG stack or Thumb reset vector.")
    for index, target in enumerate(vectors[1:], 1):
        if index in (7, 8, 9, 10, 13) and target == 0:
            continue
        address = target & ~1
        if (not target & 1 or address < _FLASH + 4*_VECTORS or
                not any(lo <= address and address+2 <= hi for lo,hi in code_ranges)):
            raise ValueError("Invalid F407ZG interrupt vector "+str(index))
    return bytes(image)


def _plan(project, chip, board, serial_no, configuration):
    if configuration != "Debug" or not core.SAFE_NAME.fullmatch(project) or core.is_sim_project(project):
        raise ValueError("Only a generated F407ZG hardware Debug build can be programmed. QEMU is excluded.")
    from studio_board import identify
    identity = identify(project)
    if (identity.get("ok") is not True or identity.get("hardware_only") is not True
            or identity.get("profile") != "stm32f407zg-v1" or identity.get("project") != project
            or chip not in ("STM32F407ZG", "STM32F407ZGT6") or chip != identity["chip"]
            or board not in ("custom-f407zg", "STM32F407-ATK-EXPLORER") or board != identity["board"]):
        raise ValueError("Board and exact chip must match the registered hardware project.")
    elf, meta = core.checked_build(project, configuration)
    if elf.stat().st_size > 32*1024**2:
        raise ValueError("ELF exceeds the 32 MiB limit.")
    data = elf.read_bytes()
    elf_sha = _digest(data)
    if meta.get("schema") != 2 or meta["elf_hashes"].get(elf.name) != elf_sha:
        raise ValueError("The ELF changed since the checked build.")
    binary = _flash_image(data)
    cli, status = _programmer()
    last = next(i for i, end in enumerate(_ENDS) if len(binary) <= end)
    fields = dict(project=project, configuration=configuration, chip=chip, board=board,
                  settings=identity["settings"], programmer=status, connection="ST-LINK/SWD",
                  probe_suffix=serial_no[-4:], probe_sha256=_digest(serial_no.encode("ascii")),
                  elf_sha256=elf_sha, input_sha256=meta["input_hash"], binary_sha256=_digest(binary),
                  binary_bytes=len(binary), origin="0x08000000", erase_sectors=list(range(last+1)),
                  erase_through=f"0x{_FLASH+_ENDS[last]-1:08X}", reset_after_verify=True)
    fields["plan_sha256"] = _digest(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("ascii"))
    return fields, binary, cli


class _ProgrammerError(Exception):
    """Small local classification. Never echo CLI output, UID, or absolute paths on failure."""


def _run(cli, args, timeout):
    env = os.environ.copy()
    for key in list(env):
        if key.upper().startswith(("QT_", "QML")):
            del env[key]
    env["PATH"] = os.pathsep.join((str(cli.parent), os.path.join(env.get("SystemRoot", r"C:\Windows"), "System32")))
    try:
        proc = sp.run([str(cli), *args], cwd=cli.parent, stdin=sp.DEVNULL,
                      stdout=sp.PIPE, stderr=sp.STDOUT, timeout=timeout,
                      creationflags=core.NO_WINDOW, env=env, shell=False)
    except sp.TimeoutExpired as exc:
        raise _ProgrammerError("programmer_timeout") from exc
    except OSError as exc:
        raise _ProgrammerError("programmer_io") from exc
    text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", core.decode(proc.stdout)).replace("\r", "\n")
    if proc.returncode or re.search(r"(?im)^\s*(?:Error\s*:|Fatal\b)|\bfailed\b", text):
        if re.search(r"(?i)no st-link|st-link not found|no probe", text):
            raise _ProgrammerError("probe_not_found")
        if re.search(r"(?i)no target|cannot connect|unable to connect", text):
            raise _ProgrammerError("target_not_found")
        if re.search(r"(?i)protect|secured", text):
            raise _ProgrammerError("target_protected")
        raise _ProgrammerError("programmer_failed")
    return text


def _check_connection(text, serial_no):
    # DEV_ID 0x413 also covers F405, F415 and F417. An operator still has to
    # check the physical marking and board. Never infer an exact suffix here.
    def fields(key):
        return [x.strip().upper() for x in re.findall(r"(?im)^[ \t]*"+key+r"[ \t]*:([^\n]*)", text)]

    if fields("ST-LINK SN") != [serial_no]:
        raise _ProgrammerError("probe_mismatch")
    ids = fields("Device ID")
    if len(ids) != 1 or not re.fullmatch(r"0X0*413", ids[0]):
        raise _ProgrammerError("device_family_mismatch")
    sizes = fields("Flash size")
    if len(sizes) != 1 or not re.fullmatch(r"(?:1(?:\.0+)?\s*M|1024(?:\.0+)?\s*K)B(?:YTES?)?", sizes[0]):
        raise _ProgrammerError("flash_size_mismatch")


def _read_target(cli, serial_no, folder):
    # UID in address order (12 bytes). HOTPLUG requests a connection without a reset.
    target = folder/"device.bin"
    text = _run(cli, ["-c", "port=SWD", "sn="+serial_no, "mode=HOTPLUG",
                      "-u", "0x1FFF7A10", "12", str(target)], 25)
    _check_connection(text, serial_no)
    if not target.is_file() or target.is_symlink() or target.stat().st_size != 12:
        raise _ProgrammerError("target_uid_missing")
    uid = target.read_bytes().hex().upper()
    if uid in ("00"*12, "FF"*12) or not _HEX24.fullmatch(uid):
        raise _ProgrammerError("target_uid_invalid")
    return uid


def _program(cli, serial_no, path):
    # Only this fixed-address flat image. No erase-all, option-byte, unlock or free-form command.
    text = _run(cli, ["-c", "port=SWD", "sn="+serial_no, "mode=NORMAL",
                      "-w", str(path), "0x08000000", "-v", "-rst"], 100)
    _check_connection(text, serial_no)
    low = text.lower()
    done = low.find("file download complete")
    verified = low.find("download verified successfully")
    if done < 0 or verified < done:
        raise _ProgrammerError("verification_unconfirmed")
    if not re.search(r"(?:software|system)\s+reset\s+is\s+performed", low[verified:]):
        raise _ProgrammerError("reset_unconfirmed")


def _receipt(plan):
    return catalog._path(core.HERE, "state/flash-probes/"+plan["plan_sha256"]+".json")


def _consume(plan, expected_uid):
    ticket = _receipt(plan)
    if not ticket.is_file() or ticket.stat().st_nlink != 1 or ticket.stat().st_size > 1024:
        raise ValueError("Call studio_flash with action=probe first.")
    doc = json.loads(ticket.read_bytes())
    stamp = doc.get("time") if isinstance(doc, dict) else None
    if (type(stamp) is not int or not 0 <= time.time()-stamp <= _LIFETIME
            or doc.get("plan") != plan["plan_sha256"]
            or doc.get("uid") != _digest(expected_uid.encode("ascii"))):
        raise ValueError("Missing, spent, expired or mismatched probe. Reconfirm the physical target.")
    # A timeout or partial erase is not safe to retry automatically.
    core.atomic_data(ticket, {"spent": True})


def flash(project, chip, board, probe_serial, action="preview", expected_sha256="",
          expected_uid="", confirm=False, configuration="Debug"):
    """Offline preview, user-authorized SWD probe, then separate one-use programming."""
    if action not in ("preview", "probe", "program") or type(confirm) is not bool:
        raise ValueError("Choose preview, probe or program and use a Boolean confirm.")
    if not isinstance(probe_serial, str) or not _HEX24.fullmatch(probe_serial):
        raise ValueError("Pass the exact 24-hex-digit ST-LINK probe serial number.")
    serial_no = probe_serial.upper()
    if action == "preview":
        if confirm or expected_sha256 or expected_uid:
            raise ValueError("Preview accepts no confirmation, plan hash or UID.")
    elif not confirm or not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
        raise ValueError("Obtain user approval for this action. Pass confirm=true and the preview plan_sha256.")
    if action == "program":
        if not isinstance(expected_uid, str) or not _HEX24.fullmatch(expected_uid):
            raise ValueError("Use the exact target_uid from the authorized probe operation.")
        expected_uid = expected_uid.upper()
    elif expected_uid:
        raise ValueError("Only program accepts expected_uid.")
    with core.exclusive():
        plan, binary, cli = _plan(project, chip, board, serial_no, configuration)
        warnings = [
            "仅适用已核对的实板。0x413 和 1 MiB 只能核对系列与容量。请按芯片丝印、板型、供电、引脚及探针序列号确认目标。",
            "探测会连接 SWD。编程将从 0x08000000 覆盖相关整扇区，可能清除原有引导程序和数据。请先独立备份。",
            "仅在用户明确同意相应动作后执行。探测与编程使用独立连接，请勿更换目标。编程后自动复位，运行效果需另验。",
        ]
        if plan["settings"].get("pwm_pin"):
            warnings.append("固件上电会配置 PWM。请于编程前断开执行器或确保负载处于安全状态。")
        result = dict(plan, action=action, ready=bool(cli), hardware_accessed=False,
                      program_attempted=False, programmed=False, verified=False, notes=warnings)
        if cli is None:
            return dict(result, ok=False, reason="programmer_unavailable",
                        hint="需使用 Studio 内已核对的 STM32CubeProgrammer CLI 2.11.0 与配套文件。旧包 2.7.0 不受支持。")
        if action == "preview":
            return dict(result, ok=True, next_action="probe")
        if expected_sha256 != plan["plan_sha256"]:
            raise ValueError("The project, firmware, programmer or probe changed. Preview again.")
        if action == "probe":
            core.atomic_data(_receipt(plan), {"spent": True})
        else:
            _consume(plan, expected_uid)
        try:
            with TemporaryDirectory(dir=core.HERE/"state", prefix="stlink-") as work:
                folder = Path(work)
                result["hardware_accessed"] = True
                uid = _read_target(cli, serial_no, folder)
                if action == "probe":
                    core.atomic_data(_receipt(plan), {"plan": expected_sha256, "time": int(time.time()),
                                                       "uid": _digest(uid.encode("ascii"))})
                    return dict(result, ok=True, target_uid=uid, device_group="0x413", flash_kib=1024,
                                expires_seconds=_LIFETIME, next_action="program")
                if uid != expected_uid:
                    raise _ProgrammerError("target_uid_mismatch")
                file = folder/"rtthread.bin"
                with file.open("xb") as stream:
                    stream.write(binary)
                # Check again after talking to the probe. Program only the reviewed bytes.
                if (_plan(project, chip, board, serial_no, configuration) != (plan, binary, cli)
                        or file.is_symlink() or core.file_sha256(file) != plan["binary_sha256"]):
                    raise ValueError("Inputs changed while probing. Do not retry without another preview.")
                result["program_attempted"] = True
                _program(cli, serial_no, file)
                return dict(result, ok=True, programmed=True, verified=True, reset_reported=True,
                            execution_verified=False)
        except (_ProgrammerError, OSError) as exc:
            code = str(exc) if isinstance(exc, _ProgrammerError) else "local_io"
            if result["program_attempted"]:
                result.update(programmed=None, hint="写入可能已发生，当前结果未确认。请人工核查，勿自动重试。")
            else:
                result.update(hint="未启动写入。核对供电、接线、目标标记、调试器及可用驱动。")
            return dict(result, ok=False, reason=code)
