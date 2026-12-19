"""One-shot stdio client to leave requested interactive windows available on Windows."""
import json
import subprocess as sp
import threading
from pathlib import Path
HERE=Path(__file__).resolve().parent

def launch(name,arguments):
    if name not in ("studio_panel","studio_open"): raise ValueError("Unsupported interactive tool")
    proc=sp.Popen([HERE/".venv/Scripts/python.exe","-I","-B",HERE/"server.py"],cwd=HERE,
                  stdin=sp.PIPE,stdout=sp.PIPE,creationflags=sp.CREATE_NO_WINDOW)
    def send(msg):
        proc.stdin.write((json.dumps({"jsonrpc":"2.0",**msg})+"\n").encode("utf-8"))
        proc.stdin.flush()
    def rpc(idx,method,params):
        send({"id":idx,"method":method,"params":params})
        for line in proc.stdout:
            answer=json.loads(line)
            if answer.get("id")!=idx: continue
            if "error" in answer: raise RuntimeError(str(answer["error"])[:220])
            return answer["result"]
        raise RuntimeError("The MCP server closed before replying")
    timer=threading.Timer(140,proc.terminate)
    timer.daemon=True
    timer.start()
    try:
        hello=rpc(1,"initialize",{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"studio-desktop","version":"1.0"}})
        send({"method":"notifications/initialized"})
        result=rpc(2,"tools/call",{"name":name,"arguments":arguments})
        payload=result.get("structuredContent") or {"ok":False,"message":" ".join(x.get("text","") for x in result.get("content",[]))}
        return dict(server=hello["serverInfo"]["name"],protocol=hello["protocolVersion"],transport="stdio",
                    ok=not result.get("isError") and payload.get("ok",True),results={name:payload})
    finally:
        proc.stdin.close()
        timer.cancel()
        try: proc.wait(timeout=10)
        except sp.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=5)
        proc.stdout.close()
