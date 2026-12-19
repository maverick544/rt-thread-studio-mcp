"""stdio-only MCP interface to RT-Thread Studio. No arbitrary executable or shell input."""
from pathlib import Path
from typing import Annotated, Any
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError
import studio_core as studio
import project_source
import studio_project as projects
import studio_catalog as catalog
import studio_reference as reference
import studio_pins as pins
import studio_artifacts as artifacts
import studio_audit as audit
import studio_debug as debugging
import studio_runtime as runtime
import studio_verify as workflow

import studio_address as address
import studio_mdk as mdk
import studio_startup as startup
import studio_report as reports

class StudioMCP(FastMCP):
    """Reject misspelled target names and coerced write flags before FastMCP dispatch."""
    async def list_tools(self):
        listing=await super().list_tools()
        for t in listing:t.inputSchema["additionalProperties"]=False
        return listing

    async def call_tool(self,name,arguments):
        tool=self._tool_manager.get_tool(name)
        if tool is None:raise ValueError("Unknown Studio operation.")
        if not isinstance(arguments,dict):raise ValueError("Expected an object of named parameters.")
        extra=arguments.keys()-tool.parameters["properties"].keys()
        if extra:raise ValueError("Unknown parameter for "+name+": "+", ".join(sorted(extra))[:150])
        try:
            tool.fn_metadata.arg_model.model_validate(arguments,strict=True)
        except ValidationError as error:
            issue=error.errors(include_input=False,include_url=False)[0]
            where=".".join(map(str,issue["loc"]))
            suffix = " Use exact MCP parameter types." if issue["type"].endswith("_type") else ""
            raise ValueError(f"{name}.{where}: {issue['msg']}.{suffix}") from None
        return await super().call_tool(name,arguments)

mcp = StudioMCP("rt-thread-studio", log_level="WARNING",
    instructions="Inspect Studio projects with studio_inspect_project. Read or preview before saving. Build trusted local projects only. Use studio_verify for a complete STM32F407 teaching simulation with source audit, queue and LED, with report=true for offline visual evidence. Use studio_reference for local manual and API help, studio_diagnostics after errors. No hardware programming.")
read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

@mcp.tool(annotations=read_only)
def studio_status() -> dict[str, Any]:
    """Inspect the Studio installation, toolchain versions and workspace locks."""
    return studio.status()

@mcp.tool(annotations=read_only)
def studio_projects() -> dict[str, Any]:
    """List local Eclipse projects, build configurations and import status."""
    return studio.list_projects()

@mcp.tool()
def studio_import(project: str=studio.DEMO, desktop: bool=False) -> dict[str, Any]:
    """Use Studio's Eclipse launcher to import a trusted project. Close the desktop before first importing to its workspace."""
    return studio.import_project(project,desktop)

@mcp.tool()
def studio_build(project: str=studio.DEMO, configuration: str="Debug", rebuild: bool=False) -> dict[str, Any]:
    """Import and build a trusted ARM project through Studio CDT. Runs project build instructions. Checks the resulting ELF. rebuild=true recompiles the dedicated RTT_QueueDemo Debug example or its registered copies from scratch."""
    return studio.build(project,configuration,rebuild)

@mcp.tool()
def studio_open(project: str="") -> dict[str, Any]:
    """Open Studio. Supply a desktop-imported project name to open its dedicated workspace even when the default workspace is open."""
    return studio.open_desktop(project)

@mcp.tool()
def studio_test_queue(project: str=studio.DEMO) -> dict[str, Any]:
    """Run the queue test of a registered project in a virtual STM32F407 and test FinSH and ordered delivery. No hardware access."""
    return studio.queue_test(project)

@mcp.tool(annotations=read_only)
def studio_sources(project: str=studio.DEMO, area: str="applications", limit:Annotated[int,Field(ge=1,le=250)]=80) -> dict[str,Any]:
    """List local project sources in applications, board, rt-thread, drivers or packages."""
    return project_source.sources(project,area,limit)

@mcp.tool(annotations=read_only)
def studio_read_source(path: str, project: str=studio.DEMO, start: Annotated[int,Field(ge=1)]=1, lines: Annotated[int,Field(ge=1,le=300)]=120) -> dict[str,Any]:
    """Read saved UTF-8 source. start >= 1 and lines = 1..300. Text is LF-normalized, sha256 covers the original file bytes including any BOM/CRLF. Follow next_start until null, keeping the same hash. Use smaller pages above 24,000 characters. Files up to 192 KiB."""
    page=project_source.read_source(path,project,start,lines)
    return dict(page,next_start=page["end"]+1 if page["end"]<page["line_count"] else None)

@mcp.tool()
def studio_edit_source(path: str, expected_sha256: str, old_text: str, new_text: str,
                       project: str=studio.DEMO, apply: bool=False) -> dict[str,Any]:
    """Preview one exact replacement, then apply=true to save. For a new file pass expected_sha256='new' and old_text=''. Write only application, board and unmanaged rtconfig.h sources. Replacements are reversible with studio_history. Save IDE buffers first. Does not build or flash."""
    return project_source.edit_source(path,expected_sha256,old_text,new_text,project,apply)


@mcp.tool()
def studio_test_led(project: str=studio.DEMO) -> dict[str,Any]:
    """Test the PF9 driver of a registered QEMU project. Exercise FinSH on, off and auto, read GPIOF register values independently and check the queue."""
    return studio.run_demo("led",project)

@mcp.tool(annotations=read_only)
def studio_results(project: str=studio.DEMO) -> dict[str,Any]:
    """Summarize the last two demo simulations for the current source and build. Check all_passed. A stale or missing report is marked for retest."""
    return studio.demo_results(project)

@mcp.tool()
def studio_panel(action: str="status",project: str=studio.DEMO) -> dict[str,Any]:
    """Interactive window for a registered QEMU project. Use open, status, on, off, auto or close. Commands go to FinSH. Reads GPIOF and SRAM independently. Closing the window also stops its virtual board. Save edits, build, then close and reopen for a new ELF."""
    import panel_api
    return panel_api.request(action,project)


@mcp.tool(annotations=read_only)
def studio_sdk(query: str="", limit:Annotated[int,Field(ge=1,le=40)]=20) -> dict[str,Any]:
    """Inspect installed SDK, chip and board support, debugger packages, virtual targets and COM names without opening ports. Example queries F103, F407."""
    return catalog.sdk(query,limit)

@mcp.tool(annotations=read_only)
def studio_packages(query: str, project: str=studio.DEMO, limit:Annotated[int,Field(ge=1,le=25)]=10) -> dict[str,Any]:
    """Search the local package index and compare declared versions, dependencies, project activation and source presence. No downloads or installation."""
    return catalog.packages(query,project,limit)

@mcp.tool(annotations=read_only)
def studio_inspect_project(project: str=studio.DEMO,configuration: str="Debug") -> dict[str,Any]:
    """Inspect kernel edition evidence, source and configuration versions, build defines, includes, linker script, Kconfig and BSP readiness."""
    return catalog.inspect_project(project,configuration)

@mcp.tool(annotations=read_only)
def studio_reference(query: str,project: str=studio.DEMO,limit:Annotated[int,Field(ge=1,le=12)]=6) -> dict[str,Any]:
    """Find an RT-Thread API declaration, compare local offline versions or look up a Studio manual topic in Chinese. Example: rt_mq_recv, 断点, SDK."""
    return reference.lookup(query,project,limit)

@mcp.tool(annotations=read_only)
def studio_pinout(project: str=studio.DEMO,limit:Annotated[int,Field(ge=1,le=80)]=36) -> dict[str,Any]:
    """Cross-check project pin macros, labels, UART and existing STM32CubeMX .ioc assignments. Static evidence only. Does not access hardware."""
    return pins.pinout(project,limit)

@mcp.tool()
def studio_create_project(name: str, apply: bool=False) -> dict[str,Any]:
    """Preview a new independent RT-Thread 5.2.1 QEMU F407 project. apply=true creates fresh sources from the verified template. No overwrite, build, import or board download."""
    return projects.create_project(name,apply)

@mcp.tool(annotations=read_only)
def studio_find_source(query: str, project: str=studio.DEMO,area: str="all",limit:Annotated[int,Field(ge=1,le=60)]=20,
                       case_sensitive: bool=False,whole_word: bool=False) -> dict[str,Any]:
    """Literal text or whole-word search over saved project sources. Returns relative paths, lines and columns. Optional area applications, board, drivers, packages or rt-thread."""
    return projects.find_source(query,project,area,limit,case_sensitive,whole_word)

@mcp.tool()
def studio_configure(setting: str,value: int,expected_sha256: str="",project: str=studio.DEMO,apply: bool=False) -> dict[str,Any]:
    """Preview LED_HALF_MS or RT_MAIN_THREAD/FINSH_THREAD _STACK_SIZE or _PRIORITY in the QEMU template. To save, pass the preview's before hash as expected_sha256 and apply=true. Rebuild after saving."""
    return projects.configure(setting,value,expected_sha256,project,apply)

@mcp.tool(annotations=read_only)
def studio_history(path: str,project: str=studio.DEMO,limit:Annotated[int,Field(ge=1,le=60)]=12) -> dict[str,Any]:
    """List path-bound backups of a project source and the current saved file hash."""
    return project_source.history(path,project,limit)

@mcp.tool()
def studio_restore_source(path: str,revision: str,expected_sha256: str,project: str=studio.DEMO,apply: bool=False) -> dict[str,Any]:
    """Preview restoring the exact saved revision of one path from studio_history. apply=true saves after rechecking current bytes and backing them up."""
    return project_source.restore(path,revision,expected_sha256,project,apply)

@mcp.tool(annotations=read_only)
def studio_diagnostics(project:str=studio.DEMO,configuration:str="Debug",limit:Annotated[int,Field(ge=1,le=50)]=15) -> dict[str,Any]:
    """Show the last MCP build and the desktop CDT log separately. Check current_artifact before simulation. Return error locations and remediation hints."""
    return artifacts.diagnostics(project,configuration,limit)

@mcp.tool(annotations=read_only)
def studio_audit(project:str=studio.DEMO,configuration:str="Debug",limit:Annotated[int,Field(ge=1,le=60)]=20) -> dict[str,Any]:
    """Check whether application and board files actually entered the build and link using CDT settings, make inputs, objects, dependency files, logs and linker map."""
    return audit.audit(project,configuration,limit)

@mcp.tool()
def studio_firmware(project:str=studio.DEMO,configuration:str="Debug",action:str="analyze",limit:Annotated[int,Field(ge=1,le=50)]=8) -> dict[str,Any]:
    """Analyze checked ELF sections, largest symbols and memory regions. Explicit action=export writes a local verified BIN, Intel HEX and manifest. Does not flash."""
    return artifacts.firmware(project,configuration,action,limit)

@mcp.tool()
def studio_debug_snapshot(project:str=studio.DEMO,breakpoint:str="blink_tick",step:bool=False) -> dict[str,Any]:
    """Start a fresh QEMU and GDB over local stdio. Stop at main, producer, blink_tick, led_write, pf9_setup, SysTick_Handler or rt_hw_board_init. step=true captures one extra instruction. Does not stop a running panel."""
    return debugging.debug_snapshot(project,breakpoint,step)

@mcp.tool()
def studio_console(project:str=studio.DEMO,commands:list[str]|None=None,include_text:bool=False) -> dict[str,Any]:
    """Read FinSH on a separate, fresh QEMU. Default includes threads, stacks, timers, devices, queue, free, stats and LED. Allowed commands: version, list thread/timer/device/msgqueue/sem/mutex/event/mailbox/mempool, free, stats, led status. No system shell."""
    return runtime.console(project,commands,include_text)

@mcp.tool()
def studio_trace(project:str=studio.DEMO,duration_ms:Annotated[int,Field(ge=1000,le=12000)]=3200,interval_ms:Annotated[int,Field(ge=30,le=400)]=60) -> dict[str,Any]:
    """Capture PF9 levels, RT-Thread ticks and queue counters from an independent QEMU. Keep duration_ms // interval_ms <= 240. Save bounded CSV and report observed transition windows. No physical measurement."""
    return runtime.trace(project,duration_ms,interval_ms)

@mcp.tool()
def studio_verify(project:str=studio.DEMO,rebuild:bool=True,report:bool=False) -> dict[str,Any]:
    """Build a trusted registered simulation project, inspect the ELF, audit linked sources, then run queue and LED checks against the same image. Set report=true to also capture PF9 and export an interactive offline HTML. No hardware access."""
    with studio.exclusive():
        result=workflow.verify(project,rebuild)
        if report and result["ok"]:result["report"]=reports.report(project,True)
        return result

@mcp.tool(annotations=read_only)
def studio_addr2line(addresses:list[str],project:str=studio.DEMO,configuration:str="Debug",elf_sha256:str="") -> dict[str,Any]:
    """Resolve 1-16 hexadecimal Arm PC/LR values such as 0x08005208 to source lines in the checked ELF. Supply the ELF SHA-256 from your debug capture to reject outdated addresses. No hardware access."""
    return address.resolve(addresses,project,configuration,elf_sha256)

@mcp.tool(annotations=read_only)
def studio_startup(project:str=studio.DEMO,configuration:str="Debug",limit:Annotated[int,Field(ge=1,le=50)]=20) -> dict[str,Any]:
    """Check RT-Thread init levels, FinSH/MSH names and exported source registrations against the verified ELF and map. Linked entries alone do not prove execution."""
    return startup.startup(project,configuration,limit)

@mcp.tool(annotations=read_only)
def studio_mdk_check(project:str=studio.DEMO,limit:Annotated[int,Field(ge=1,le=24)]=12) -> dict[str,Any]:
    """Inspect Keil MDK .uvprojx targets, local files, build hooks, and Eclipse links under Projects before importing. No external paths, commands, sync or edits."""
    return mdk.mdk_check(project,limit)

@mcp.tool()
def studio_report(project:str=studio.DEMO,capture:bool=True) -> dict[str,Any]:
    """After studio_verify, save a self-contained HTML report and CSV with a PF9 waveform and queue counts. capture=false reuses a checked trace from the current build."""
    return reports.report(project,capture)

if __name__=="__main__":
    mcp.run(transport="stdio")
