"""Exercise real Windows locks and build lifecycle with synthetic CDT output in a private root."""
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

MCP = Path(__file__).resolve().parents[1]/"MCP"
NATIVE = sys.platform == "win32" and sys.version_info >= (3, 12)
if NATIVE:
    import msvcrt
    sys.path.insert(0, str(MCP))
    import studio_core as core
    import studio_diagnosis as diagnosis


@unittest.skipUnless(NATIVE, "Windows Studio uses Python 3.12+ and msvcrt")
class BuildSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        home = root/"MCP"
        self.project = "Safety"
        self.base = root/"Projects"/self.project
        self.elf = self.base/"Debug"/"test.elf"
        self.log = home/"logs"/"build-Safety-Debug.log"
        self.record = home/"state"/"Safety-Debug.json"
        self.ws = home/"state"/"build-workspace"
        self.source = self.base/"main.c"
        self.log.parent.mkdir(parents=True)
        self.elf.parent.mkdir(parents=True)
        self.source.write_bytes(b"int main(void) {return 0;}\n")
        (self.base/".project").write_bytes(b"<projectDescription><name>Safety</name></projectDescription>")
        (self.base/".cproject").write_bytes(b'<cproject><configuration name="Debug" artifactName="test"/></cproject>')
        binding = self.ws/".metadata/.plugins/org.eclipse.core.resources/.projects/Safety/.location"
        binding.parent.mkdir(parents=True)
        value = ("URI//"+self.base.as_uri()).encode("utf-8")
        binding.write_bytes(bytes.fromhex("40b18b8123bc00141a2596e7a393be1e") + len(value).to_bytes(2, "big")
                            + value + bytes.fromhex("c058fbf323bc00141a51f38c7bbb77c6"))
        self.launch = MagicMock(side_effect=self._process)
        self.tools = {"gcc":"1"*64, "make":"2"*64}
        self.mode = "success"
        self.version = MagicMock(return_value={"gcc":"5.4.1"})
        for p in (patch.multiple(core, HERE=home, PROJECTS=root/"Projects", HEADLESS=self.ws,
                                 DESKTOP=root/"Workspace", LOGS=self.log.parent,
                                 build_versions=self.version, toolchain_snapshot=lambda:self.tools,
                                 process_environment=lambda:{}, headless_launcher=lambda:["unreachable"]),
                  patch.object(core.sp, "Popen", self.launch)):
            p.start()
            self.addCleanup(p.stop)
        self.assertTrue(core.build(self.project)["ok"])
        self.prior = self._bytes()
        self.launch.reset_mock()
        self.version.reset_mock()

    def _process(self, cmd, *, stdout, **kwargs):
        # A previous successful record must already be retired at process creation.
        if self.record.is_file():
            self.assertNotEqual(json.loads(self.record.read_bytes())["status"], "succeeded")
        process = MagicMock()
        process.__enter__.return_value = process

        def wait(timeout=None):
            if timeout is None:
                return 1
            self.assertEqual(json.loads(self.record.read_bytes())["status"], "started")
            with self.assertRaises(ValueError):
                core.checked_build(self.project)
            stdout.write(b"*** Build of configuration Debug for project Safety ***\n")
            if self.mode == "timeout":
                raise core.sp.TimeoutExpired(cmd, timeout)
            if self.mode == "interrupt":
                raise OSError("process wait interrupted")
            if self.mode == "failure":
                stdout.write(b"../main.c:2:3: error: expected ';'\nBuild Failed. 1 error, 0 warnings.\n")
                return 1
            if self.mode == "success":
                image = bytearray(52)
                image[:6] = b"\x7fELF\x01\x01"
                struct.pack_into("<HH", image, 16, 2, 40)
                self.elf.write_bytes(image + self.source.read_bytes())
            stdout.write(b"Build Finished. 0 errors, 0 warnings.\n")
            return 0

        process.wait.side_effect = wait
        return process

    def _bytes(self):
        return [p.read_bytes() for p in (self.record, self.log, self.elf)]

    def _blocked(self, code):
        self.assertEqual(self.prior, self._bytes())
        self.assertEqual(core.checked_build(self.project)[0], self.elf)
        row = diagnosis.diagnostics(self.project)
        self.assertTrue(row["current_artifact"])
        self.assertTrue(row["last_success"]["log_verified"])
        self.assertEqual(row["last_attempt"]["status"], "blocked")
        self.assertFalse(row["last_attempt"]["launched"])
        self.assertEqual(row["advice"][0]["code"], code)

    def test_busy_before_any_process(self):
        with (self.ws/".metadata"/".lock").open("x+b") as lock:
            lock.write(b"x")
            lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                with self.assertRaises(core.WorkspaceBusy):
                    core.build(self.project)
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        self.launch.assert_not_called()
        self.version.assert_not_called()
        self._blocked("workspace_busy")

    def test_busy_after_initial_check(self):
        for n in (1, 2, 3):
            with self.subTest(n=n), patch.object(core, "workspace_busy", side_effect=[False]*n+[True]):
                with self.assertRaises(core.WorkspaceBusy):
                    core.build(self.project)
                self.launch.assert_not_called()
                self._blocked("workspace_busy")

    def test_launcher_and_spawn_failures_preserve_authority(self):
        with patch.object(core, "headless_launcher", side_effect=FileNotFoundError("studio.ini")):
            with self.assertRaises(FileNotFoundError):
                core.build(self.project)
        self._blocked("launch_io")
        self.launch.side_effect = PermissionError("cannot create process")
        with self.assertRaises(PermissionError):
            core.build(self.project)
        self._blocked("launch_io")
        self.launch.assert_called_once()

    def test_busy_does_not_bypass_elf_source_or_toolchain_verification(self):
        for path in (self.source, self.elf, None):
            with self.subTest(path=path), patch.object(core, "workspace_busy", return_value=True):
                with self.assertRaises(core.WorkspaceBusy):
                    core.build(self.project)
                if path:
                    prior = path.read_bytes()
                    path.write_bytes(prior+b"changed")
                else:
                    self.tools["gcc"] = "3"*64
                with self.assertRaises(ValueError):
                    core.checked_build(self.project)
                result = diagnosis.diagnostics(self.project)
                self.assertFalse(result["current_artifact"])
                self.assertFalse(result["last_success"]["current_artifact"])
                self.assertIn("stale_artifact", [a["code"] for a in result["advice"]])
                if path:
                    path.write_bytes(prior)

    def test_failure_repeated_block_and_recovery(self):
        self.mode = "failure"
        self.assertFalse(core.build(self.project)["ok"])
        self.assertEqual(self.elf.read_bytes(), self.prior[2])
        with self.assertRaisesRegex(ValueError, "did not succeed"):
            core.checked_build(self.project)
        row = diagnosis.diagnostics(self.project)
        self.assertFalse(row["last_success"]["current_artifact"])
        self.assertEqual(Path(row["last_success"]["log"]).read_bytes(), self.prior[1])
        self.assertEqual(row["last_attempt"]["status"], "failed")
        self.assertEqual(row["advice"][0]["code"], "syntax")
        self.assertEqual(row["advice"][0]["line"], 2)
        with patch.object(core, "workspace_busy", return_value=True):
            with self.assertRaises(core.WorkspaceBusy):
                core.build(self.project)
        with self.assertRaises(ValueError):
            core.checked_build(self.project)
        self.mode = "unchanged"
        self.assertFalse(core.build(self.project)["ok"])
        with self.assertRaises(ValueError):
            core.checked_build(self.project)
        self.mode = "success"
        self.source.write_bytes(b"int main(void) {return 1;}\n")
        self.assertTrue(core.build(self.project)["ok"])
        self.assertTrue(diagnosis.diagnostics(self.project)["last_success"]["current_artifact"])

    def test_timeout_and_interruption_do_not_resume_old_firmware(self):
        self.mode = "timeout"
        self.assertEqual(core.build(self.project)["exit_code"], 124)
        self.assertEqual(diagnosis.diagnostics(self.project)["advice"][0]["code"], "timeout")
        self.mode = "interrupt"
        with self.assertRaisesRegex(OSError, "interrupted"):
            core.build(self.project)
        with self.assertRaises(ValueError):
            core.checked_build(self.project)
        row = diagnosis.diagnostics(self.project)
        self.assertEqual(row["last_attempt"]["code"], "build_interrupted")
        self.assertEqual(Path(row["last_success"]["log"]).read_bytes(), self.prior[1])

    def test_archived_success_link_is_not_an_authoritative_record(self):
        self.mode = "failure"
        self.assertFalse(core.build(self.project)["ok"])
        archive = core.build_history_file(self.project, "Debug", "success.json")
        self.record.unlink()
        self.record.hardlink_to(archive)
        with self.assertRaisesRegex(ValueError, "unlinked"):
            core.checked_build(self.project)
