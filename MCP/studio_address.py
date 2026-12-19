"""Resolve Cortex-M PC / return addresses in the current checked build. Never read target memory."""
from __future__ import annotations
from pathlib import PureWindowsPath
import ntpath
import re
import studio_core as core
import project_source as source
from studio_artifacts import _arm, _check_snapshot

def _address(text):
    if not isinstance(text,str) or not re.fullmatch(r"0[xX][0-9a-fA-F]{1,8}",text):
        raise ValueError("Enter PC or LR values as 0x followed by 1 to 8 hexadecimal digits.")
    return int(text,16)

def _code(elf):
    result=[]
    for line in _arm("objdump","-h","-w",elf).splitlines():
        fields=line.split(None,7)
        if len(fields)!=8 or not fields[0].isdigit():continue
        if not {"ALLOC","CODE","CONTENTS"}.issubset(set(fields[-1].replace(","," ").split())):continue
        start,size=int(fields[3],16),int(fields[2],16)
        if size:result.append((start,start+size,fields[1][:96]))
    if not result:raise ValueError("The checked ELF has no executable sections.")
    return result

def _location(text,elf,project):
    match=re.fullmatch(r"(.+?):([1-9][0-9]{0,7})(?: \(discriminator [0-9]+\))?",text.strip())
    if not match or match[1]=="??":return None
    # Never follow a debug string on the filesystem. Normalize the spelling lexically, then
    # admit existing, in-project sources through the same policy as studio_read_source.
    raw=match[1]
    if raw.startswith(("\\\\","//")) or len(raw)>512:return None
    candidate=PureWindowsPath(ntpath.normpath(ntpath.join(str(elf.parent),raw)))
    try:
        rel=candidate.relative_to(elf.parent.parent).as_posix()
        p=source.path_for(project,rel)
        if not p.is_file():return None
        _,text=source.get_text(p)
        line=int(match[2])
        rows=text.splitlines()
        if line>len(rows):return None
        return {"path":rel,"line":line,"source":rows[line-1][:240]}
    except (ValueError,OSError,UnicodeError):return None

def resolve(addresses:list[str],project=core.DEMO,configuration="Debug",elf_sha256=""):
    """Look up at most 16 observed code addresses. Do not guess the callsite from LR."""
    if not isinstance(addresses,list) or not 1<=len(addresses)<=16:
        raise ValueError("Provide 1 to 16 hexadecimal PC or LR values.")
    numbers=[_address(n) for n in addresses]
    if not isinstance(elf_sha256,str) or (elf_sha256 and not re.fullmatch(r"[\da-fA-F]{64}",elf_sha256,re.ASCII)):
        raise ValueError("Provide a complete SHA-256 digest for the image.")
    with core.exclusive():
        elf,meta=core.checked_build(project,configuration)
        sha=meta["elf_hashes"][elf.name]
        if elf_sha256 and elf_sha256.lower()!=sha:
            raise ValueError("The PC/LR sample belongs to a different image. Select the matching build.")
        code=_code(elf)
        rows=[]
        valid={}
        for n in numbers:
            addr=n & 0xfffffffe
            section=next((s for a,b,s in code if a<=addr<b),None)
            row=dict(input=f"0x{n:08x}",lookup=f"0x{addr:08x}",section=section,
                     thumb_bit_cleared=bool(n&1),status="outside_code",function=None,location=None)
            if section is not None:valid.setdefault(addr,[]).append(row)
            rows.append(row)
        if valid:
            out=_arm("addr2line","-f","-C","-e",elf,*(f"0x{a:08x}" for a in valid)).splitlines()
            if len(out)!=len(valid)*2:raise RuntimeError("Unexpected response from Studio addr2line.")
            for i,bucket in enumerate(valid.values()):
                name,file=out[2*i:2*i+2]
                func=name[:180] if name not in ("??","") else None
                loc=_location(file,elf,project)
                for item in bucket:
                    item.update(function=func,location=loc,status=("source" if loc else "symbol_only" if func else "no_debug_info"))
        _check_snapshot(project,configuration,elf,meta)
        return {"ok":True,"project":project,"configuration":configuration,"elf_sha256":sha,
                "supplied_elf_hash_matched":bool(elf_sha256),"resolved_lines":sum(r["status"]=="source" for r in rows),
                "rows":rows,"note":"按当前已校验的 Arm ELF 查询，清除 Thumb 地址最低位。LR 可能是返回标志或返回地址，未推断调用指令。仅给出允许读取的工程内源码行，行号不能单独确认故障原因。"
                       +("" if elf_sha256 else " 未传入采样对应的固件摘要，请先核对程序版本。")}
