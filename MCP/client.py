"""Command line test client. Every operation is dispatched through the official MCP SDK over stdio."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
METHODS={
    "status":"studio_status","projects":"studio_projects","import":"studio_import","build":"studio_build",
    "open":"studio_open","test":"studio_test_queue","led":"studio_test_led","results":"studio_results",
    "sources":"studio_sources","read":"studio_read_source","panel":"studio_panel","sdk":"studio_sdk",
    "inspect":"studio_inspect_project","packages":"studio_packages","help":"studio_reference","pins":"studio_pinout",
    "create":"studio_create_project","find":"studio_find_source","configure":"studio_configure",
    "history":"studio_history","restore":"studio_restore_source","diagnostics":"studio_diagnostics",
    "audit":"studio_audit","firmware":"studio_firmware","debug":"studio_debug_snapshot","console":"studio_console",
    "mdk":"studio_mdk_check","startup":"studio_startup",
    "addr":"studio_addr2line","trace":"studio_trace","check":"studio_verify","report":"studio_report",
    "preflight":"studio_preflight","resources":"studio_resources","snapshots":"studio_snapshot","job":"studio_sdk_job"
}

def arguments(op,opt):
    if op=="preflight":
        return dict(chip=opt.chip,board=opt.board,target=opt.target,deep=opt.deep,with_probe=opt.with_probe)
    if op=="job":
        return dict(job_id=opt.job_id,name=opt.name or "")
    params={} if op in ("status","projects","sdk","create") else {"project":opt.project}
    if op=="resources":params.update(configuration=opt.configuration,capture_id=opt.capture_id,export=opt.export)
    if op=="snapshots":
        params.update(action=opt.snapshot_action,snapshot_id=opt.snapshot_id,apply=opt.apply,expected_sha256=opt.expected_sha256)
        if opt.limit is not None:params["limit"]=opt.limit
    if op in ("build","inspect","diagnostics","audit","firmware","addr","startup"): params["configuration"]=opt.configuration
    if op in ("sdk","packages","help","find"): params["query"]=opt.query
    if op in ("read","history","restore"): params["path"]=opt.path
    if op in ("build","check"): params["rebuild"]=opt.rebuild
    if op=="check": params["report"]=opt.report
    if op=="report": params["capture"]=not opt.reuse_trace
    if op=="panel": params["action"]=opt.action
    if op=="sources": params["area"]=opt.area or "applications"
    if op=="find": params.update(area=opt.area or "all",case_sensitive=opt.case_sensitive,whole_word=opt.whole_word)
    if op=="read": params.update(start=opt.start,lines=opt.lines)
    if op=="import": params["desktop"]=opt.desktop
    if op=="create": params.update(name=opt.name,apply=opt.apply)
    if op=="configure": params.update(setting=opt.setting,value=opt.value,expected_sha256=opt.expected_sha256,apply=opt.apply)
    if op=="restore": params.update(revision=opt.revision,expected_sha256=opt.expected_sha256,apply=opt.apply)
    if op=="firmware": params.update(action="export" if opt.export else "analyze")
    if op=="addr": params.update(addresses=opt.address,elf_sha256=opt.elf_sha256)
    if op=="debug": params.update(breakpoint=opt.breakpoint,step=opt.step)
    if op=="console": params.update(commands=opt.command,include_text=opt.include_text)
    if op=="trace": params.update(duration_ms=opt.duration_ms,interval_ms=opt.interval_ms)
    if op in ("sdk","packages","help","pins","find","sources","history","diagnostics","audit","firmware","mdk","startup") and opt.limit is not None:
        params["limit"]=opt.limit
    return params

async def request(opt):
    params=StdioServerParameters(command=str(HERE/".venv"/"Scripts"/"python.exe"),
        args=["-I","-B",str(HERE/"server.py")],cwd=str(HERE))
    async with stdio_client(params) as (reader,writer):
        async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=298)) as session:
            hello = await session.initialize()
            catalog = await session.list_tools()
            methods = [t.name for t in catalog.tools]
            answer = {"server":hello.serverInfo.name,"protocol":hello.protocolVersion,"transport":"stdio"}
            if opt.operation=="tools":
                required=[*METHODS.values(),"studio_edit_source","studio_environment","studio_create_board",
                          "studio_bringup","studio_flash","studio_serial","studio_evidence"]
                missing=[t for t in required if t not in methods]
                answer.update(ok=not missing,count=len(methods),tools=methods,missing=missing)
                return answer
            if opt.operation=="verify":
                calls=["status","projects","build","test","led","results"]
            else:
                calls=[opt.operation]
            answer.update(ok=True,results={})
            for op in calls:
                args=arguments(op,opt)
                name=METHODS[op]
                result=await session.call_tool(name,args)
                payload=result.structuredContent
                if payload is None:
                    body=" ".join(getattr(i,"text","") for i in result.content)
                    try:
                        payload=json.loads(body)
                        if not isinstance(payload,dict): raise ValueError("Bad response")
                    except ValueError:
                        payload={"ok":False,"message":body}
                answer["results"][name]=payload
                if (result.isError or not payload.get("ok",True) or
                    (op=="results" and not payload.get("all_passed")) or
                    (op=="trace" and not payload.get("observations_passed"))):
                    answer["ok"]=False
                    break
            return answer

def main():
    parser=argparse.ArgumentParser(allow_abbrev=False,description="RT-Thread Studio local MCP client")
    parser.add_argument("operation",choices=["tools",*METHODS.keys(),"verify"])
    parser.add_argument("--project",help="Required for every project operation")
    parser.add_argument("--configuration",default="Debug")
    parser.add_argument("--desktop",action="store_true",help="Import to the desktop workspace before first launch")
    parser.add_argument("--rebuild",action="store_true",help="Clean build RTT_QueueDemo before tests")
    parser.add_argument("--area")
    parser.add_argument("--path")
    parser.add_argument("--start",type=int,default=1)
    parser.add_argument("--lines",type=int,default=120)
    parser.add_argument("--action",choices=["open","status","on","off","auto","capture","close"],default="status")
    parser.add_argument("--query",default="")
    parser.add_argument("--limit",type=int)
    parser.add_argument("--name")
    parser.add_argument("--chip")
    parser.add_argument("--board",default="")
    parser.add_argument("--target",choices=("hardware","qemu"),default="hardware")
    parser.add_argument("--with-probe",action="store_true",help="Check local ST-LINK files, without contacting a device")
    parser.add_argument("--deep",action="store_true",help="Test compiler, assembler and linker on a temporary sample")
    parser.add_argument("--job-id",default="",help="Read a background job. Use --name instead for bringup progress")
    parser.add_argument("--capture-id",default="")
    parser.add_argument("--snapshot-action",choices=("list","create","diff","restore"),default="list")
    parser.add_argument("--snapshot-id",default="")
    parser.add_argument("--setting")
    parser.add_argument("--value",type=int)
    parser.add_argument("--expected-sha256",default="")
    parser.add_argument("--revision")
    parser.add_argument("--apply",action="store_true",help="Save a previewed creation, setting or revision")
    parser.add_argument("--case-sensitive",action="store_true")
    parser.add_argument("--whole-word",action="store_true")
    parser.add_argument("--export",action="store_true",help="Write verified simulation images in MCP/exports")
    parser.add_argument("--address",action="append",help="Hexadecimal PC or LR, repeatable")
    parser.add_argument("--elf-sha256",default="")
    parser.add_argument("--breakpoint",default="blink_tick")
    parser.add_argument("--step",action="store_true")
    parser.add_argument("--command",action="append",help="A supported read-only FinSH command, repeatable")
    parser.add_argument("--include-text",action="store_true")
    parser.add_argument("--report",action="store_true",help="Also export an offline visual report after a successful check")
    parser.add_argument("--reuse-trace",action="store_true",help="Use the last trace from this build when exporting a report")
    parser.add_argument("--duration-ms",type=int,default=3200)
    parser.add_argument("--interval-ms",type=int,default=60)
    args=parser.parse_args()
    op=args.operation
    if op not in ("tools","status","projects","sdk","create","open","preflight","job") and not args.project:
        parser.error("Use --project NAME. No example is chosen implicitly.")
    if op=="preflight" and not args.chip:parser.error("Use preflight --chip MCU")
    if op=="job" and (args.project or args.name and args.job_id):parser.error("Use job --name NAME or job --job-id ID.")
    if op!="snapshots" and (args.snapshot_action!="list" or args.snapshot_id):parser.error("Use snapshots.")
    if op!="panel" and args.action!="status":parser.error("--action is for panel. Use --snapshot-action for snapshots.")
    if op=="open" and args.project is None:args.project=""
    if op=="addr" and not args.address:parser.error("Pass --address 0x... (repeatable)")
    if op in ("read","restore","history") and not args.path: parser.error("A relative --path is required")
    if op in ("packages","help","find") and not args.query: parser.error("Use --query")
    if op=="create" and not args.name:parser.error("Use create --name PROJECT and optionally --apply")
    if op=="configure" and (not args.setting or args.value is None):parser.error("Specify --setting and --value")
    if op=="restore" and (not args.expected_sha256 or not args.revision):parser.error("Specify --revision and --expected-sha256")
    if args.report and op!="check":parser.error("--report is for check")
    if args.reuse_trace and op!="report":parser.error("--reuse-trace is for report")
    if args.apply and op not in ("create","configure","restore","snapshots"):parser.error("--apply is for create, configure, restore and snapshots")
    if args.export and op not in ("firmware","resources"):parser.error("--export is for firmware or resources")
    if args.rebuild and op not in ("verify","build","check"):parser.error("--rebuild is for build, verify and check")
    if op in ("led","test","panel","check","debug","console","trace","verify","results","report") and args.configuration!="Debug":
        parser.error("Use Debug for the simulation profile.")
    if args.desktop and op!="import":parser.error("--desktop applies to import only.")
    if args.operation=="open" or (args.operation=="panel" and args.action=="open"):
        # The SDK's Windows subprocess cleanup may include GUI descendants. The
        # one-shot client closes stdio gracefully so interactive apps may stay up.
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        from desktop_client import launch
        result=launch("studio_open",{"project":args.project}) if args.operation=="open" else launch("studio_panel",{"action":"open","project":args.project})
    else:
        result=asyncio.run(request(args))
    print(json.dumps(result,ensure_ascii=True,indent=2))
    raise SystemExit(0 if result["ok"] else 1)

if __name__=="__main__":
    main()
