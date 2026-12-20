"""Static checks use real file reads. Any compiler invocation here is a fixed fake."""
from pathlib import Path
import os
import shutil
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch

if __package__:
    from .test_chip_setup import MCP, NATIVE, SdkFixture
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from test_chip_setup import MCP, NATIVE, SdkFixture

if NATIVE:
    import msvcrt
    import studio_board as board
    import studio_core as core
    import studio_environment as env
    import studio_hardware as hw
    import studio_preflight as probe
    import studio_sdk_install as sdk
    import studio_sdk_job as jobs


@unittest.skipUnless(NATIVE,"Studio host tests need Windows with Python 3.12+")
class PreflightTests(SdkFixture,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.args={"chip":self.chip,"board":self.board}
        self.gcc=sdk.install_path(self.fixtures["packages"]["gcc"])
        self.st=sdk.install_path(self.fixtures["packages"]["stlink"])
        # No external program (including a debugger) is permitted in unit tests.
        guard=patch.object(subprocess,"Popen",side_effect=AssertionError("unexpected child process"))
        guard.start()
        self.addCleanup(guard.stop)

    def test_short_names_are_suggestions_only(self):
        for short in ("F407ZGT6","F103C8T6","F103ZET6","F407VGT6"):
            row=self.call(chip=short.lower(),board="")
            self.assertFalse(row["can_apply"] or row["board_profile"] or row["changes"])
            self.assertIsNone(row["chip_id"])
            self.assertEqual(row["candidates"][0],"STM32"+short)
            self.assertFalse(row["capabilities"]["recognized"])
            self.assertFalse(probe.preflight(short,deep=True)["steps"])
        self.assertIn("STM32F407ZG",self.call(chip="F407")["candidates"])
        self.assertFalse(self.call(chip="HT32F52352")["capabilities"]["chip_package"])
        self.assertFalse(self.call(chip="STM32F407ZGTX")["can_apply"])
        for invalid in ("STM32 F407ZGT6","ＳTM32F407ZG","STM32F407ZG"+" "*130):
            with self.assertRaises(ValueError):self.call(chip=invalid)
            with self.assertRaises(ValueError):board.validate(invalid,self.board)

    def test_template_is_not_implied_by_a_known_family(self):
        self.submit(with_sdk=False)
        item=probe.preflight("STM32F407VGT6")
        self.assertTrue(item["ready"] and item["capabilities"]["chip_package"])
        for cap in ("board_profile","hardware_template","deep_check","qemu","flash"):
            self.assertFalse(item["capabilities"][cap])
        self.assertFalse(probe.preflight("STM32F407VGT6",deep=True)["ready"])
        short=env.bringup("FromShort","F407ZGT6","custom-f407zg")
        self.assertFalse(short["can_apply"])
        self.assertIsNone(short["board_plan"])
        self.assertEqual(short["environment"]["candidates"][0],"STM32F407ZGT6")
        named=self.call()["capabilities"]
        self.assertTrue(named["board_profile"] and named["board_package"] and named["flash"])
        custom=self.call(board="custom-f407zg")["capabilities"]
        self.assertTrue(custom["board_profile"] and custom["flash"])
        self.assertFalse(custom["qemu"] or custom["board_package"])
        virtual=self.call(target="qemu")["capabilities"]
        self.assertTrue(virtual["qemu"])
        self.assertFalse(virtual["flash"] or virtual["board_profile"])

    def test_missing_backend_plugin_headers_assembler_linker_and_libraries(self):
        self.assertTrue(self.submit(with_sdk=False)["ready"])
        before=probe.preflight(**self.args)
        self.assertTrue(before["ready"])
        self.assertFalse(before["verified"] or before["steps"] or before["toolchain"]["compiler_verified"])
        for name in ("lib/gcc/arm-none-eabi/5.4.1/cc1.exe","lib/gcc/arm-none-eabi/5.4.1/liblto_plugin-0.dll",
                     "arm-none-eabi/include/stdint.h","arm-none-eabi/include/sys/reent.h",
                     "arm-none-eabi/bin/as.exe","arm-none-eabi/bin/ld.exe",
                     "arm-none-eabi/lib/armv7e-m/fpu/libc_nano.a","lib/gcc/arm-none-eabi/5.4.1/armv7e-m/fpu/libgcc.a"):
            path=self.gcc/name
            data=path.read_bytes()
            with self.subTest(name=name):
                path.unlink()
                plan=self.call(with_sdk=False)
                self.assertEqual(plan["packages"][0]["installed"],"matched")
                self.assertEqual(plan["toolchain"]["missing"],[name])
                self.assertFalse(plan["can_apply"] or plan["ready"])
                path.write_bytes(data+b"changed")
                result=probe.preflight(**self.args,deep=True)
                self.assertEqual(result["toolchain"]["mismatched"],[name])
                self.assertFalse(result["verified"] or result["ready"] or result["steps"])
                self.assertNotEqual(result["toolchain"]["fingerprint"],before["toolchain"]["fingerprint"])
                path.write_bytes(data)
        self.assertTrue(probe.preflight(**self.args)["ready"])

    def test_abi_specific_files(self):
        self.submit(with_sdk=False)
        (self.gcc/"arm-none-eabi/lib/armv7-m/libc.a").unlink()
        self.assertTrue(probe.compiler_status("STM32F407ZGT6")["ready"])
        self.assertFalse(probe.compiler_status("STM32F103C8T6")["ready"])
        self.assertFalse(probe.compiler_status("STM32F103ZE")["ready"])
        self.assertFalse(probe.compiler_status()["ready"])

    def test_expanded_path_includes_unresolved_parent_components(self):
        relative=self.gcc.relative_to(self.ide)
        def risks(length):
            prefix=Path("C:/"+("x"*(length-3)))
            self.assertEqual(len(str(prefix)),length)
            return {item["file"]:item["bytes"] for item in probe._path_risks(prefix/relative)}
        self.assertEqual(risks(99),{})
        self.assertEqual(risks(100)["as.exe"],260)
        self.assertEqual(risks(103),{"as.exe":263,"ld.exe":263})
        self.assertEqual(risks(119)["liblto_plugin-0.dll"],262)
        self.assertEqual(probe._diagnose("assemble",b"CreateProcess fail",True)[0],"path_resolution")
        self.assertEqual(probe._diagnose("compile",b"cannot find liblto_plugin",False)[0],"compiler_plugin")

    def test_stlink_reuse_requires_all_ten_files_and_no_surprise_dll(self):
        self.assertTrue(self.submit(with_probe=True,with_sdk=False)["ready"])
        self.assertEqual(len(hw._FILES),10)
        legacy=self.st.with_name("1.6.0")
        self.st.rename(legacy)
        (sdk.cache_root()/sdk.package_name(self.fixtures["packages"]["stlink"])).unlink()
        for offline in (True,False):
            plan=self.call(with_probe=True,with_sdk=False,offline=offline)
            self.assertTrue(plan["ready"])
            self.assertTrue(plan["packages"][-1]["reused"])
            self.assertEqual(plan["packages"][-1]["installed"],"missing")
            self.assertFalse(plan["changes"] or plan["download_bytes"])
            self.assertEqual(plan["programmer"]["package"],"1.6.0")
            self.assertEqual(plan["programmer"]["version"],"2.11.0")
            self.assertEqual(plan["programmer"]["checked_files"],10)
        cache=self.call(with_probe=True,with_sdk=False,action="cache",offline=False)
        self.assertEqual(cache["changes"],["stlink"])
        other=legacy/"tools/bin/extra.dll"
        other.write_bytes(b"extra")
        self.assertFalse(self.call(with_probe=True,with_sdk=False)["ready"])
        other.unlink()
        legacy.rename(self.st)
        for name in ("bin/Qt5Core.dll","bin/FlashLoader/0x413.stldr","Data_Base/STM32_Prog_DB_0x413.xml"):
            p=self.st/"tools"/name
            data=p.read_bytes()
            p.unlink()
            row=self.call(with_probe=True,with_sdk=False,offline=False)
            self.assertFalse(row["can_apply"] or row["ready"] or row["changes"])
            self.assertTrue(row["toolchain"]["ready"])
            self.assertEqual(row["packages"][-1]["marker_state"],"matched")
            self.assertEqual(row["packages"][-1]["installed"],"incomplete")
            self.assertEqual(row["programmer"]["issues"][0]["file"],name)
            p.write_bytes(data)
        for name in hw._FILES:
            if name!=hw._PROGRAMMER:(self.st/"tools"/name).unlink()
        result=probe.preflight(**self.args,with_probe=True)
        self.assertFalse(result["ready"])
        self.assertEqual(len(result["programmer"]["issues"]),9)

    def test_checked_compiler_only_and_clean_scratch(self):
        self.submit(with_sdk=False)
        paths=[]
        def simulate(cmd,**flags):
            work=flags["cwd"]
            paths.append(work)
            self.assertEqual(cmd[0],str(core.tool_paths(("gcc",))["gcc"]))
            self.assertEqual((work/"probe.c").read_bytes(),probe._PROBE)
            self.assertIn("-mcpu=cortex-m4",cmd)
            self.assertEqual(flags["env"]["PATH"],str(self.gcc/"bin"))
            self.assertNotIn("CPATH",flags["env"])
            self.assertNotIn("GCC_EXEC_PREFIX",flags["env"])
            self.assertFalse(flags.get("shell"))
            data=bytearray(52)
            data[:7]=b"\x7fELF\x01\x01\x01"
            struct.pack_into("<HH",data,16,2,40)
            (work/cmd[-1]).write_bytes(data)
            return subprocess.CompletedProcess(cmd,0,stderr=b"")
        with patch.dict(os.environ,CPATH="external",GCC_EXEC_PREFIX="external"), \
             patch.object(subprocess,"run",side_effect=simulate):
            result=probe.preflight(**self.args,deep=True)
        self.assertTrue(result["verified"] and result["ready"])
        self.assertEqual([r["stage"] for r in result["steps"]],["compile","assemble","link"])
        self.assertEqual(len(set(paths)),1)
        self.assertFalse(paths[0].exists() or result["hardware_accessed"] or result["flashed"])
        self.assertFalse(probe.preflight(**self.args)["verified"])

    def test_failure_stage_timeout_and_wrong_elf(self):
        self.submit(with_sdk=False)
        for failure in ("compile","assemble","link","timeout","missing_output","elf_format"):
            def fake(cmd,**flags):
                stage={"probe.s":"compile","probe.o":"assemble","probe.elf":"link"}[cmd[-1]]
                if failure=="timeout":raise subprocess.TimeoutExpired(cmd,15)
                if stage==failure:return subprocess.CompletedProcess(cmd,1,stderr=b"error")
                if failure!="missing_output":(flags["cwd"]/cmd[-1]).write_bytes(b"invalid")
                return subprocess.CompletedProcess(cmd,0,stderr=b"")
            with self.subTest(failure=failure),patch.object(subprocess,"run",side_effect=fake):
                row=probe.preflight(**self.args,deep=True)
                self.assertEqual(row["steps"][-1]["reason"],failure)
                self.assertFalse(row["ok"] or row["ready"] or row["verified"])
                self.assertFalse(row["toolchain"]["ready"])
                self.assertTrue(row["blocked"])

    def test_changed_files_before_and_during_deep_check(self):
        self.submit(with_sdk=False)
        current=probe.compiler_status(self.chip)
        changed=dict(current,fingerprint="f"*64)
        for snapshots in ([current,changed],[current,current,changed]):
            with patch.object(probe,"compiler_status",side_effect=snapshots), \
                 patch.object(probe,"_try_build",return_value=[dict(stage="link",ok=True)]) as run:
                result=probe.preflight(**self.args,deep=True)
                self.assertEqual(result["stage"],"changed")
                self.assertEqual(run.call_count,len(snapshots)-2)
                self.assertFalse(result["ok"] or result["verified"])


@unittest.skipUnless(NATIVE,"Studio host tests need Windows with Python 3.12+")
class BringupTests(SdkFixture,unittest.TestCase):
    def setUp(self):
        super().setUp()
        core.PROJECTS.mkdir()
        for folder in ("templates","board_templates"):
            shutil.copytree(MCP/folder,self.home/folder)
        self.name="PreviewBoard"
        self.args=dict(name=self.name,chip=self.chip,board=self.board,offline=True)
        guard=patch.object(subprocess,"Popen",side_effect=AssertionError("unexpected child process"))
        guard.start()
        self.addCleanup(guard.stop)

    def status(self):
        return jobs.job(action="status",name=self.name)

    def test_padded_model_and_board_preserve_only_the_preview_input(self):
        original={"chip":"\u3000stm32f407zg ","board":" \tstm32f407-atk-explorer\r\n"}
        first=env.bringup(**self.args)
        second=env.bringup(**dict(self.args,**original))
        self.assertTrue(second["can_apply"])
        self.assertEqual(first["plan_sha256"],second["plan_sha256"])
        self.assertEqual(second["environment"]["input"],original)
        self.assertEqual(second["board_plan"]["input"],original)
        self.assertEqual(second["board_plan"]["chip"],self.chip)
        self.assertEqual(second["board_plan"]["board"],self.board)
        self.assertFalse(self.status()["found"])
        self.assertFalse((self.home/"state/bringup").exists())
        self.assertFalse(list(core.PROJECTS.iterdir()))

    def test_workspace_busy_without_any_install_blocks_preview_and_confirmation(self):
        self.submit(with_sdk=False)
        first=env.bringup(**self.args)
        self.assertTrue(first["can_apply"] and first["environment"]["ready"])
        lock=core.HEADLESS/".metadata/.lock"
        lock.parent.mkdir(parents=True)
        with lock.open("w+b") as f,patch.object(sdk,"apply_packages",side_effect=AssertionError):
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            busy=env.bringup(**self.args)
            self.assertTrue(busy["workspace_busy"] and busy["environment"]["ready"])
            self.assertFalse(busy["can_apply"])
            self.assertIn("workspace_busy",busy["blocked"][0])
            with self.assertRaisesRegex(ValueError,"workspace_busy"):
                env.bringup(**self.args,apply=True,expected_sha256=first["plan_sha256"])
            self.assertFalse(self.status()["found"] or list(core.PROJECTS.iterdir()))
        self.assertEqual(first["plan_sha256"],env.bringup(**self.args)["plan_sha256"])

    def test_lock_after_confirmation_blocks_sdk_and_create(self):
        preview=env.bringup(**self.args)
        current=env._save_progress
        def record(result,active):
            current(result,active)
            if active:
                self.assertEqual(self.status()["stage"],"environment")
                self.assertTrue(self.status()["active"])
                core.workspace_busy.return_value=True
        with patch.object(core,"workspace_busy",return_value=False), \
             patch.object(env,"_save_progress",side_effect=record), \
             patch.object(sdk,"apply_packages",side_effect=AssertionError):
            row=env.bringup(**self.args,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertFalse(row["ok"] or row["applied"] or list(core.PROJECTS.iterdir()))
        self.assertTrue(row["workspace_busy"] and row["pending_review"])
        self.assertFalse(self.status()["active"])
        self.assertTrue(self.status()["pending_review"])
        self.assertFalse(sdk.history())

    def test_lock_while_copying_refuses_publication(self):
        self.submit(with_sdk=False)
        preview=env.bringup(**self.args)
        original=board._unchanged
        def copied(folder,files):
            self.assertEqual(self.status()["stage"],"create")
            self.assertFalse(self.status()["project_exists"])
            core.workspace_busy.return_value=True
            return original(folder,files)
        with patch.object(core,"workspace_busy",return_value=False), \
             patch.object(board,"_unchanged",side_effect=copied), \
             patch.object(core,"publish_directory",side_effect=AssertionError):
            row=env.bringup(**self.args,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertTrue(row["workspace_busy"])
        self.assertFalse(row["applied"] or row["project_exists"] or list(core.PROJECTS.iterdir()))
        self.assertEqual(self.status()["stage"],"create")

    def test_progress_visible_with_writer_lock_and_no_duplicate_create(self):
        observed=[]
        def current():
            row=self.status()
            self.assertTrue(row["active"])
            self.assertFalse(row["successful"] or row["pending_review"])
            observed.append((row["stage"],row["project_exists"]))
        original=env._save_progress
        def record(result,active):
            original(result,active)
            if active:current()
        preview=env.bringup(**self.args)
        proof={"target":"hardware_project","reference_consistent":True,"link_audit":{"clean":True}}
        with patch.object(env,"_save_progress",side_effect=record), \
             patch.object(core,"build",return_value={"ok":True}), \
             patch("studio_evidence.evidence",return_value=proof):
            row=env.bringup(**self.args,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertTrue(row["ok"] and row["project_exists"])
        self.assertEqual(observed,[("environment",False),("create",False),("build",True),("evidence",True)])
        final=self.status()
        self.assertTrue(final["successful"] and final["found"])
        self.assertFalse(final["active"] or final["pending_review"])
        self.assertEqual(final["stage"],"complete")
        self.assertEqual(final["job_id"],row["environment"]["job_id"])
        self.assertTrue(jobs.job(job_id=final["job_id"])["successful"])
        with self.assertRaises(FileExistsError):
            env.bringup(**self.args,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertEqual(self.status(),final)
        (core.PROJECTS/self.name).rename(core.PROJECTS/"Moved")
        moved=self.status()
        self.assertFalse(moved["successful"] or moved["project_exists"])
        self.assertTrue(moved["pending_review"])

    def test_lock_acquired_during_publish_retry_leaves_no_project(self):
        self.submit(with_sdk=False)
        preview=env.bringup(**self.args)
        def retry(staged,dest,*,verify):
            self.assertTrue(staged.is_dir())
            core.workspace_busy.return_value=True
            verify()
            self.fail("publishing must be stopped when the workspace becomes busy")
        with patch.object(core,"workspace_busy",return_value=False), \
             patch.object(core,"publish_directory",side_effect=retry):
            row=env.bringup(**self.args,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertTrue(row["workspace_busy"])
        self.assertFalse(row["project_exists"] or list(core.PROJECTS.iterdir()))
        self.assertTrue(self.status()["pending_review"])

    def test_build_failure_retains_project_and_status(self):
        preview=env.bringup(**self.args)
        with patch.object(core,"build",return_value={"ok":False}), \
             patch("studio_evidence.evidence",side_effect=AssertionError):
            result=env.bringup(**self.args,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertFalse(result["ok"])
        report=self.status()
        self.assertTrue(report["project_exists"] and report["pending_review"])
        self.assertFalse(report["successful"] or report["active"])
        self.assertEqual(report["stage"],"build")
        self.assertTrue(board.identify(self.name)["hardware_only"])

    def test_recover_interrupted_progress_without_restarting_any_operation(self):
        self.assertEqual(self.status()["stage"],"not_found")
        with env._progress_lock(self.name,write=True):
            env._save_progress(dict(project=self.name,stage="create",plan_sha256="0"*64,environment={}),True)
            self.assertTrue(self.status()["active"])
        path=env._progress_path(self.name,".json")
        data=path.read_bytes()
        after=self.status()
        self.assertEqual((after["stage"],after["last_stage"]),("interrupted","create"))
        self.assertTrue(after["pending_review"])
        self.assertFalse(after["active"] or after["project_exists"])
        self.assertEqual(path.read_bytes(),data)
        for invalid in ("../other","NUL","x"*41):
            with self.assertRaises(ValueError):jobs.job(name=invalid)
        path.write_bytes(b'{"stage":"complete"}')
        with self.assertRaises(ValueError):self.status()


if __name__=="__main__":
    unittest.main()
