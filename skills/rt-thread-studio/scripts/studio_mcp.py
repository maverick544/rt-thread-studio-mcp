"""Local stdio bridge for the RT-Thread Studio MCP service. Python 3.9+.

Only select a trusted local --home. A call may write files, open a window,
or execute the selected project's build steps. A timeout does not imply
rollback. Inspect the destination before retrying any operation.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

VERSION = "2025-11-25"
BOUND_HOME = None  # The installer fills this in the per-client copy only.
DEFAULT = r"D:\RT-ThreadStudio\MCP"
LIMIT = 2 * 1024 * 1024


class InputError(ValueError):
    pass


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if hasattr(self, "seen"):
            raise InputError("Repeated option: " + option_string)
        self.seen = True
        setattr(namespace, self.dest, values)


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise InputError(message)


def options(argv):
    parser = Parser(description=__doc__)
    parser.add_argument("--home", action=Once, default=BOUND_HOME or os.getenv("RTTHREAD_MCP_HOME", DEFAULT),
                        help=f"trusted MCP folder (default: {BOUND_HOME or 'RTTHREAD_MCP_HOME or ' + DEFAULT})")
    parser.add_argument("--timeout", action=Once, type=int, default=300, help="server deadline in seconds, 1-900 (default 300)")
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("list", help="show tool names")
    probe = sub.add_parser("discover", help="read status, projects and selected tool schemas in one connection")
    probe.add_argument("names", nargs="*", metavar="TOOL", help="tool names to describe only, never execute")
    sub.add_parser("describe", help="show input schema").add_argument("tool")
    read = sub.add_parser("read", help="read one complete text source with verified, adaptive paging")
    read.add_argument("--project", required=True, action=Once)
    read.add_argument("--path", required=True, action=Once, help="project-relative source path")
    read.add_argument("--page-lines", type=int, default=240, action=Once, help="lines per page (1..300)")
    read.add_argument("--expect-sha256", action=Once, help="fail if the whole-file digest differs")
    call = sub.add_parser("call", help="call one Studio tool")
    call.add_argument("tool")
    call.add_argument("--project", action=Once, help="required for project tools unless set in JSON")
    group = call.add_mutually_exclusive_group()
    group.add_argument("--json", action=Once, help="JSON object")
    group.add_argument("--json-file", action=Once, help="UTF-8 JSON file or - for stdin, optional BOM")
    opt = parser.parse_args(argv)
    if not 1 <= opt.timeout <= 900:
        raise InputError("Use --timeout 1..900.")
    if opt.operation == "read":
        opt.tool = "studio_read_source"
        if not 1 <= opt.page_lines <= 300:
            raise InputError("Use --page-lines 1..300.")
        if not opt.path.strip() or not opt.project.strip():
            raise InputError("Use a nonempty project and path.")
        if opt.expect_sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", opt.expect_sha256):
            raise InputError("Pass the whole-file SHA-256 with --expect-sha256.")
    names = opt.names if opt.operation == "discover" else [opt.tool] if opt.operation != "list" else []
    if len(set(names)) != len(names):
        raise InputError("Duplicate tool name.")
    if any(not re.fullmatch(r"studio_[a-z0-9_]+", name) for name in names):
        raise InputError("Specify a tool from list, for example studio_status.")
    return opt


def unique(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise InputError("Duplicate JSON field: " + k)
        obj[k] = v
    return obj


def reject_constant(token):
    raise InputError("Invalid JSON constant: " + token)


def arguments(opt):
    if opt.operation != "call":
        return {}
    try:
        if opt.json_file == "-":
            raw = sys.stdin.buffer.read(LIMIT + 1)
        elif opt.json_file is not None:
            with Path(opt.json_file).open("rb") as stream:
                raw = stream.read(LIMIT + 1)
        else:
            raw = (opt.json if opt.json is not None else "{}").encode("utf-8")
        if len(raw) > LIMIT:
            raise InputError("Input exceeds 2 MiB.")
        obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=reject_constant)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(str(exc)) from exc
    if not isinstance(obj, dict):
        raise InputError("Provide a single JSON object.")
    if opt.project is not None:
        if obj.get("project", opt.project) != opt.project:
            raise InputError("JSON project conflicts with --project.")
        obj["project"] = opt.project
    return obj


def fits(v, rule):
    """Validate the primitive, object, array and nullable types used in these tool schemas."""
    if "anyOf" in rule:
        return any(fits(v, item) for item in rule["anyOf"])
    if "enum" in rule and v not in rule["enum"]:
        return False
    if type(v) is int and (v < rule.get("minimum", v) or v > rule.get("maximum", v)):
        return False
    kind = rule.get("type")
    if kind == "object":
        if not isinstance(v, dict) or not set(rule.get("required", ())) <= v.keys():
            return False
        fields = rule.get("properties", {})
        extra = rule.get("additionalProperties", True)
        for key, value in v.items():
            child = fields.get(key, extra)
            if child is False or (isinstance(child, dict) and child and not fits(value, child)):
                return False
        return True
    if kind == "array":
        return isinstance(v, list) and all(fits(x, rule["items"]) for x in v)
    return type(v) is {"integer": int, "boolean": bool, "string": str, "null": type(None)}.get(kind)


def validate(schema, args):
    fields = schema["properties"]
    extra = set(args) - fields.keys()
    if extra:
        raise InputError("Unknown field(s): " + ", ".join(sorted(extra)))
    missing = set(schema.get("required", [])) - args.keys()
    if missing:
        raise InputError("Missing field(s): " + ", ".join(sorted(missing)))
    name = args.get("project")
    plain_open = schema.get("title") == "studio_openArguments" and name == ""
    if "project" in fields and not plain_open and (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", name)):
        raise InputError("Specify an explicit project name with --project or JSON.")
    for key, val in args.items():
        rule = fields[key]
        if not fits(val, rule):
            raise InputError("Invalid JSON type for " + key + ". Check describe.")
        if type(val) is int:
            if "minimum" in rule and val < rule["minimum"]:
                raise InputError(f"{key} minimum is {rule['minimum']}. Check describe.")
            if "maximum" in rule and val > rule["maximum"]:
                raise InputError(f"{key} maximum is {rule['maximum']}. Check describe.")


class Connection:
    def __init__(self, child):
        self.child = child
        self.ident = 0

    def send(self, msg):
        line = json.dumps({"jsonrpc": "2.0", **msg}, ensure_ascii=True, allow_nan=False)
        self.child.stdin.write(line.encode("ascii") + b"\n")
        self.child.stdin.flush()

    def rpc(self, method, params):
        self.ident += 1
        self.send({"id": self.ident, "method": method, "params": params})
        for line in self.child.stdout:
            if not line.strip():
                continue
            reply = json.loads(line)
            if "method" in reply:
                if "id" in reply:
                    part = {"result": {}} if reply["method"] == "ping" else {
                        "error": {"code": -32601, "message": "Client method unavailable"}}
                    self.send({"id": reply["id"], **part})
                continue
            if reply.get("id") != self.ident:
                continue
            if "error" in reply:
                raise RuntimeError(str(reply["error"].get("message", "JSON-RPC error"))[:512])
            return reply["result"]
        raise RuntimeError("Studio MCP closed before replying to " + method)

    def run(self, opt, args):
        hello = self.rpc("initialize", {"protocolVersion": VERSION, "capabilities": {},
                         "clientInfo": {"name": "rt-thread-studio-skill", "version": "3.0.0"}})
        if hello["serverInfo"]["name"] != "rt-thread-studio":
            raise RuntimeError("Unexpected MCP server. Check --home.")
        self.send({"method": "notifications/initialized"})
        output = {"ok": True, "server": "rt-thread-studio", "protocol": hello["protocolVersion"]}
        catalog, params = {}, {}
        for _ in range(32):
            page = self.rpc("tools/list", params)
            for entry in page["tools"]:
                catalog[entry["name"]] = entry
            if not page.get("nextCursor"):
                break
            params = {"cursor": page["nextCursor"]}
        else:
            raise RuntimeError("Unexpected number of tool pages.")
        if opt.operation == "list":
            return dict(output, tools=sorted(catalog), count=len(catalog))
        if opt.operation == "discover":
            # Only the two built-in, project-independent queries may be executed.
            # User-selected names are looked up locally in tools/list.
            queries = ("studio_status", "studio_projects")
            absent = sorted((set(opt.names) | set(queries)) - catalog.keys())
            schemas = {n: self.describe(catalog[n]) for n in opt.names if n in catalog}
            result = dict(output, tools=sorted(catalog), count=len(catalog), schemas=schemas,
                          missing=absent, results={}, errors={}, ok=not absent)
            for name in queries:
                if name not in catalog:
                    continue
                response = self.invoke(output, catalog[name], {})
                if not response["ok"]:
                    result["ok"] = False
                    result["errors"][name] = response.get("error") or "Read-only check failed"
                result["results"][name] = response.get("result")
            return result
        if opt.tool not in catalog:
            raise InputError("Unavailable tool: " + opt.tool)
        tool = catalog[opt.tool]
        if opt.operation == "describe":
            return dict(output, tool=opt.tool, **self.describe(tool))
        if opt.operation == "read":
            return self.read_complete(opt, output, tool)
        return self.invoke(output, tool, args)

    def read_complete(self, opt, output, tool):
        """Collect a consistent UTF-8 source. Never join pages from different revisions."""
        start, step, attempts, count = 1, opt.page_lines, 0, None
        digest = (opt.expect_sha256 or "").lower()
        path = opt.path.replace("\\", "/")
        chunks, size = [], 0
        while True:
            attempts += 1
            if attempts > 2048:
                raise RuntimeError("Too many source pages. Increase --page-lines or read a narrower range.")
            page = self.invoke(output, tool, dict(project=opt.project, path=path, start=start, lines=step))
            if not page["ok"]:
                message = str(page.get("error", ""))
                if step > 1 and "use a smaller line range" in message.lower():
                    step = max(1, step // 2)
                    continue
                raise RuntimeError(message[:430] or "Failed to read source page")
            part = page["result"]
            sha = part.get("sha256", "")
            if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha):
                raise RuntimeError("Missing whole-file SHA-256.")
            if digest and digest != sha:
                raise RuntimeError("Source SHA-256 mismatch. Discarding all pages. Read the current version again.")
            digest = sha
            if part.get("project") != opt.project or part.get("path") != path:
                raise RuntimeError("Source target changed during paging.")
            n, lo, hi = (part.get(k) for k in ("line_count", "start", "end"))
            text = part.get("text")
            if not (all(type(v) is int for v in (n, lo, hi)) and lo == start and
                    lo <= hi <= min(n, lo + step - 1) and (count is None or n == count)
                    and isinstance(text, str) and len(text) <= 24000
                    and len(text.splitlines(keepends=True)) == hi - lo + 1):
                raise RuntimeError("Invalid or discontinuous source page.")
            count = n
            size += len(text.encode("utf-8"))
            if size > 192 * 1024:
                raise RuntimeError("Source exceeds the Studio limit of 192 KiB.")
            chunks.append(text)
            if hi == count:
                break
            start = hi + 1
        merged = "".join(chunks)
        if len(merged.splitlines(keepends=True)) != count:
            raise RuntimeError("Inconsistent line boundaries between source pages.")
        return dict(output, tool=tool["name"], pages=len(chunks), attempts=attempts,
                    result=dict(project=opt.project, path=path, start=1, end=count, line_count=count,
                                sha256=digest, text=merged, next_start=None))

    @staticmethod
    def describe(tool):
        return {"schema": tool["inputSchema"], "description": tool.get("description", "")}

    def invoke(self, output, tool, args):
        validate(tool["inputSchema"], args)
        name = tool["name"]
        output = dict(output, tool=name)
        reply = self.rpc("tools/call", {"name": name, "arguments": args})
        text = "\n".join(x.get("text", "") for x in reply.get("content", []) if x.get("type") == "text")
        payload = reply.get("structuredContent")
        if reply.get("isError"):
            return dict(output, ok=False, error=text[:1024] or "MCP tool failed", result=payload)
        if payload is None:
            payload = json.loads(text)
        if not isinstance(payload, dict):
            raise RuntimeError("Expected an object from this Studio tool.")
        valid = payload.get("ok", True) is True
        flag = {"studio_results": "all_passed", "studio_trace": "observations_passed"}.get(name)
        if flag:
            valid = valid and payload.get(flag) is True
        return dict(output, ok=valid, result=payload)


def run(opt, args):
    home = Path(opt.home).expanduser()
    if not home.is_absolute() or str(home).startswith(("\\\\", "//")):
        raise InputError("--home must be an absolute local directory.")
    home = home.resolve()
    python = home / ".venv" / "Scripts" / "python.exe"
    server = home / "server.py"
    if not (python.is_file() and server.is_file()):
        raise InputError("Missing .venv/Scripts/python.exe or server.py in " + str(home))
    child = subprocess.Popen([str(python), "-I", "-B", str(server)], cwd=home,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    expired = threading.Event()

    def expire():
        expired.set()
        child.terminate()

    timer = threading.Timer(opt.timeout, expire)
    timer.daemon = True
    timer.start()
    try:
        return Connection(child).run(opt, args)
    finally:
        timer.cancel()
        timer.join()
        # EOF shuts down only the stdio server. Do not kill a requested panel/IDE.
        try:
            child.stdin.close()
        except BrokenPipeError:
            pass
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.terminate()
            child.wait(timeout=5)
        child.stdout.close()
        if expired.is_set():
            raise TimeoutError("Studio MCP timed out. Check actual state before retrying.")


def main():
    try:
        opt = options(sys.argv[1:])
        obj = run(opt, arguments(opt))
        code = 0 if obj["ok"] else 1
    except Exception as exc:
        code = 2 if isinstance(exc, InputError) else 124 if isinstance(exc, TimeoutError) else 1
        obj = {"ok": False, "error": str(exc)[:1024]}
    print(json.dumps(obj, ensure_ascii=True, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
