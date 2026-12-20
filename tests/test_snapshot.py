"""Offline source recovery and integrity tests in disposable projects. No SDK or device calls."""
import base64
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

MCP = Path(__file__).resolve().parents[1]/"MCP"
NATIVE = sys.platform == "win32" and sys.version_info >= (3, 12)
if NATIVE:
    sys.path.insert(0, str(MCP))
    import project_source as source
    import studio_board as board
    import studio_core as core
    import studio_snapshot as snaps


@unittest.skipUnless(NATIVE, "Windows Studio uses Python 3.12+")
class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root/"MCP"
        self.home.mkdir()
        self.projects = self.root/"Projects"
        self.name = "SavedCode"
        self.base = self.projects/self.name
        self.main = self.base/"applications"/"main.c"
        self.main.parent.mkdir(parents=True)
        self.original = b"\xef\xbb\xbfint main(void)\r\n{\n    return 0;\r\n}"
        self.main.write_bytes(self.original)
        self.header = self.base/"board"/"pins.h"
        self.header.parent.mkdir()
        self.header.write_bytes(b"#define LED 9\r\n")
        self.config = self.base/"rtconfig.h"
        self.config.write_bytes(b"#define SAMPLES 3\n")
        self.link = self.base/"board"/"link.lds"
        self.link.write_bytes(b"ENTRY(Reset_Handler)\n")
        (self.base/".project").write_text("<projectDescription><name>SavedCode</name></projectDescription>")
        (self.base/".cproject").write_text('<cproject><configuration name="Debug" artifactName="test"/></cproject>')
        for p in (patch.multiple(core, HERE=self.home, PROJECTS=self.projects, HEADLESS=self.home/"state"/"build",
                                 DESKTOP=self.root/"Workspace", LOGS=self.home/"logs"),
                  patch.object(core.sp, "Popen", side_effect=AssertionError("snapshot started a process"))):
            p.start()
            self.addCleanup(p.stop)

    def commit(self, action="create", snapshot_id="", project=None):
        name = project or self.name
        preview = snaps.snapshot(name, action, snapshot_id)
        self.assertFalse(preview["applied"])
        return snaps.snapshot(name, action, snapshot_id, apply=True, expected_sha256=preview["plan_sha256"])

    def test_scope_exact_bytes_added_files_retained_and_backup(self):
        excluded = [".cproject", ".project", ".settings/state.ini", "Debug/app.c", "drivers/device.h",
                    "applications/memo.txt", "board/profile.json", "board/Debug/tool.c", "rt-thread/src/kernel.c"]
        for name in excluded[2:]:
            path = self.base/name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"do not edit")
        before = {name:(self.base/name).read_bytes() for name in excluded}
        preview = snaps.snapshot(self.name, "create", limit=2)
        self.assertEqual(preview["file_count"], 4)
        self.assertTrue(preview["more"])
        self.assertEqual(len(preview["files"]), 2)
        self.assertFalse(snaps._folder(self.name).exists())
        item = self.commit()
        key = item["snapshot_id"]
        self.main.write_bytes(b"int main(){}\n")
        self.header.unlink()
        extra = self.base/"applications"/"user.c"
        extra.write_bytes(b"int added;")
        diff = snaps.snapshot(self.name, "diff", key)
        self.assertEqual(diff["diff_direction"], "current_to_snapshot")
        self.assertEqual(diff["changes"][0]["before"], snaps.source.digest(self.main.read_bytes()))
        self.assertEqual(diff["changes"][0]["after"], snaps.source.digest(self.original))
        self.assertIn("-int main(){}", diff["changes"][0]["diff"])
        self.assertEqual(diff["change_count"], 2)
        self.assertEqual(diff["retained_files"], ["applications/user.c"])
        self.assertEqual([x["status"] for x in diff["changes"]], ["modified", "missing", "retained"])
        self.assertFalse(self.header.exists())
        preview = snaps.snapshot(self.name, "restore", key, limit=1)
        restored = snaps.snapshot(self.name, "restore", key, True, preview["plan_sha256"])
        self.assertTrue(restored["rebuild_required"])
        self.assertEqual(self.main.read_bytes(), self.original)
        self.assertEqual(self.header.read_bytes(), b"#define LED 9\r\n")
        self.assertEqual(extra.read_bytes(), b"int added;")
        self.assertEqual(before, {name:(self.base/name).read_bytes() for name in excluded})
        self.assertFalse(snaps.snapshot(self.name, "restore", key)["can_apply"])
        versions = snaps.snapshot(self.name, limit=1)
        self.assertTrue(versions["more"])
        self.assertEqual(versions["total"], 2)
        self.assertEqual(versions["snapshots"][0]["snapshot_id"], restored["before_snapshot_id"])
        self.assertEqual(snaps.snapshot(self.name, offset=1)["snapshots"][0]["snapshot_id"], key)
        self.commit("restore", restored["before_snapshot_id"])
        self.assertEqual(self.main.read_bytes(), b"int main(){}\n")
        self.assertTrue(self.header.exists())  # Extra after the backup, never auto-deleted.

    def test_argument_and_stale_plan_rejections(self):
        for args in (dict(action="delete"), dict(action="list", apply=True),
                     dict(action="create", snapshot_id="a"*64), dict(action="create", apply=True),
                     dict(action="create", apply=1), dict(action="restore", snapshot_id="../file.json"),
                     dict(action="diff", snapshot_id="a"*64, apply=True), dict(limit=True),
                     dict(offset=-1), dict(limit=0), dict(limit=101)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                snaps.snapshot(self.name, **args)
        old_plan = snaps.snapshot(self.name, "create")["plan_sha256"]
        self.main.write_bytes(b"int v1;\n")
        with self.assertRaises(ValueError):
            snaps.snapshot(self.name, "create", apply=True, expected_sha256=old_plan)
        key = self.commit()["snapshot_id"]
        self.main.write_bytes(b"int v2;\n")
        preview = snaps.snapshot(self.name, "restore", key, limit=1)
        self.link.write_bytes(b"ENTRY(Changed)\n")
        with self.assertRaises(ValueError):
            snaps.snapshot(self.name, "restore", key, True, preview["plan_sha256"])
        self.assertEqual(self.main.read_bytes(), b"int v2;\n")
        self.assertEqual(snaps.snapshot(self.name)["total"], 1)

    def test_generated_configuration_and_hard_links(self):
        key = self.commit()["snapshot_id"]
        (self.base/"Kconfig").touch()
        (self.base/".config").touch()
        self.config.write_bytes(b"generated\n")
        preview = snaps.snapshot(self.name, "create")
        self.assertEqual(preview["scope"]["rtconfig_h"], "generated_excluded")
        self.assertNotIn("rtconfig.h", [n["path"] for n in preview["files"]])
        with self.assertRaisesRegex(ValueError, "generated"):
            snaps.snapshot(self.name, "restore", key)
        self.assertEqual(self.config.read_bytes(), b"generated\n")
        other = self.root/"hardlink.c"
        other.hardlink_to(self.main)
        with self.assertRaises(ValueError):
            snaps.snapshot(self.name, "create")

    def test_integrity_cross_project_and_unsafe_targets(self):
        (self.base/"board"/"Debug").mkdir()
        key = self.commit()["snapshot_id"]
        path = snaps._folder(self.name)/(key+".json")
        original = path.read_bytes()
        other = "Another"
        shutil.copytree(self.base, self.projects/other)
        (self.projects/other/".project").write_bytes(b"<projectDescription><name>Another</name></projectDescription>")
        foreign = snaps._folder(other)
        foreign.mkdir(parents=True)
        (foreign/path.name).write_bytes(original)
        with self.assertRaises(ValueError):
            snaps.snapshot(other, "restore", key)
        path.write_bytes(original+b"\n")
        self.assertFalse(snaps.snapshot(self.name)["snapshots"][0]["verified"])
        with self.assertRaises(ValueError):
            snaps.snapshot(self.name, "diff", key)
        for name in ("../other.c", ".project", "rt-thread/src/core.c", "board/profile.json", "board/AUX.h",
                     "applications/../.project", "board/Debug/hidden.c"):
            document = json.loads(original)
            document["files"][name] = base64.b64encode(b"bad").decode()
            data = snaps._json(document)
            digest = source.digest(data)
            (path.parent/(digest+".json")).write_bytes(data)
            with self.subTest(name=name), self.assertRaises(ValueError):
                snaps.snapshot(self.name, "restore", digest)
        self.assertEqual(self.main.read_bytes(), self.original)

    def test_deleted_and_recreated_project_with_same_name_cannot_replay_history(self):
        key = self.commit()["snapshot_id"]
        self.base.rename(self.projects/"prior")
        shutil.copytree(self.projects/"prior", self.base)
        with self.assertRaisesRegex(ValueError, "another project"):
            snaps.snapshot(self.name, "restore", key)

    def test_rollback_on_mid_write_failure_and_do_not_clobber_editor(self):
        key = self.commit()["snapshot_id"]
        self.link.write_bytes(b"ENTRY(before)\n")
        self.header.write_bytes(b"int before;\n")
        original_replace = snaps._replace
        for race in (False, True):
            self.main.write_bytes(b"int user;\n")
            attempts = []

            def fail(base, name, before, after):
                attempts.append(name)
                if len(attempts) == 3:
                    if race:
                        self.main.write_bytes(b"int other_writer;\n")
                    raise PermissionError("file in use")
                original_replace(base, name, before, after)

            with self.subTest(race=race), patch.object(snaps, "_replace", side_effect=fail):
                message = "Rollback incomplete" if race else "Rolled back"
                with self.assertRaisesRegex(RuntimeError, message) as error:
                    self.commit("restore", key)
                self.assertIn("before_snapshot_id=", str(error.exception))
                self.assertEqual(self.link.read_bytes(), b"ENTRY(before)\n")
                self.assertEqual(self.header.read_bytes(), b"int before;\n")
                self.assertEqual(self.main.read_bytes(), b"int other_writer;\n" if race else b"int user;\n")
        self.assertFalse(list(self.base.rglob("*.tmp")))

    def test_rollback_created_file_and_concurrent_new_target(self):
        key = self.commit()["snapshot_id"]
        self.main.unlink()
        self.header.unlink()
        replace = snaps._replace

        def race(base, name, before, after):
            if name == "board/pins.h":
                self.header.write_bytes(b"int added_by_other_writer;")
            replace(base, name, before, after)

        with patch.object(snaps, "_replace", side_effect=race), self.assertRaisesRegex(RuntimeError, "Rolled back"):
            self.commit("restore", key)
        self.assertFalse(self.main.exists())
        self.assertEqual(self.header.read_bytes(), b"int added_by_other_writer;")

    def test_hardware_registration_is_never_rewritten(self):
        for folder in ("templates", "board_templates"):
            shutil.copytree(MCP/folder, self.home/folder)
        name = "BoardProfile"
        args = (name, "STM32F407ZGT6", "custom-f407zg")
        board.create(*args, apply=True, expected_sha256=board.create(*args)["plan_sha256"])
        record = self.home/"state"/"board-projects"/(name+".json")
        original = record.read_bytes()
        valid = self.commit(project=name)["snapshot_id"]
        header = self.projects/name/"board"/"board.h"
        header.write_bytes(header.read_bytes()+b"\n/* drift */\n")
        drifted = self.commit(project=name)["snapshot_id"]
        self.assertEqual(self.commit("restore", valid, name)["board_registration"], "matched")
        result = self.commit("restore", drifted, name)
        self.assertEqual(result["board_registration"], "mismatch")
        self.assertFalse(result["hardware_authorized"])
        self.assertEqual(original, record.read_bytes())
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            board.identify(name)
