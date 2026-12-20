"""Resource dashboard, pin cross-checks and contest evidence. Temporary local data only."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


MCP=Path(__file__).resolve().parents[1]/"MCP"
sys.path.insert(0,str(MCP))
NATIVE=sys.platform=="win32" and sys.version_info>=(3,12)
if NATIVE:
    import studio_artifacts as artifacts
    import studio_board as board
    import studio_core as core
    import studio_evidence as evidence
    import studio_pins as pins
    import studio_resources as resources
    import studio_serial as serial


NAME="OfflineBoard"
SETTINGS=dict(uart_tx="PA9",uart_rx="PA10",led_pin="PF9",led_active_low=True,adc_pin="PA0",
              pwm_pin="PA6",pwm_hz=1000,pwm_duty=25,clock_hz=84000000,hse_hz=8000000)
DENY=AssertionError("Unexpected process, simulator, port or device access in offline dashboard tests")


def statuses(doc):
    return {c["id"]:c["status"] for c in doc["competition"]["checks"]}


@unittest.skipUnless(NATIVE,"Requires Studio's Windows host with Python 3.12+")
class ResourceTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.home=self.root/"MCP"
        self.home.mkdir()
        self.projects=self.root/"Projects"
        self.projects.mkdir()
        for folder in ("templates","board_templates"):
            shutil.copytree(MCP/folder,self.home/folder)
        self.start(patch.multiple(core,HERE=self.home,PROJECTS=self.projects,IDE=self.root/"IDE",
                                  LOGS=self.home/"logs",HEADLESS=self.root/"headless",DESKTOP=self.root/"desktop"))
        self.start(patch.object(artifacts,"EXPORTS",self.home/"exports"))
        for obj,attribute in ((core.sp,"run"),(core,"run_demo"),(serial,"_windows_api"),(serial.catalog,"_ports")):
            self.start(patch.object(obj,attribute,side_effect=DENY))
        self.base=self.projects/NAME
        self.record=self.home/"state"/(NAME+"-Debug.json")

    def start(self,p):
        obj=p.start()
        self.addCleanup(p.stop)
        return obj

    def project(self,f1=False):
        if f1:
            args=(NAME,"STM32F103C8T6","custom-f103c8",dict(SETTINGS,clock_hz=72000000,led_pin="PC13"))
        else:
            args=(NAME,"STM32F407ZGT6","custom-f407zg",SETTINGS)
        plan=board.create(*args)
        board.create(*args,apply=True,expected_sha256=plan["plan_sha256"])

    def build(self):
        """Real source, record and file fingerprint checks. Only Arm analysis is stubbed."""
        self.project()
        self.elf=self.base/"Debug"/"rtthread.elf"
        self.elf.parent.mkdir()
        self.elf.write_bytes(b"Synthetic fixture - never execute")
        self.sha=core.file_sha256(self.elf)
        tools={"gcc":"f"*64,"make":"e"*64}
        self.start(patch.object(core,"toolchain_snapshot",return_value=tools))
        self.meta=dict(project=NAME,configuration="Debug",status="succeeded",schema=2,
                       input_hash=core.build_inputs(self.base),elf_hashes={self.elf.name:self.sha},
                       timestamp="2026-01-01 12:00:00",toolchain_sha256=tools,
                       build_summary=dict(errors=0,warnings=0,reused_elf=False),
                       build_versions=dict(studio="2.3.1",gcc="5.4.1",make="4.2.1"),build_log_sha256="d"*64)
        core.atomic_data(self.record,self.meta)
        self.start(patch.object(artifacts,"_arm",return_value="\n".join("08000000 T "+s for s in evidence.CORE_ENTRY)))
        self.start(patch.object(artifacts,"firmware",return_value=dict(
            elf=dict(sha256=self.sha),flash_bytes=4096,ram_bytes=1024,usage_note="example",
            regions=[dict(name="CODE",origin="0x08000000",capacity_bytes=1048576,used_bytes=4096),
                     dict(name="RAM1",origin="0x20000000",capacity_bytes=131072,used_bytes=1024),
                     dict(name="RAM2",origin="0x10000000",capacity_bytes=65536,used_bytes=0),
                     dict(name="DISPLAY",origin="0x68000000",capacity_bytes=1048576,used_bytes=0)])))
        self.link=self.start(patch.object(evidence.audit,"audit",return_value=dict(
            clean=True,log_verified=True,summary={"linked":3})))
        self.start(patch.object(evidence.studio_startup,"startup",return_value=dict(
            elf_sha256=self.sha,map_verified=True,initialization={"count":2},finsh={"count":8})))

    def sample(self,legacy=False):
        text=("project=PrivateLabel chip=Fake clock=84000000 uart_drops=3\n"
              "board tick=45000 sent=226 received=225 gaps=0 errors=0 adc=2500\n"
              "project=PrivateLabel chip=Fake clock=84000000 uart_drops=0\n"
              "board tick=50 sent=1 received=0 gaps=0 errors=0 adc=350\n")
        doc=serial._summary(text.encode(),text,"COM421",115200,2500,[])
        if legacy:
            doc.pop("health")
            doc["port"]="COM421"
            doc["fault_detected"]=False  # Older releases only reported the final drop count.
        key=serial._digest(doc)
        core.atomic_data(serial._capture_path(key),doc)
        return key

    def test_pin_sources_channels_and_single_function_aliases(self):
        self.project()
        (self.base/"example.ioc").write_text(
            "Mcu.CPN=STM32F407ZGT6\nPA9.Signal=USART1_TX\nPA10.Signal=USART1_RX\nPA0.Signal=ADC1_IN0\n"
            "PA6.Signal=S_TIM3_CH1\nPF9.Signal=GPIO_Output\nPH0-OSC_IN.Signal=RCC_OSC_IN\n"
            "PA13.Signal=SYS_JTMS-SWDIO\n",encoding="utf8")
        row=pins.pinout(NAME)
        self.assertTrue(row["profile"]["verified"])
        self.assertEqual(row["conflicts"],[])
        pin={p["pin"]:p for p in row["pins"]}
        self.assertEqual({s["kind"] for s in pin["PA6"]["evidence"]},{"ioc","GET_PIN","board_profile"})
        self.assertIn("TIM3_CH1",pin["PA6"]["signals"])
        self.assertIn("ADC1_IN0",pin["PA0"]["signals"])
        self.assertEqual(pin["PF9"]["usage"],"gpio")
        self.assertEqual({r["pin"] for r in row["oscillators"]},{"PH0","PH1"})

    def test_pin_conflicts_include_alternate_locations_and_reserved_pins(self):
        self.project()
        (self.base/"other.ioc").write_text(
            "Mcu.CPN=STM32F103C8T6\nPA6.Signal=TIM3_CH2\nPC6.Signal=TIM3_CH1\n"
            "PA13.Signal=GPIO_Output\nPF9.Signal=GPIO_Input\nPH0.Signal=USART2_RX\n",encoding="utf8")
        (self.base/"applications/extra.h").write_text(
            "#define KEY_PIN GET_PIN(A,9)\n#define SECRET_PRIVATE_PIN GET_PIN(B,8)\n",encoding="utf8")
        row=pins.pinout(NAME)
        self.assertIn("chip_mismatch",{w["code"] for w in row["warnings"]})
        self.assertEqual({"PA6","PC6","PA13","PF9","PH0","PA9"},{r["pin"] for r in row["conflicts"]})
        self.assertNotIn("SECRET_PRIVATE",json.dumps(row))
        self.assertTrue(pins.pinout(NAME,1)["scan"]["truncated"])

    def test_f103_dedicated_oscillators_are_not_gpio(self):
        self.project(f1=True)
        (self.base/"board.ioc").write_text("OSC_IN.Signal=RCC_OSC_IN\nOSC_OUT.Signal=RCC_OSC_OUT\n",encoding="utf8")
        row=pins.pinout(NAME)
        self.assertEqual(row["pin_count"],5)
        self.assertEqual(row["conflicts"],[])
        self.assertEqual({o["pin"] for o in row["oscillators"]},{"OSC_IN","OSC_OUT"})
        self.assertFalse({"PH0","PH1"} & {r["pin"] for r in row["reserved"]})
        self.assertIn("PC13",{r["pin"] for r in row["reserved"]})

    def test_ioc_pwm_mode_is_distinct_from_a_bare_timer_and_gpio_alias_conflict(self):
        self.project()
        (self.base/"example.ioc").write_text(
            "PB6.Signal=S_TIM4_CH1\nTIM4.Channel-PWM Generation1 CH1=TIM_CHANNEL_1\n"
            "PB7.Signal=S_TIM4_CH2\nPB8.Signal=S_TIM2_CH3\n",encoding="utf8")
        (self.base/"applications/buttons.h").write_text("#define KEY_PIN GET_PIN(F,9)\n",encoding="utf8")
        result=resources.resources(NAME)
        groups=result["peripherals"]
        timer=next(b for b in groups["pwm"] if b["bus"]=="TIM4")
        self.assertEqual(timer["channels"],["TIM4_CH1"])
        self.assertEqual(timer["pins"],["PB6"])
        self.assertEqual(groups["timers"][0]["channels"],["TIM2_CH3"])
        self.assertEqual(result["gpio"]["conflicts"][0]["pin"],"PF9")

    def test_changed_registration_and_unregistered_files_are_not_authority(self):
        self.project()
        (self.base/"board/profile.json").write_text('{"chip":"UntrustedText"}',encoding="utf8")
        row=resources.resources(NAME)
        self.assertIsNone(row["memory"]["flash"]["capacity_bytes"])
        self.assertEqual(row["peripherals"]["pwm"],[])
        self.assertEqual(row["peripherals"]["timers"][0]["channels"],["TIM3_CH1"])
        self.assertNotIn("UntrustedText",json.dumps(row))
        self.assertIn("profile_mismatch",{w["code"] for w in pins.pinout(NAME)["warnings"]})
        record=self.home/"state"/"board-projects"/(NAME+".json")
        record.rename(record.with_suffix(".unused"))
        self.assertIn("profile_unregistered",{w["code"] for w in pins.pinout(NAME)["warnings"]})

    def test_static_mode_keeps_verified_template_capacity_without_fake_zero_usage(self):
        self.project()
        with patch.object(evidence.studio_hardware,"read_capture",side_effect=DENY):
            doc=resources.resources(NAME,capture_id="a"*64)
        self.assertEqual(doc["build"],{"current":False,"status":"not_built"})
        self.assertIsNone(doc["simulation"])
        self.assertIsNone(doc["serial"])
        self.assertEqual(doc["memory"]["flash"]["capacity_bytes"],1048576)
        self.assertIsNone(doc["memory"]["ram"]["used_bytes"])
        self.assertEqual(doc["peripherals"]["adc"][0]["channel"],0)
        self.assertEqual(doc["peripherals"]["pwm"][0]["duty_percent"],25)
        self.assertEqual(doc["peripherals"]["uart"][0]["tx"],"PA9")
        self.assertEqual(statuses(doc)["firmware"],"pending")
        self.assertFalse(artifacts.EXPORTS.exists())
        with self.assertRaises(ValueError):evidence.evidence(NAME)
        with self.assertRaises(ValueError):resources.resources(NAME,configuration="../Debug")
        with self.assertRaises(ValueError):resources.resources(NAME,capture_id="bad")
        with self.assertRaises(ValueError):resources.resources(NAME,export=1)

    def test_failed_build_or_modified_input_never_loads_history(self):
        self.build()
        cid=self.sample()
        for case in ("failed","changed_input","changed_elf"):
            with self.subTest(case=case):
                core.atomic_data(self.record,dict(self.meta,status="failed") if case=="failed" else self.meta)
                if case=="changed_input":
                    (self.base/"extra.ioc").write_text("PA0.Signal=GPIO_Input",encoding="utf8")
                if case=="changed_elf":
                    (self.base/"extra.ioc").rename(self.base/"extra.unused")
                    self.elf.write_bytes(b"changed")
                with patch.object(evidence,"_summarize",side_effect=DENY):
                    doc=resources.resources(NAME,capture_id=cid)
                self.assertFalse(doc["build"]["current"])
                self.assertIsNone(doc["memory"]["flash"]["used_percent"])
                self.assertIsNone(doc["serial"])
                self.assertNotIn(self.sha,json.dumps(doc))
                self.assertNotIn(cid,json.dumps(doc))
                self.assertEqual(statuses(doc)["code_link"],"pending")

    def test_current_dashboard_and_export_pair(self):
        self.build()
        cid=self.sample()
        obj=resources.resources(NAME,capture_id=cid,export=True)
        self.assertTrue(obj["build"]["current"])
        self.assertEqual(obj["memory"]["ram"]["capacity_bytes"],131072)
        self.assertEqual(obj["memory"]["flash"]["used_percent"],0.39)
        self.assertEqual(obj["serial"]["health"]["possible_resets"],1)
        self.assertEqual(statuses(obj)["serial"],"review")
        self.assertEqual(statuses(obj)["hardware"],"pending")
        self.assertEqual(statuses(obj)["code_link"],"supported")
        self.assertEqual(len(obj["competition"]["checks"]),10)
        self.assertFalse(obj["physical_run_verified"])
        exported=obj.pop("export")
        page=Path(exported["html"]).read_text(encoding="utf8")
        self.assertEqual(json.loads(Path(exported["json"]).read_bytes()),obj)
        self.assertEqual(page.count("<svg "),2)
        self.assertIn("未绑定固件",page)
        for forbidden in ("<script","COM421","PrivateLabel","board tick=",str(self.root)):
            self.assertNotIn(forbidden,page+json.dumps(obj))
        self.assertEqual(exported,resources.resources(NAME,capture_id=cid,export=True)["export"])
        Path(exported["html"]).write_text("manual",encoding="utf8")
        with self.assertRaises(FileExistsError):resources.resources(NAME,capture_id=cid,export=True)
        self.assertEqual(Path(exported["html"]).read_text(),"manual")

    def test_legacy_capture_redaction_and_missing_metrics(self):
        self.build()
        cid=self.sample(legacy=True)
        report=evidence.evidence(NAME,capture_id=cid,export=True)
        self.assertTrue(report["serial"]["legacy"])
        self.assertEqual(report["serial"]["health"]["state"],"insufficient")
        self.assertNotIn("COM421",json.dumps(report))
        self.assertNotIn("COM421",Path(report["export"]["html"]).read_text(encoding="utf8"))
        self.assertEqual(report["competition"]["checks"][0]["id"],"kernel_reference")
        doc=resources.resources(NAME,capture_id=cid,export=True)
        html=Path(doc["export"]["html"]).read_text(encoding="utf8")
        self.assertNotIn("<svg ",html)
        self.assertNotIn("COM421",html)
        self.assertIn("旧版摘要",html)
        with self.assertRaises(ValueError):resources.resources(NAME,capture_id="b"*64)

    def test_missing_or_modified_log_versions_and_map_are_not_confirmed(self):
        self.build()
        self.meta["build_versions"]={"gcc":"arbitrary text","make":"4.2.1"}
        self.meta["build_summary"]["text"]="arbitrary text"
        core.atomic_data(self.record,self.meta)
        self.link.return_value["log_verified"]=False
        evidence.studio_startup.startup.return_value["map_verified"]=False
        report=evidence.evidence(NAME)
        self.assertFalse(report["build_log_verified"])
        self.assertEqual(statuses(report)["build_log"],"review")
        self.assertEqual(statuses(report)["toolchain"],"review")
        self.assertEqual(statuses(report)["studio"],"pending")
        self.assertEqual(statuses(report)["code_link"],"review")
        self.assertNotIn("arbitrary text",json.dumps(report))
        doc=resources.resources(NAME)
        self.assertEqual(doc["memory"]["ram"]["capacity_source"],"board_profile")
        self.assertEqual(doc["memory"]["regions"],[])

    def test_nano_and_kernel_modifications_need_review(self):
        self.project()
        with (self.base/"rtconfig.h").open("a",encoding="utf8") as f:f.write("\n#define RT_USING_NANO\n")
        with (self.base/"rt-thread/include/rtdef.h").open("a",encoding="utf8") as f:f.write("\n/* edit */\n")
        doc=resources.resources(NAME)
        self.assertEqual(statuses(doc)["standard_config"],"review")
        self.assertEqual(statuses(doc)["kernel_reference"],"review")
        self.assertNotIn("eligible",doc["competition"])

    def test_simulation_must_match_selected_firmware_and_time(self):
        self.build()
        saved=dict(current_build=True,all_passed=True,build_time=self.meta["timestamp"],elf_sha256=self.sha,
                   tests={"queue":dict(checks_passed=13,current_and_passed=True),
                          "led":dict(checks_passed=16,current_and_passed=True)})
        with patch.object(core,"is_sim_project",return_value=True),patch.object(core,"demo_results",return_value=saved):
            self.assertEqual(statuses(evidence.evidence(NAME))["simulation"],"supported")
            page=resources._html(resources.resources(NAME))
            self.assertIn("队列 13 项、LED 16 项",page)
            self.assertNotIn("capture_id",page)
            saved["elf_sha256"]="a"*64
            self.assertFalse(evidence.evidence(NAME)["simulation"]["passed"])
            saved.update(elf_sha256=self.sha,build_time="old")
            self.assertEqual(evidence.evidence(NAME)["simulation"]["checks"],{})
            with self.assertRaises(ValueError):resources.resources(NAME,capture_id=self.sample())

    def test_input_change_during_pin_inspection_stops_mixed_export(self):
        self.build()
        old=pins.pinout
        def changed(*args):
            doc=old(*args)
            (self.base/"applications/extra.c").write_bytes(b"changed")
            return doc
        with patch.object(pins,"pinout",side_effect=changed),self.assertRaises(ValueError):
            resources.resources(NAME,export=True)
        self.assertFalse(artifacts.EXPORTS.exists())

    def test_escaped_output_and_missing_capacity(self):
        self.project()
        doc=resources.resources(NAME)
        altered=deepcopy(doc)
        altered["warnings"].append('<script>unsafe()</script>')
        altered["gpio"]["pins"][0]["labels"]=['<img src="x">']
        page=resources._html(altered)
        self.assertNotIn("<script>",page)
        self.assertNotIn("<img ",page)
        self.assertIn("&lt;script&gt;",page)
        result=resources._memory(dict(memory=dict(flash_bytes=50,ram_bytes=12)),None,[])
        self.assertEqual(result["flash"]["used_bytes"],50)
        self.assertIsNone(result["flash"]["capacity_bytes"])
        self.assertIsNone(result["ram"]["remaining_bytes"])
