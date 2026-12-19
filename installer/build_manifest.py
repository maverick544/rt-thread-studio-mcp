"""Maintainer utility. Regenerate from tracked deployment inputs before publishing."""
from pathlib import Path
import hashlib
import json
import subprocess

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = {"install.cmd", "LICENSE", "NOTICE", "requirements.txt", "docs/guide.zh-CN.html",
          "docs/install.zh-CN.md", "docs/images/install-overview.svg",
          "installer/install.py", "installer/changes.py", "installer/profiles.py", "installer/runtime.py",
          "installer/wizard.py", "installer/formats.py", "installer/setup_service.py",
          "installer/yaml.lock", "installer/tested.lock", "installer/deployment.py"}


def build():
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8").split("\0")
    index = {}
    for name in tracked:
        if name not in DEPLOY and not name.startswith(("MCP/", "skills/rt-thread-studio/", "examples/morse-beacon/")):
            continue
        data = (ROOT / name).read_bytes()
        if name.endswith(".cmd"):
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        index[name] = hashlib.sha256(data).hexdigest()
    result = (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (ROOT / "installer/payload.json").write_bytes(result)
    print(len(index), "files")


if __name__ == "__main__":
    build()
