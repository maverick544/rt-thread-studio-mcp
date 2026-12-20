"""Keep the downloadable and installed documentation usable without a network."""
from pathlib import Path
import ast
from html.parser import HTMLParser
import json
import posixpath
import re
import unittest
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SKILL = ROOT / "skills" / "rt-thread-studio"


class GuideParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.anchors = []
        self.remote_assets = []

    def handle_starttag(self, tag, attrs):
        args = dict(attrs)
        if "id" in args:
            self.ids.append(args["id"])
        href = args.get("href", "")
        if tag == "a" and href.startswith("#"):
            self.anchors.append(unquote(href[1:]))
        if (tag in ("script", "img", "iframe", "source") and not args.get("src", "").startswith(("data:", "#"))
                and "src" in args) or tag == "link" and args.get("rel") == "stylesheet":
            self.remote_assets.append(tag)


class GuideTests(unittest.TestCase):
    def test_index_lists_each_tool_once(self):
        ast_tree = ast.parse((ROOT / "MCP/server.py").read_text(encoding="utf-8"))
        names = [item.name for item in ast_tree.body if isinstance(item, ast.FunctionDef)
                 and item.name.startswith("studio_")]
        table = (DOCS / "tools.zh-CN.md").read_text(encoding="utf-8")
        self.assertCountEqual(names, re.findall(r"^\| `(studio_\w+)` \|", table, re.M))
        self.assertIn(str(len(names))+" 个工具", table)
        self.assertIn(f"`count={len(names)}`", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn(f"`count` 为 {len(names)}", (DOCS / "install.zh-CN.md").read_text(encoding="utf-8"))

    def test_bridge_example_requests_every_schema_it_reads(self):
        example = (SKILL / "references/bridge.md").read_text(encoding="utf-8")
        queries = re.findall(r"^\$envInfo\s*=[^\n]* discover ([^|\n]+)", example, re.M)
        reads = re.findall(r"\$envInfo\.schemas\.(studio_\w+)\.schema\b", example)
        self.assertTrue(queries and reads)
        self.assertFalse(set(reads) - set(queries[0].split()))

    def test_relative_links_work_in_installed_copy(self):
        deployed = set(json.loads((ROOT / "installer/payload.json").read_bytes())) | {"installer/payload.json"}
        sources = (ROOT / "README.md", *DOCS.glob("*.md"), *SKILL.rglob("*.md"))
        for file in sources:
            src = file.relative_to(ROOT).as_posix()
            for href in re.findall(r"\]\(([^\s)]+)\)", file.read_text(encoding="utf-8")):
                url = urlsplit(href)
                if url.scheme or url.netloc or not url.path:
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(src), unquote(url.path)))
                with self.subTest(file=src, link=target):
                    self.assertFalse(target.startswith(("../", "/")))
                    self.assertTrue((ROOT / target).exists())
                    if src in deployed:
                        self.assertTrue(target in deployed or any(k.startswith(target+"/") for k in deployed))

    def test_guide_navigation_is_local(self):
        doc = GuideParser()
        doc.feed((DOCS / "guide.zh-CN.html").read_text(encoding="utf-8"))
        self.assertFalse(doc.remote_assets)
        self.assertGreaterEqual(len(doc.anchors), 21)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))
        self.assertFalse(set(doc.anchors) - set(doc.ids))
        self.assertTrue((DOCS / "guide.zh-CN.pdf").read_bytes().startswith(b"%PDF-"))

    def test_documented_json_is_valid(self):
        for file in (ROOT / "README.md", *DOCS.glob("*.md"), *SKILL.rglob("*.md")):
            for raw in re.findall(r"^```json\s*\n(.*?)^```", file.read_text(encoding="utf-8"), re.M | re.S):
                with self.subTest(file=file.name):
                    self.assertIsInstance(json.loads(raw), (dict, list))


if __name__ == "__main__":
    unittest.main()
