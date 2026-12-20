"""Use the real log parser with saved text. Never invoke the toolchain or Studio."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

MCP = Path(__file__).resolve().parents[1]/"MCP"
NATIVE = sys.platform == "win32" and sys.version_info >= (3, 12)
if NATIVE:
    sys.path.insert(0, str(MCP))
    import studio_artifacts as artifacts
    import studio_core as core
    import studio_diagnosis as diagnosis


@unittest.skipUnless(NATIVE, "Windows Studio uses Python 3.12+")
class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        base = root/"Projects"/"Example"
        base.mkdir(parents=True)
        (base/".project").write_bytes(b"<projectDescription><name>Example</name></projectDescription>")
        (base/".cproject").write_bytes(b'<cproject><configuration name="Debug" artifactName="test"/></cproject>')
        self.home = root/"MCP"
        self.log = self.home/"logs"/"build-Example-Debug.log"
        self.log.parent.mkdir(parents=True)
        for p in (patch.multiple(core, HERE=self.home, PROJECTS=root/"Projects", LOGS=self.log.parent,
                                 HEADLESS=self.home/"state"/"build", DESKTOP=root/"Workspace"),
                  patch.object(core.sp, "Popen", side_effect=AssertionError("unexpected process"))):
            p.start()
            self.addCleanup(p.stop)

    def test_original_fields_and_no_prior_build(self):
        old = artifacts.diagnostics("Example")
        result = diagnosis.diagnostics("Example")
        self.assertEqual(old, {k:result[k] for k in old})
        self.assertIsNone(result["last_attempt"])
        self.assertIsNone(result["last_success"])
        self.assertEqual(result["advice"][0]["code"], "not_built")
        self.assertEqual(result["recommended_action"], result["advice"][0]["steps"][0])
        for bad in (-1, True, 0, 51):
            with self.assertRaises(ValueError):
                diagnosis.diagnostics("Example", limit=bad)

    def test_common_build_failures(self):
        cases = {
            "missing_header":"rtthread.h: No such file or directory",
            "missing_library":"cannot find -lrtt",
            "linker_script":"cannot open linker script file board/link.lds",
            "missing_input":"No rule to make target 'missing.c'",
            "memory_overflow":"region 'FLASH' overflowed by 234 bytes",
            "undefined_reference":"undefined reference to 'rt_thread_create'",
            "duplicate_definition":"multiple definition of 'main'",
            "declaration":"implicit declaration of function 'rt_kprintf'",
            "syntax":"expected ';' before 'return'",
            "output_locked":"cannot open output file rtthread.elf: Permission denied",
            "toolchain_missing":"cannot execute 'cc1': CreateProcess: No such file or directory",
            "timeout":"Studio headless operation timed out.",
        }
        for code, text in cases.items():
            with self.subTest(code=code):
                self.log.write_text(f"[sample]: fatal error: spare.h: No such file\n"
                                    f"../applications/main.c:11:4: error: {text}\n"
                                    f"Build Failed. 1 error, 0 warnings.\n", encoding="utf-8")
                result = diagnosis.diagnostics("Example")
                self.assertFalse(result["current_artifact"])
                self.assertEqual(result["ignored_sample_lines"], 1)
                item, = result["advice"]
                self.assertEqual((item["code"], item["severity"]), (code, "error"))
                self.assertEqual((item["file"], item["line"], item["column"]), ("applications/main.c", 11, 4))
                self.assertTrue(item["steps"] and item["tools"] and item["message"])
                self.assertNotIn(text, item["message"])

    def test_deduplicated_first_location_and_bounded_output(self):
        self.log.write_text("x.c:6: warning: implicit declaration of function 'abc'\n"
                            "x.c:3: 错误: 未定义的引用 'rt_tick_get'\n"
                            "x.c:5: 错误: 未定义的引用 'rt_tick_get'\n"
                            "ld: region 'RAM' overflowed by 42 bytes\n"
                            "collect2: error: ld returned 1 exit status\n"
                            "Build Failed. 3 errors, 1 warning.\n", encoding="utf-8")
        full = diagnosis.diagnostics("Example")
        self.assertEqual([item["code"] for item in full["advice"]],
                         ["undefined_reference", "memory_overflow", "declaration"])
        self.assertEqual(full["advice"][0]["line"], 3)
        self.assertEqual(full["advice"][-1]["severity"], "warning")
        small = diagnosis.diagnostics("Example", limit=1)
        self.assertEqual(small["advice"], full["advice"][:1])
        self.assertTrue(small["truncated"])

    def test_unverified_log_is_never_used_for_current_guidance(self):
        self.log.write_text("x.c:1: error: syntax error\nBuild Failed. 1 error, 0 warnings.\n")
        core.atomic_data(self.home/"state"/"Example-Debug.json", dict(
            project="Example", configuration="Debug", status="succeeded", build_log_sha256="0"*64))
        result = diagnosis.diagnostics("Example")
        self.assertEqual(result["status"], "unverified")
        self.assertEqual([x["code"] for x in result["advice"]], ["unverified"])
        self.assertFalse(result["last_success"]["current_artifact"])
        self.assertFalse(result["last_success"]["log_verified"])
        self.assertIsNone(result["last_success"]["log"])

    def test_history_without_matching_project_or_log_cannot_be_promoted(self):
        self.log.write_text("Build Failed. 1 error, 0 warnings.\n")
        archived = core.build_history_file("Example", "Debug", "success.json")
        core.atomic_data(archived, dict(project="Other", configuration="Debug", status="succeeded"))
        self.assertIsNone(diagnosis.diagnostics("Example")["last_success"])
        data = json.loads(archived.read_bytes())
        core.atomic_data(archived, dict(data, project="Example", build_log_sha256="1"*64))
        archived.with_suffix(".log").write_text("modified\n")
        result = diagnosis.diagnostics("Example")
        self.assertFalse(result["last_success"]["log_verified"])
        self.assertFalse(result["current_artifact"])

    def test_corrupt_auxiliary_history_does_not_hide_current_error(self):
        self.log.write_text("file.c:1:2: error: expected ';'\nBuild Failed. 1 error, 0 warnings.\n")
        for name in ("attempt.json", "success.json"):
            path = core.build_history_file("Example", "Debug", name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{invalid")
        result = diagnosis.diagnostics("Example")
        self.assertEqual(result["advice"][0]["code"], "syntax")
        self.assertFalse(result["current_artifact"])
        self.assertIsNone(result["last_success"])
