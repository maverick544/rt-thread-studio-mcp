"""Offline profile and publishing tests. No Studio, toolchain, board or port is opened."""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

MCP = Path(__file__).resolve().parents[1]/"MCP"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


module = load(MCP/"studio_board.py")
INDEX_HASH = next(ast.literal_eval(n.value) for n in ast.parse((MCP/"studio_project.py").read_text(
    encoding="utf-8")).body if isinstance(n, ast.Assign) and n.targets[0].id == "INDEX_HASH")
F4 = ("STM32F407ZGT6", "custom-f407zg")
C8 = ("STM32F103C8T6", "STM32F103-UNKNOWN-BLUEPILL")
ZE = ("STM32F103ZET6", "STM32F103-ATK-WARSHIPV3")
ALL_IO = dict(uart_tx="PA9", uart_rx="PA10", baud=115200, led_pin="PF9",
              led_active_low=True, blink_ms=500, adc_pin="PA0", pwm_pin="PA6",
              pwm_hz=1000, pwm_duty=25)


class ProfileTests(unittest.TestCase):
    def test_defaults_have_no_io_or_hse(self):
        for chip, board in (F4,C8,ZE):
            for part in (chip, chip[:-2]):
                plan = module.validate(part, board)
                self.assertEqual(plan["pins"], {})
                self.assertEqual(plan["console"], "memlog")
                self.assertIsNone(plan["clock"]["pll"])
                self.assertEqual(plan["clock"]["sysclk_hz"], 16000000 if chip == F4[0] else 8000000)
                self.assertEqual(plan, module.validate(part.lower(), board.lower(), plan["settings"]))

    def test_board_chip_mismatch_and_unrecognized_parts(self):
        for chip, board in ((F4[0],ZE[1]),(C8[0],F4[1]),(ZE[0],C8[1]),
                            ("STM32F407",F4[1]),("STM32F407VGT6",F4[1]),("STM32F103CB",C8[1]),
                            ("",F4[1]),(None,F4[1]),(C8[0],""),(F4[0],"../board")):
            with self.subTest(chip=chip, board=board), self.assertRaises(ValueError):
                module.validate(chip, board)

    def test_invalid_settings(self):
        for cfg in ([], "PA9", {"unknown":"PF9"}, {"led_pin":True}, {"clock_hz":True},
                    {"led_pin":"PF9","led_active_low":1}, {"pwm_duty":False}, {"blink_ms":5},
                    {"blink_ms":200},{"led_pin":"PA0"},{"adc_pin":"PA8"},{"adc_pin":"PA00"},
                    {"adc_pin":"PB2"},{"led_pin":"PC13","led_active_low":True},
                    {"uart_tx":"PA9"},{"uart_tx":"PB6","uart_rx":"PA10"},{"baud":4800},
                    {"pwm_pin":"PA6"},{"pwm_pin":"PA6","pwm_duty":25},{"pwm_hz":1000},
                    {"clock_hz":72000000},{"hse_hz":8000000},{"clock_hz":84000000,"hse_hz":12000000}):
            with self.subTest(config=cfg), self.assertRaises(ValueError):
                module.validate(*F4, cfg)

    def test_reserved_wires_and_pin_collisions(self):
        for pin in ("PA13","PA14","PA15","PB2","PB3","PB4","PC14","PC15","PA11","PA12","PH1","PF16"):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                module.validate(*F4, dict(ALL_IO,led_pin=pin))
        for cfg in (dict(ALL_IO,adc_pin="PA6"),dict(ALL_IO,led_pin="pa9"),dict(ALL_IO,led_pin="PA0")):
            with self.assertRaisesRegex(ValueError,"Pin conflict"):
                module.validate(*F4,cfg)

    def test_f1_density_and_clock_matrix(self):
        for bad in ({"led_pin":"PC13","led_active_low":False},{"adc_pin":"PC0"},
                    {"led_pin":"PD12","led_active_low":True},{"pwm_pin":"PC6","pwm_hz":50,"pwm_duty":30},
                    {"clock_hz":72000000},{"hse_hz":25000000,"clock_hz":72000000},{"clock_hz":84000000}):
            with self.subTest(f1=bad), self.assertRaises(ValueError):
                module.validate(*C8,bad)
        c8 = module.validate(*C8,dict(ALL_IO, led_pin="PC13",clock_hz=72000000,hse_hz=8000000))
        ze = module.validate(*ZE,dict(ALL_IO, pwm_pin="PC6",adc_pin="PC5",clock_hz=64000000))
        self.assertEqual(c8["memory"]["sram_bytes"],20480)
        self.assertEqual(c8["clock"]["pll"],{"divider":1,"multiplier":9})
        self.assertEqual(ze["memory"]["flash_bytes"],524288)
        self.assertEqual(ze["adc_channel"],15)
        self.assertEqual(ze["clock"]["pll"],{"divider":2,"multiplier":16})

    def test_timing_register_math(self):
        for target, hz, hse in ((F4,16000000,0),(F4,84000000,0),(F4,84000000,8000000),
                                (F4,84000000,25000000),(ZE,8000000,0),(ZE,64000000,0),(ZE,72000000,8000000)):
            cfg = dict(ALL_IO,clock_hz=hz,hse_hz=hse)
            for frequency, duty in ((1,0),(50,7),(1000,33),(20000,100)):
                plan = module.validate(*target,dict(cfg,pwm_hz=frequency,pwm_duty=duty))
                clock, pwm = plan["clock"],plan["pwm"]
                self.assertEqual(clock["systick_reload"]+1,hz//1000)
                self.assertLessEqual(clock["apb1_hz"],42000000 if target == F4 else 36000000)
                self.assertLessEqual(clock["adc_hz"],36000000 if target == F4 else 14000000)
                self.assertTrue(all(0 <= v <= 65535 for v in pwm.values()))
                self.assertEqual((pwm["arr"]+1)*(pwm["psc"]+1)*frequency,hz)
                self.assertEqual(pwm["ccr"]*100,(pwm["arr"]+1)*duty)
        for frequency, duty in ((0,50),(20001,50),(1237,22),(50,-1),(1000,101)):
            with self.assertRaises(ValueError):
                module.validate(*F4,dict(ALL_IO,pwm_hz=frequency,pwm_duty=duty))

    def test_project_bytes_match_profile(self):
        core = SimpleNamespace(HERE=MCP, DEMO="RTT_QueueDemo", under=lambda path,base:path)
        for target, flash, ram, cpu in ((C8,64,20,"cortex-m3"),(ZE,512,64,"cortex-m3"),(F4,1024,128,"cortex-m4")):
            cfg = dict(ALL_IO, led_pin="PC13" if target == C8 else "PF9")
            plan = module.validate(*target, cfg)
            with patch.dict(sys.modules, studio_project=SimpleNamespace(INDEX_HASH=INDEX_HASH)):
                files = module._template(core,"BoardCase",Path("Projects/BoardCase"),plan)
            self.assertTrue(all(name in files for name in module.CRITICAL))
            self.assertNotIn("board/board_sim.c",files)
            self.assertNotIn("applications/led_pf9.c",files)
            self.assertEqual(ET.fromstring(files[".project"]).findtext("name"),"BoardCase")
            self.assertIn(cpu,files[".cproject"].decode())
            self.assertNotIn("RTT_QueueDemo", files[".cproject"].decode())
            self.assertNotIn("QEMU", files[".settings/projcfg.ini"].decode())
            self.assertNotIn("D\\:", files[".settings/org.eclipse.cdt.core.prefs"].decode())
            self.assertIn("board_base_nano_proj=false",files[".settings/projcfg.ini"].decode())
            self.assertEqual(json.loads(files["board/profile.json"])["settings"],plan["settings"])
            self.assertEqual(len([p for p in files if p.startswith("rt-thread/")]),47)
            self.assertIn("rt-thread/libcpu/arm/"+cpu+"/cpuport.c",files)
            self.assertEqual(b"fpv4" in files[".cproject"],cpu=="cortex-m4")
            linker = files["board/link.lds"].decode()
            self.assertRegex(linker,rf"0x08000000, LENGTH = +{flash}k\b")
            self.assertRegex(linker,rf"0x20000000, LENGTH = +{ram}k\b")
            self.assertIn("LOADADDR(.data) + SIZEOF(.data) <= ORIGIN(CODE) + LENGTH(CODE)",linker)
            self.assertIn("ASSERT(__heap_limit",linker)
            self.assertNotIn("0x68000000",linker)

    def test_cortex_m3_exact_upstream_git_blobs(self):
        expected={"context_gcc.S":"1f4e1063e4722c7cc2ec2ccf314a8ba22d1efb6b",
                  "cpuport.c":"8f5616a3dd2603772c5bfd3c3371f7d8d7366c7f"}
        for filename,oid in expected.items():
            data=(MCP/"board_templates/cortex-m3"/filename).read_bytes()
            self.assertEqual(hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest(),oid)


@unittest.skipUnless(os.name=="nt" and sys.version_info >= (3,12),"Studio service requires Windows Python 3.12+")
class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        home = root/"MCP"
        home.mkdir()
        for folder in ("templates","board_templates"):
            shutil.copytree(MCP/folder,home/folder)
        shutil.copyfile(MCP/"studio_core.py",home/"studio_core.py")
        deps = {"studio_project": SimpleNamespace(INDEX_HASH=INDEX_HASH),
                "studio_installation": load(MCP/"studio_installation.py")}
        with patch.dict(sys.modules,deps):
            self.core = load(home/"studio_core.py")
        self.core.PROJECTS.mkdir()
        p = patch.dict(sys.modules,**deps,studio_core=self.core)
        p.start()
        self.addCleanup(p.stop)
        self.args = ("DemoBoard",*F4,ALL_IO)
        self.dest = self.core.PROJECTS/self.args[0]
        self.preview = module.create(*self.args)

    def commit(self):
        return module.create(*self.args,apply=True,expected_sha256=self.preview["plan_sha256"])

    def test_review_is_bound_to_name_and_settings(self):
        self.assertFalse(self.preview["applied"])
        self.assertEqual(list(self.core.PROJECTS.iterdir()),[])
        for args in (("OtherBoard",*F4,ALL_IO),("DemoBoard",*F4,dict(ALL_IO,baud=9600))):
            with self.assertRaises(ValueError):
                module.create(*args,apply=True,expected_sha256=self.preview["plan_sha256"])
        with self.assertRaises(ValueError):
            module.create(*self.args,apply=True)
        self.assertEqual(list(self.core.PROJECTS.iterdir()),[])

    def test_next_step_never_builds_an_uncommitted_project(self):
        preview = self.preview["next_step"]
        self.assertIn("studio_create_board",preview)
        self.assertIn("apply=true",preview)
        self.assertIn('expected_sha256="'+self.preview["plan_sha256"]+'"',preview)
        self.assertNotIn("studio_build",preview)
        self.assertFalse(self.dest.exists())
        created = self.commit()
        self.assertTrue(self.dest.is_dir())
        self.assertIn("studio_build(project='DemoBoard'",created["next_step"])
        self.assertIn("rebuild=false",created["next_step"])
        self.assertNotIn("studio_create_board",created["next_step"])

    def test_create_preserves_original_and_detects_profile_drift(self):
        result = self.commit()
        self.assertTrue(result["applied"])
        self.assertEqual(module.identify(result["project"])["profile"],"stm32f407zg-v1")
        self.assertFalse(self.core.is_sim_project(result["project"]))
        app = self.dest/"applications/main.c"
        app.write_bytes(app.read_bytes()+b"/* user edit */\n")
        self.assertTrue(module.identify(result["project"])["hardware_only"])
        with self.assertRaises(FileExistsError):
            self.commit()
        self.assertIn(b"user edit",app.read_bytes())
        header=self.dest/"board/board.h"
        header.write_bytes(header.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError,"configuration changed"):
            module.identify(result["project"])

    def test_existing_registration_or_simulation_never_accepted(self):
        self.commit()
        (self.dest/"board/board_sim.c").write_text("/* test */")
        with self.assertRaises(ValueError):
            module.identify("DemoBoard")
        with self.assertRaises(ValueError):
            module.identify("RTT_QueueDemo")
        with self.assertRaises(FileExistsError):
            module.create("demoboard",*F4)

    def test_rejects_modified_template(self):
        base = self.core.HERE/"board_templates/board.c"
        base.write_bytes(base.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError,"template mismatch"):
            self.commit()
        self.assertFalse(self.dest.exists())

    def test_no_overwrite_after_preview_and_rollback(self):
        with patch.object(self.core,"project_info",side_effect=ValueError("test failure")):
            with self.assertRaisesRegex(ValueError,"test failure"):
                self.commit()
        self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        untouched = self.dest/"keep.txt"
        untouched.write_bytes(b"present")
        with self.assertRaises(FileExistsError):
            self.commit()
        self.assertEqual(untouched.read_bytes(),b"present")


if __name__ == "__main__":
    unittest.main()
