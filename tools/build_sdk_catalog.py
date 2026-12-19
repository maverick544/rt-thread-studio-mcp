"""Maintainers: build metadata from an already inspected, pinned SDK index and public ZIPs.
No network requests. Review any upstream version, template or binary change before publishing.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import zipfile

REVISION = "b27db4c1dbc1b47c6f498ef4fcb98b1563315cfd"
BOARDS = {"STM32F407-ATK-EXPLORER","STM32F407-RT-SPARK","STM32F407-ST-DISCOVERY",
          "STM32F103-ATK-WARSHIPV3","STM32F103-UNKNOWN-BLUEPILL"}
TOOLS = {"GNU_Tools_for_ARM_Embedded_Processors":("gcc","5.4.1"),
         "QEMU":("qemu","4.2.0.4"),"ST-LINK_Debugger":("stlink","2.11.0")}
MARKERS = {"gcc":["bin/arm-none-eabi-"+t+".exe" for t in
                  ("gcc","gdb","nm","addr2line","objcopy","size","objdump")],
           "qemu":["qemu-system-arm.exe"],
           "stlink":["tools/bin/STM32_Programmer_CLI.exe"]}


def package(folder, node, release, path, kind):
    m = re.fullmatch(r"https://github.com/RT-Thread-Studio/([\w.-]+)/archive/(?:refs/tags/)?([\w.-]+)\.zip",
                     release["url"])
    if not m: return None
    repo,tag = m.groups()
    archive=folder/(repo+"-"+tag+".zip")
    data={"kind":kind,"name":node["name"],"vendor":node["vendor"],"version":release["version"],
          "index":path,"repo":repo,"tag":tag,"size":archive.stat().st_size}
    with archive.open("rb") as stream:
        data["sha256"]=hashlib.file_digest(stream,"sha256").hexdigest()
    with zipfile.ZipFile(archive) as z:
        data["commit"]=z.comment.decode("ascii")
        roots={i.filename.split("/")[0] for i in z.infolist()}
        if len(roots)!=1 or not re.fullmatch("[0-9a-f]{40}",data["commit"]):
            raise ValueError(archive)
        root=data["root"]=roots.pop()
        records={}
        size=0
        files=0
        for item in z.infolist():
            if item.is_dir():continue
            rel=item.filename[len(root)+1:]
            for p in Path(rel).parents:
                if p!=Path("."):records[p.as_posix()+"/"]=""
            size+=item.file_size
            files+=1
            with z.open(item) as stream: records[rel]=hashlib.file_digest(stream,"sha256").hexdigest()
        data["tree"]=hashlib.sha256(json.dumps(records,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        data["expanded"]=size
        data["files"]=files
        if kind in ("csp","bsp"):
            markers=[k for k in records if "/" not in k and k.endswith(".yaml")]
            if len(markers)!=1:raise ValueError(archive)
            doc=z.read(root+"/"+markers[0]).decode("utf8")
            ids=sorted(set(re.findall(r"(?im)^[ \t-]*chip_name:\s*([a-z0-9_+.-]+)",doc)))
            if not ids:raise ValueError(archive)
            if kind=="bsp":
                if len(ids)!=1:raise ValueError(archive)
                data["chip"]=ids[0]
            if kind=="csp":
                data["chips"]=ids
                data["metadata_version"]=re.search(r"(?m)^version:\s*(\S+)",doc)[1]
        else:markers=MARKERS[kind]
        data["markers"]={key:records[key] for key in markers}
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index',type=Path)
    parser.add_argument('archives',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    def git(*params):
        return subprocess.check_output(['git','-C',str(args.index),*params]).decode("utf8")
    result={"sdk_index":"https://github.com/RT-Thread-Studio/sdk-index","revision":REVISION,
            "packages":{},"board_names":[],"chip_families":[]}
    paths=git("ls-tree","-r","--name-only",REVISION).splitlines()
    paths=[path for path in paths if path.endswith("/index.json") and
           ((path.startswith(("Chip_Support_Packages/","Board_Support_Packages/")) and path.count("/")==3)
            or path.startswith(("Tool_Chain/GNU_Tools_for_ARM_Embedded_Processors/","Debugger/QEMU/","Debugger/ST-Link/")))]
    import io
    body="".join(REVISION+":"+path+"\n" for path in paths).encode()
    stream=io.BytesIO(subprocess.check_output(['git','-C',str(args.index),'cat-file','--batch'],input=body))
    for path in paths:
        oid,kind,size=stream.readline().split()
        if kind!=b"blob":raise ValueError(path)
        node=json.loads(stream.read(int(size)).decode("utf-8-sig"))
        if stream.read(1)!=b"\n":raise ValueError(path)
        name=node["name"]
        if path.startswith("Board_"):
            result["board_names"].append(name)
            if name not in BOARDS:continue
            kind="bsp"
        elif path.startswith("Chip_"):
            result["chip_families"].append(name)
            kind="csp"
        elif name in TOOLS:kind=TOOLS[name][0]
        else:continue
        rel=next(x for x in node["releases"] if name not in TOOLS or x["version"]==TOOLS[name][1])
        pack=package(args.archives,node,rel,path,kind)
        if pack:
            key=kind+"-"+name.lower() if kind in ("csp","bsp") else kind
            result["packages"][key]=pack
            print(key,pack["version"],len(pack.get("chips",[])),flush=True)
    result["board_names"].sort()
    result["chip_families"].sort()
    text=json.dumps(result,indent=2,sort_keys=True,ensure_ascii=False)+"\n"
    args.output.write_bytes(text.encode("utf8"))
    print("LOCK_HASH",hashlib.sha256(text.encode()).hexdigest())


if __name__=="__main__":
    main()
