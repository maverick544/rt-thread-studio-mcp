"""No real accounts, Studio, registry access, network or MCP service required."""
import codecs
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "installer"))
from changes import Change, commit, digest, encode, read, receipt, undo_change
from deployment import LOCK, deploy
from formats import Problem
from profiles import CLIENTS, SKILL, default_root, destinations, local
from runtime import HISTORY, RECORD, package, runtime_plan
from setup_service import profile_plan, skill_payload, undo


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = package()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.root = self.temp / "service"
        self.person = self.temp / "合成 用户"
        self.targets = destinations(self.root, self.person)
        self.home = self.root / "MCP"
        self.skill = skill_payload(self.files, self.home)
        self.ide = self.temp / "IDE"

    @staticmethod
    def store(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def plan(self, host, history=None):
        return profile_plan(self.targets[host], self.home, self.skill, history or [])

    def test_non_ascii_app_data_suggests_stable_english_folder(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.person)}):
            self.assertTrue(str(default_root()).isascii())
            self.assertEqual(default_root(), default_root())
            self.assertFalse(self.person.exists())

    def test_upgrade_with_removed_inputs_needs_explicit_migration(self):
        old = {"MCP/server.py": b"v1", "MCP/old.py": b"still here"}
        commit(runtime_plan(self.root, self.ide, old))
        with self.assertRaises(Problem):
            runtime_plan(self.root, self.ide, {"MCP/server.py": b"v2"})
        self.assertEqual((self.home / "old.py").read_bytes(), b"still here")

    def upgrade(self):
        commit(runtime_plan(self.root, self.ide, {"MCP/server.py": b"v1"}))
        self.store(self.home / ".venv/Scripts/python.exe", b"prior")
        self.store(self.home / "state/installer-lock.sha256", b"old-stamp")
        self.store(self.root / "Projects/Keep/app.c", b"user project")
        self.store(self.root / HISTORY, b"[]")
        return runtime_plan(self.root, self.ide, {"MCP/server.py": b"v2"})

    def snapshot(self):
        return {f.relative_to(self.root): f.read_bytes() for f in self.root.rglob("*") if f.is_file()}

    def test_download_failure_leaves_install_unchanged(self):
        edits = self.upgrade()
        snapshot = self.snapshot()
        with patch("deployment.run", side_effect=Problem("offline")):
            with self.assertRaises(Problem):
                with deploy(self.root, edits, "uv", lambda _: None):
                    self.fail("should not apply a partial download")
        self.assertEqual(self.snapshot(), snapshot)

    def test_failed_probe_restores_original_environment_and_sources(self):
        edits = self.upgrade()
        snapshot = self.snapshot()

        def staged(args, *_):
            self.store(args[-1] / "Scripts/python.exe", b"new")

        with patch("deployment.run", side_effect=staged), patch("deployment.pip"), \
                patch("deployment.versions_match", return_value=True):
            with self.assertRaisesRegex(Problem, "probe failed"):
                with deploy(self.root, edits, "uv", lambda _: None):
                    self.assertEqual((self.home / "server.py").read_bytes(), b"v2")
                    self.assertEqual((self.home / ".venv/Scripts/python.exe").read_bytes(), b"new")
                    raise Problem("probe failed")
        self.assertEqual(self.snapshot(), snapshot)

    def test_profile_failure_can_revert_source_only_upgrade(self):
        edits = self.upgrade()
        self.store(self.home / "state/installer-lock.sha256", digest(LOCK.read_bytes()).encode())
        snapshot = self.snapshot()
        with patch("deployment.versions_match", return_value=True), patch("deployment.run") as runner:
            with self.assertRaisesRegex(Problem, "commit failed"):
                with deploy(self.root, edits, "uv", lambda _: None):
                    raise Problem("commit failed")
            runner.assert_not_called()
        self.assertEqual(self.snapshot(), snapshot)

    def test_outputs_are_a_scoped_subset(self):
        self.assertIn("installer/wizard.py", self.files)
        self.assertIn("install.cmd", self.files)
        self.assertEqual(set(self.skill), {
            "SKILL.md", "agents/openai.yaml", "references/bridge.md", "references/evidence.md",
            "references/hardware.md", "references/preflight.md", "references/waveform.md",
            "references/workflows.md", "scripts/show_scope.py", "scripts/studio_mcp.py",
            "scripts/verify_trace.py",
        })
        for name in ("docs/guide.zh-CN.html","docs/guide.zh-CN.pdf","docs/field-guide.zh-CN.md",
                     "MCP/sdk-catalog.json","tools/check_board_elf.py","examples/clients/deepseek.mjs"):
            self.assertIn(name, self.files)
        for name in self.files:
            self.assertNotIn(".venv", name)
            self.assertNotIn("node_modules", name)
            self.assertNotIn("studio.local.json", name)
            self.assertFalse(name.startswith(("Projects/", "Workspace/", "MCP/logs/", "MCP/state/")))

    def test_skill_is_bound_once_without_changing_source(self):
        path = "scripts/studio_mcp.py"
        self.assertIn(repr(str(self.home)), self.skill[path].decode("utf8"))
        self.assertIn(str(self.home), self.skill["SKILL.md"].decode("utf8"))
        self.assertNotIn(str(self.home), self.files[f"skills/{SKILL}/SKILL.md"].decode("utf8"))
        compile(self.skill[path], path, "exec")

    def test_binding_survives_heading_edits_and_fails_clearly_without_body(self):
        key = f"skills/{SKILL}/SKILL.md"
        intro = b"---\nname: rt-thread-studio\n---\n\nIntro"
        body = b"\n\n## First step\n\nText\n"
        files = {**self.files, key: intro + body}
        bound = skill_payload(files, self.home)["SKILL.md"]
        self.assertTrue(bound.startswith(intro + b"\n\n") and bound.endswith(body))
        self.assertEqual(bound.count(str(self.home / ".venv/Scripts/python.exe").encode()), 1)
        self.assertEqual(files[key], intro + body)
        with self.assertRaises(Problem):
            skill_payload({**files, key: intro}, self.home)

    def test_sandbox_ignores_machine_profile_variables(self):
        overrides = {key: str(self.temp / "excluded") for key in
                     ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "APPDATA", "DSH_HOME", "AGENTS_HOME", "COPILOT_HOME")}
        with patch.dict(os.environ, overrides):
            targets = destinations(self.root, self.person)
        for key, target in targets.items():
            prefix = self.root if key == "portable" else self.person
            self.assertTrue(target.config.is_relative_to(prefix))
            self.assertTrue(target.skill.is_relative_to(prefix))

    def test_config_reversible_without_copy_of_settings(self):
        for host, original in [
            ("codex", codecs.BOM_UTF8 + b'# fixture\r\npreference="private_value"\r\n'),
            ("claude", b'{"dark":false,"mcpServers":{"other":{"command":"private_value"}}}'),
            ("cursor", b'// private_value\n{"mcpServers":{},}\n'),
            ("vscode", b'{ "inputs":["private_value"], "servers": {}}'),
            ("deepseek", b'# private_value\n- insert: []\n'),
            ("portable", None), ("codex", b""), ("claude", b"  "),
        ]:
            with self.subTest(host=host, empty=not original):
                target = self.targets[host]
                if original is not None:
                    self.store(target.config, original)
                plan = self.plan(host)
                self.assertEqual(len(plan), len(self.skill) + 1)
                records = [receipt(change, host, key) for key, change in plan.items()]
                self.assertNotIn(b"private_value", encode(records))
                self.assertEqual(commit(plan.values()), 1 + len(self.skill))
                self.assertEqual(self.plan(host, [records]), {})
                commit([undo_change(row, plan[row["key"]].path) for row in records])
                self.assertEqual(read(target.config), original)
                self.assertFalse((target.skill / "SKILL.md").exists())

    def test_concurrent_edit_rolls_back_previous_file(self):
        a, b = self.person / "a", self.person / "b"
        self.store(a, b"prior")
        self.store(b, b"changed-by-client")
        with self.assertRaises(Problem):
            commit([Change(a, b"prior", b"updated"), Change(b, b"prior", b"updated")])
        self.assertEqual(a.read_bytes(), b"prior")
        self.assertEqual(b.read_bytes(), b"changed-by-client")
        self.assertEqual(set(self.person.iterdir()), {a, b})

    def test_new_files_rolled_back_on_os_error(self):
        plan = list(self.plan("claude").values())
        original = Change.write

        def fail(item):
            if item == plan[4]:
                raise PermissionError("synthetic")
            original(item)
        with patch.object(Change, "write", fail), self.assertRaises(PermissionError):
            commit(plan)
        self.assertFalse(any(item.path.exists() for item in plan))

    def test_modified_config_blocks_undo_of_entire_batch(self):
        plan = self.plan("vscode")
        rows = [receipt(item, "vscode", key) for key, item in plan.items()]
        commit(plan.values())
        self.store(self.root / RECORD, b"{}")
        data = encode([rows])
        self.store(self.root / HISTORY, data)
        config = self.targets["vscode"].config
        config.write_bytes(config.read_bytes() + b"\n// edited")
        with self.assertRaises(Problem):
            undo(self.root, self.targets, [rows], data, self.skill, [], lambda _: None)
        self.assertTrue(all(e.path.exists() for e in plan.values()))
        self.assertEqual((self.root / HISTORY).read_bytes(), data)

    def test_undo_refuses_arbitrary_path(self):
        edit = self.plan("cursor")["config"]
        row = receipt(edit, "cursor", "config")
        edit.write()
        row["path"] = str(self.temp / "any")
        with self.assertRaises(Problem):
            undo_change(row, edit.path)
        self.assertEqual(edit.path.read_bytes(), edit.after)

    def test_conflicts_preserve_foreign_skill_and_mcp(self):
        target = self.targets["codex"]
        self.store(target.skill / "SKILL.md", b"handwritten")
        with self.assertRaises(Problem):
            self.plan("codex")
        self.assertEqual((target.skill / "SKILL.md").read_bytes(), b"handwritten")
        self.assertFalse(target.config.exists())
        existing = b'{"mcpServers":{"rtthread_studio":{"command":"another"}}}'
        self.store(self.targets["cursor"].config, existing)
        with self.assertRaises(Problem):
            self.plan("cursor")
        self.assertEqual(self.targets["cursor"].config.read_bytes(), existing)

    def test_only_selected_clients_are_changed(self):
        for host in CLIENTS:
            with self.subTest(host=host):
                changes = self.plan(host)
                for name, target in self.targets.items():
                    if {name, host} == {"vscode", "copilot"}:
                        self.assertNotEqual(target.config, self.targets[host].config)
                        self.assertEqual(target.skill, self.targets[host].skill)
                    elif name != host:
                        self.assertTrue(all(item.path != target.config and not item.path.is_relative_to(target.skill)
                                            for item in changes.values()))
        self.assertFalse(self.person.exists())
        self.assertFalse(self.root.exists())

    def test_no_service_installed_under_skill_or_config(self):
        target = self.targets["cursor"]
        for prefix in (target.skill, target.config):
            with self.assertRaises(Problem):
                profile_plan(target, prefix / "runtime/MCP", self.skill, [])
        self.assertFalse(self.person.exists())

    def test_reject_overlapping_ide_existing_tree_and_bad_paths(self):
        for root in (self.ide, self.ide / "sub", self.temp):
            with self.assertRaises(Problem):
                runtime_plan(root, self.ide, self.files)
        self.store(self.root / "mine", b"own")
        with self.assertRaises(Problem):
            runtime_plan(self.root, self.ide, self.files)
        with self.assertRaises(Problem):
            local("relative", "root")
        with self.assertRaises(Problem):
            local(self.temp / ".." / "other", "root")
        self.assertEqual((self.root / "mine").read_bytes(), b"own")

    def test_digest_prevents_overwrite_or_wrong_ide(self):
        files = {"MCP/server.py": b"demo"}
        commit(runtime_plan(self.root, self.ide, files))
        self.assertEqual(runtime_plan(self.root, self.ide, files), [])
        with self.assertRaises(Problem):
            runtime_plan(self.root, self.temp / "other", files)
        (self.home / "server.py").write_bytes(b"local changes")
        with self.assertRaises(Problem):
            runtime_plan(self.root, self.ide, files)


if __name__ == "__main__":
    unittest.main()
