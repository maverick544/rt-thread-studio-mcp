"""Exercise config merges in memory. No client profiles, services or env vars."""
import codecs
import json
from pathlib import Path, PureWindowsPath
import sys
import tomllib
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "installer"), str(ROOT / "MCP")]
from client_config import render
from formats import DSH_ID, DSH_PLUGIN, NAME, Problem, merge


class PlannedHome(PureWindowsPath):
    """Use Windows spelling on any platform, without looking up a drive."""

    def resolve(self, *, strict):
        if strict:
            raise AssertionError("planned render attempted strict filesystem resolution")
        return self


HOME = PlannedHome(r"D:\共享资料\RT-Thread's [测试] #1\MCP")
COMMAND = str(HOME / ".venv" / "Scripts" / "python.exe")
ARGS = ["-I", "-B", str(HOME / "server.py")]
JSON_KEYS = {"copilot": "mcpServers", "claude": "mcpServers", "cursor": "mcpServers", "vscode": "servers"}
HOSTS = (*JSON_KEYS, "codex", "deepseek")


def definition(host):
    return render(host, HOME, planned=True)


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode()


def yaml_plugin(**changes):
    row = {"id": DSH_ID, "name": DSH_PLUGIN, "config": json.loads(definition("deepseek"))}
    row.update(changes)
    return row


def patch(*plugins):
    return encoded([{"insert": list(plugins)}])


class FormatTests(unittest.TestCase):
    def twice(self, host, original=b""):
        spec = definition(host)
        result = merge(host, original, spec)
        self.assertNotEqual(result, original)
        self.assertEqual(merge(host, result, spec), result)
        return result

    def reject(self, host, original):
        with self.assertRaises(Problem):
            merge(host, original, definition(host))

    def test_toml_inline_table_and_quoted_lookalikes(self):
        for item in ("mcp_servers = {}", '"mcp_servers" = {other={command="python"}}'):
            original = "description = '''\nmcp_servers = {}\n'''\n" + item + "\n"
            after = tomllib.loads(self.twice("codex", original.encode()).decode())
            self.assertEqual(after["description"], tomllib.loads(original)["description"])
            self.assertEqual(after["mcp_servers"][NAME]["command"], COMMAND)
            if "other" in item:
                self.assertEqual(after["mcp_servers"]["other"]["command"], "python")

    def test_windows_paths_round_trip_for_every_host(self):
        for host in HOSTS:
            with self.subTest(host=host):
                text = self.twice(host).decode()
                if host == "codex":
                    item = tomllib.loads(text)["mcp_servers"][NAME]
                    self.assertEqual(item["tool_timeout_sec"], 300)
                elif host == "deepseek":
                    plugin = yaml.safe_load(text)[0]["insert"][0]
                    self.assertEqual(plugin, yaml_plugin())
                    item = plugin["config"]
                    self.assertEqual(item["cwd"], str(HOME))
                    self.assertEqual(item["transport"], "stdio")
                else:
                    item = json.loads(text)[JSON_KEYS[host]][NAME]
                    self.assertEqual(item["type"], "stdio")
                    if host == "copilot":
                        self.assertEqual(item["tools"], ["*"])
                self.assertEqual(item["command"], COMMAND)
                self.assertEqual(item["args"], ARGS)

    def test_relative_render_home_rejected(self):
        with self.assertRaises(ValueError):
            render("codex", PlannedHome("relative/MCP"), planned=True)

    def test_bom_crlf_and_original_settings_preserved(self):
        for host in HOSTS:
            with self.subTest(host=host):
                if host == "codex":
                    content = '[mcp_servers.other]\r\ncommand = "原样" # keep\r\n'
                elif host == "deepseek":
                    content = "- insert: [] # 原样\r\n"
                else:
                    content = '{\r\n  "原样": [true, 2]\r\n}\r\n'
                raw = codecs.BOM_UTF8 + content.encode()
                result = self.twice(host, raw)
                self.assertTrue(result.startswith(codecs.BOM_UTF8))
                self.assertNotIn(b"\n", result.replace(b"\r\n", b""))
                self.assertIn("原样".encode(), result)
                if host == "codex":
                    self.assertTrue(result.startswith(raw))

    def test_wrong_launch_target_conflicts_for_every_host(self):
        for host in HOSTS:
            for marker in (b"python.exe", b"server.py", b"-I"):
                with self.subTest(host=host, marker=marker):
                    old = merge(host, b"", definition(host))
                    self.assertIn(marker, old)
                    self.reject(host, old.replace(marker, b"other", 1))

    def test_bad_input_is_rejected_without_echoing_contents(self):
        for host in HOSTS:
            for raw in (b"\xff\xfe", b"[synthetic-private-setting", b"42"):
                with self.subTest(host=host, raw=raw):
                    with self.assertRaises(Problem) as error:
                        merge(host, raw, definition(host))
                    self.assertNotIn("synthetic-private-setting", str(error.exception))
        with self.assertRaises(Problem):
            merge("unsupported", b"{}", definition("claude"))

    def test_json_targets_exact_root_key_only(self):
        for host, key in JSON_KEYS.items():
            with self.subTest(host=host):
                other = {"command": "other", "env": {"test": 'x // " }'}}
                old = {"nested": {key: {NAME: other}}, key: {"other": other}}
                result = json.loads(self.twice(host, encoded(old)))
                self.assertEqual(result[key].pop(NAME), json.loads(definition(host))[key][NAME])
                self.assertEqual(result, old)

    def test_jsonc_preserves_comments_nested_fields_urls_and_trailing_commas(self):
        for host in ("cursor", "vscode"):
            with self.subTest(host=host):
                key = JSON_KEYS[host]
                before = ('// { "' + key + '": {} }\n{\n  "nested": {"' + key + '": {}},\n'
                          '  "' + key + '": {/* keep */\n'
                          '    "other":{"url":"https://example.invalid/a/*b*/}", "v":[1, /* ok */]},\n'
                          '  }, // tail\n}\n').encode()
                result = self.twice(host, before)
                point = before.index(b"{/* keep */") + 1
                self.assertTrue(result.startswith(before[:point]))
                self.assertTrue(result.endswith(before[point:]))
                self.assertEqual(result.count(NAME.encode()), 1)
        self.reject("claude", b'{"ok":1, // comment\n}')

    def test_json_refuses_duplicates_nonobjects_and_nonfinite_numbers(self):
        for host, key in JSON_KEYS.items():
            for raw in (encoded({key: []}), b'{"x":1,"x":2}', b'{"x":NaN}',
                        b'{"x":Infinity}', b'{"x":-Infinity}', b'{"a":1 /* missing end }'):
                with self.subTest(host=host, raw=raw):
                    self.reject(host, raw)

    def test_jsonc_rejects_lone_or_multiple_commas(self):
        for host in ("cursor", "vscode"):
            for raw in (b"{,}", b'{"x":[,]}', b'{"x":1,,}', b'{"x":[1, /* note */,]}'):
                with self.subTest(host=host, raw=raw):
                    self.reject(host, raw)

    def test_json_disabled_or_remote_conflicts_but_extra_options_survive(self):
        for host, key in JSON_KEYS.items():
            spec = definition(host)
            base = json.loads(spec)[key][NAME]
            for changes in ({"enabled": False}, {"disabled": True},
                            {"type": "http"}, {"url": "https://example.invalid"}):
                with self.subTest(host=host, changes=changes):
                    self.reject(host, encoded({key: {NAME: {**base, **changes}}}))
            old = encoded({key: {NAME: {**base, "env": {"LC_ALL": "C"}}}})
            self.assertEqual(merge(host, old, spec), old)

    def test_malformed_enable_flags_never_count_as_a_valid_install(self):
        for host in HOSTS:
            for key, value in (("enabled", 0), ("enabled", "false"),
                               ("enabled", "true"), ("disabled", "false"),
                               ("enabled", []), ("disabled", {})):
                with self.subTest(host=host, key=key, value=value):
                    if host == "codex":
                        raw = (definition(host) + "\n" + key + " = " + json.dumps(value)).encode()
                    elif host == "deepseek":
                        plugin = yaml_plugin()
                        plugin["config"][key] = value
                        raw = patch(plugin)
                    else:
                        doc = json.loads(definition(host))
                        doc[JSON_KEYS[host]][NAME][key] = value
                        raw = encoded(doc)
                    self.reject(host, raw)

    def test_toml_preserves_comments_and_custom_timeouts(self):
        original = b'# original\n[ui]\ntheme="light"\n[mcp_servers.peer]\ncommand="other"'
        result = self.twice("codex", original)
        self.assertTrue(result.startswith(original))
        parsed = tomllib.loads(result.decode())
        del parsed["mcp_servers"][NAME]
        self.assertEqual(parsed, tomllib.loads(original.decode()))
        custom = result.replace(b"tool_timeout_sec = 300", b"tool_timeout_sec = 500")
        self.assertEqual(merge("codex", custom, definition("codex")), custom)
        self.reject("codex", custom + b"enabled = false\n")
        self.reject("codex", b"[x]\na=1\na=2")
        self.reject("codex", b"mcp_servers = []")

    def test_yaml_block_patch_retains_unknown_tags_comments_and_end_marker(self):
        old = ("---\n# old patch\n- insert:\n    - id: demo\n      name: unrelated\n"
               "      config:\n        pattern: !!js/regexp '/a#b/i'\n"
               "        text: !expr 'unchanged # literal'\n").encode()
        result = self.twice("deepseek", old + b"...\n")
        self.assertTrue(result.startswith(old))
        self.assertTrue(result.endswith(b"...\n"))
        # BaseLoader preserves scalar strings and never executes custom tags.
        rows = yaml.load(result, Loader=yaml.BaseLoader)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["insert"][0]["name"], DSH_PLUGIN)

    def test_yaml_flow_list_and_comment_only(self):
        for old in (b"# keep\n[]", b"# keep\n", b"# keep\n[{insert: []}]"):
            with self.subTest(old=old):
                result = self.twice("deepseek", old)
                self.assertTrue(result.startswith(b"# keep\n"))
                self.assertEqual(result.count(DSH_ID.encode()), 1)

    def test_yaml_unrelated_plugins_must_not_satisfy_or_block_install(self):
        for config in ({"serverName": NAME}, json.loads(definition("deepseek")),
                       {"nested": {"serverName": NAME, "id": DSH_ID}}):
            with self.subTest(fields=list(config)):
                other = {"id": "peer", "name": "unrelated", "config": config}
                result = self.twice("deepseek", patch(other))
                rows = yaml.safe_load(result)
                plugins = [item for row in rows for item in row["insert"]]
                self.assertCountEqual(plugins, [other, yaml_plugin()])

    def test_yaml_disabled_state_uses_booleans(self):
        for scope in ("plugin", "config"):
            for key in ("enabled", "disabled"):
                for value in (True, False):
                    with self.subTest(scope=scope, key=key, value=value):
                        plugin = yaml_plugin()
                        row = plugin if scope == "plugin" else plugin["config"]
                        row[key] = value
                        raw = patch(plugin)
                        if value == (key == "enabled"):
                            self.assertEqual(merge("deepseek", raw, definition("deepseek")), raw)
                        else:
                            self.reject("deepseek", raw)

    def test_yaml_official_peer_with_different_name_is_kept(self):
        peer = yaml_plugin(id="peer-id")
        peer["config"].update(serverName="peer", command="unrelated")
        rows = yaml.safe_load(self.twice("deepseek", patch(peer)))
        items = [item for row in rows for item in row["insert"]]
        self.assertCountEqual(items, [peer, yaml_plugin()])

    def test_yaml_id_collisions_duplicates_and_malformed_roots(self):
        for raw in (b"not-a-list: true", b"- insert: [", b"- insert: []\n  insert: []",
                    patch(yaml_plugin(name="other")), patch(yaml_plugin(config={})),
                    patch(yaml_plugin(), yaml_plugin(id="another-id"))):
            with self.subTest(raw=raw[:32]):
                self.reject("deepseek", raw)


if __name__ == "__main__":
    unittest.main()
