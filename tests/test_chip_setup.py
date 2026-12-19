"""Offline SDK transaction and evidence checks. No real IDE, executable or ports."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

MCP=Path(__file__).resolve().parents[1]/"MCP"
sys.path.insert(0,str(MCP))
NATIVE=sys.platform=="win32" and sys.version_info>=(3,12)
if NATIVE:
    import studio_core as core
    import studio_environment as env
    import studio_sdk_install as sdk
    import studio_evidence as evidence


def sha(data):
    return hashlib.sha256(data).hexdigest()


@unittest.skipUnless(NATIVE,"Studio host tests need Windows with Python 3.12+")
class SdkTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.ide=self.root/"IDE"
        self.home=self.root/"MCP"
        self.home.mkdir()
        self.ide.mkdir()
        (self.home/"tools.json").write_bytes((MCP/"tools.json").read_bytes())
        fake=patch.multiple(core,HERE=self.home,IDE=self.ide,HEADLESS=self.root/"headless",
                            DESKTOP=self.root/"desktop",PROJECTS=self.root/"projects")
        fake.start()
        self.addCleanup(fake.stop)
        make=core.tool_paths(())["make"]
        make.parent.mkdir(parents=True)
        make.write_bytes(b"placeholder")
        for name in ("studio.exe","eclipsec.exe","jre/bin/java.exe","studio.ini","configuration/config.ini",
                     "configuration/org.eclipse.equinox.simpleconfigurator/bundles.info",
                     "plugins/org.eclipse.cdt.managedbuilder.core_fake.jar",
                     "plugins/org.rt-thread.studio.serial.putty_fake/Firebird/DIAGNOSIS.FDB"):
            sample=self.ide/name
            sample.parent.mkdir(parents=True,exist_ok=True)
            sample.write_bytes(b"component")
        self.real=sdk.catalog()
        self.fixtures=json.loads(json.dumps(self.real))
        self.chip="STM32F407ZG"
        self.board="STM32F407-ATK-EXPLORER"
        for key in ("gcc","qemu","csp-stm32f4","bsp-stm32f407-atk-explorer","stlink"):
            self.fixture(key)
        lock=patch.object(sdk,"catalog",return_value=self.fixtures)
        lock.start()
        self.addCleanup(lock.stop)

    def fixture(self,key):
        row=self.fixtures["packages"][key]
        root=sdk.cache_root()
        root.mkdir(parents=True,exist_ok=True)
        archive=root/sdk.package_name(row)
        name="doc/marker"
        payload=(key+" payload").encode()
        with zipfile.ZipFile(archive,"w") as z:
            z.comment=row["commit"].encode()
            z.writestr(row["root"]+"/"+name,payload)
        row.update(files=1,expanded=len(payload),size=archive.stat().st_size,sha256=sha(archive.read_bytes()),
                   markers={name:sha(payload)},tree=sdk.digest({"doc/":"",name:sha(payload)}))

    def call(self, **opts):
        return env.environment(**dict({"chip":self.chip,"board":self.board,"offline":True},**opts))

    def submit(self,**opts):
        preview=self.call(**opts)
        self.assertTrue(preview["can_apply"],preview)
        return self.call(**opts,expected_sha256=preview["plan_sha256"],apply=True)

    def test_bringup_makes_next_step_unambiguous(self):
        board_plan={"plan_sha256":"board-digest","next_step":"studio_create_board"}
        with patch("studio_board.create",return_value=board_plan.copy()):
            plan=env.bringup("First",self.chip,self.board,offline=True)
        self.assertTrue(plan["can_apply"])
        self.assertIn("studio_bringup",plan["next_step"])
        self.assertNotIn("next_step",plan["board_plan"])
        self.assertNotEqual(plan["plan_sha256"],plan["board_plan"]["plan_sha256"])
        with patch("studio_board.create",return_value=board_plan.copy()),self.assertRaisesRegex(ValueError,"studio_bringup"):
            env.bringup("First",self.chip,self.board,offline=True,apply=True,expected_sha256="board-digest")
        self.assertFalse(sdk.history())

    def test_incomplete_headless_installation_blocks_install_but_not_cache(self):
        (self.ide/"studio.ini").write_bytes(b"")
        extra=self.ide/"plugins/org.rt-thread.studio.serial.putty_extra/Firebird/DIAGNOSIS.FDB"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(b"ambiguous")
        plan=self.call()
        self.assertFalse(plan["can_apply"])
        self.assertFalse(plan["components"]["studio.ini"])
        self.assertFalse(plan["components"]["DIAGNOSIS.FDB"])
        self.assertTrue(self.call(action="cache")["can_apply"])
        with patch.object(core,"registered_version",return_value="2.3.1"), \
             patch.object(core,"_tool_version",return_value={"code":0}):
            result=core.status()
            self.assertFalse(any(result["ready"].values()))
            self.assertEqual(result["components"],plan["components"])

    def test_versions_share_numbers_only(self):
        version_rows=[dict(code=0,version="Compiler 5.4.1 (private path)"),dict(code=0,version="GNU Make 4.2.1")]
        with patch.object(core,"registered_version",return_value="2.3.1 special"), \
             patch.object(core,"tool_paths",return_value={"gcc":None,"make":None}), \
             patch.object(core,"_tool_version",side_effect=version_rows):
            self.assertEqual(core.build_versions(),{"make":"4.2.1","gcc":"5.4.1","studio":"2.3.1"})

    def test_pinned_catalog(self):
        packs=self.real["packages"]
        self.assertEqual(len(packs),21)
        chips=[s.upper() for r in packs.values() for s in r.get("chips",())]
        self.assertEqual(len(set(chips)),1166)
        for k,r in packs.items():
            self.assertTrue(sdk.package_url(r).startswith("https://codeload.github.com/RT-Thread-Studio/sdk-"))
            self.assertEqual(len(r["tree"]),64)
            self.assertTrue(sdk.install_path(r).is_relative_to(self.ide))
            self.assertGreater(r["expanded"],0)

    def test_all_order_codes_and_named_boards(self):
        for code,canonical in env.CODES.items():
            req=env._request(code,"","hardware",True,False)
            found=env.resolve(self.real,req)
            self.assertEqual(found["chip_id"],canonical)
            self.assertFalse(found["blocked"])
        for key,row in self.real["packages"].items():
            if row["kind"]=="bsp":
                chip=env.BOARD_IDS.get(row["chip"].upper(),row["chip"])
                req=env._request(chip,row["name"],"hardware",True,False)
                self.assertIn(key,env.resolve(self.real,req)["selected"])

    def test_template_choices_are_distinct_from_real_wiring(self):
        import studio_board
        for chip in studio_board.TARGETS:
            result=env.resolve(self.real,env._request(chip,"","hardware",True,False))
            opt=result["board_options"]
            self.assertFalse(result["board_profile"])
            self.assertFalse(opt["external_io_by_default"])
            self.assertFalse(studio_board.validate(chip,opt["boards"][0],opt["default_settings"])["pins"])
            self.assertEqual(opt["stlink_download"],chip.startswith("STM32F407ZG"))
            for board in opt["boards"]:
                self.assertTrue(env.resolve(self.real,env._request(chip,board,"hardware",True,False))["board_profile"])
                for cfg in opt["clock_settings"]:
                    probe=studio_board.validate(chip,board,cfg)
                    self.assertEqual(probe["memory"]["flash_bytes"],opt["flash_bytes"])
                    self.assertEqual(probe["memory"]["sram_bytes"],opt["sram_bytes"])
                for tx,rx in opt["uart_tx_rx"]:
                    studio_board.validate(chip,board,{"uart_tx":tx,"uart_rx":rx})
                for pin in opt["adc_pins"]:
                    studio_board.validate(chip,board,{"adc_pin":pin})
                for pin in opt["pwm_pins"]:
                    studio_board.validate(chip,board,{"pwm_pin":pin,"pwm_hz":1000,"pwm_duty":25})
        self.assertIsNone(self.call(target="qemu")["board_options"])
        self.assertIsNone(self.call(chip="STM32F407VG",board="")["board_options"])

    def test_unknown_or_mismatched(self):
        for kw in ({"chip":"F407"},{"chip":"STM32F407ZG123"},{"chip":"HT32F52352"},
                   {"board":"STM32F407-ST-DISCOVERY"},{"target":"qemu","with_probe":True},
                   {"chip":"STM32F103C8T6","board":"custom-f103c8","with_probe":True}):
            p=self.call(**kw)
            self.assertFalse(p["can_apply"])
            self.assertFalse(p["changes"])
            with self.assertRaises(ValueError):
                self.call(**kw,expected_sha256=p["plan_sha256"],apply=True)

    def test_preview_no_network_no_install(self):
        with patch.object(sdk,"_archive",side_effect=AssertionError):
            pv=self.call(with_probe=True)
        self.assertEqual(len(pv["changes"]),4)
        self.assertFalse((self.ide/"repo").exists())
        self.assertFalse(pv["ready"])

    def test_separate_targets(self):
        self.assertEqual(self.call(target="qemu")["changes"],["gcc","qemu"])
        self.assertEqual(self.call(board="custom-f407zg",with_sdk=False)["changes"],["gcc"])

    def test_cache_missing_invalid_and_source(self):
        pk=self.fixtures["packages"]["gcc"]
        path=sdk.cache_root()/sdk.package_name(pk)
        raw=path.read_bytes()
        path.unlink()
        self.assertFalse(self.call()["can_apply"])
        self.assertTrue(self.call(offline=False)["can_apply"])
        class Response(io.BytesIO):
            status=200
        with patch.object(sdk.urllib.request,"build_opener") as factory:
            factory.return_value.open.return_value=Response(raw)
            r=self.submit(action="cache",offline=False)
            self.assertEqual(r["cached"],["gcc"])
            self.assertEqual(path.read_bytes(),raw)
        path.write_bytes(b"wrong")
        self.assertFalse(self.call(offline=False)["can_apply"])
        self.assertFalse((self.ide/"repo").exists())

    def test_malformed_download_not_published(self):
        pk=self.fixtures["packages"]["gcc"]
        path=sdk.cache_root()/sdk.package_name(pk)
        path.unlink()
        class Response(io.BytesIO):
            status=200
        with patch.object(sdk.urllib.request,"build_opener") as factory:
            factory.return_value.open.return_value=Response(b"oversize"*5000)
            with self.assertRaises(ValueError):self.submit(action="cache",offline=False)
        self.assertFalse(path.exists())

    def test_stale_and_busy(self):
        pv=self.call()
        with patch.object(sdk,"busy",return_value=True):
            self.assertFalse(self.call()["can_apply"])
            with self.assertRaises(ValueError):self.call(expected_sha256=pv["plan_sha256"],apply=True)
        with self.assertRaises(ValueError):self.call(expected_sha256=pv["plan_sha256"],apply=True,with_probe=True)
        self.assertFalse((self.ide/"repo").exists())

    def test_existing_nonmatching_content_is_preserved(self):
        p=sdk.install_path(self.fixtures["packages"]["gcc"])
        p.mkdir(parents=True)
        old=p/"unrelated"
        old.write_bytes(b"own")
        self.assertFalse(self.call()["can_apply"])
        self.assertEqual(old.read_bytes(),b"own")

    def test_rollback_preserves_existing_and_handles_change(self):
        first=self.submit(with_sdk=False)
        self.assertEqual(first["installed"],["gcc"])
        self.assertFalse(self.submit(with_sdk=False)["applied"])
        second=self.submit()
        self.assertNotIn("gcc",second["installed"])
        dest=Path(second["packages"][-1]["destination"])
        r=self.call(action="rollback")
        other=dest/"user-added"
        other.write_bytes(b"notes")
        with self.assertRaises(ValueError):
            self.call(action="rollback",expected_sha256=r["plan_sha256"],apply=True)
        self.assertTrue(other.is_file())
        other.unlink()
        reverted=self.submit(action="rollback")
        self.assertEqual(reverted["reverted"],second["installed"])
        self.assertTrue(Path(reverted["backup"]).is_dir())
        self.assertFalse(dest.exists())
        self.assertTrue(self.call(with_sdk=False)["ready"])
        self.assertEqual(len(sdk.history()),1)

    def test_rollback_must_match_request(self):
        self.submit()
        with self.assertRaises(ValueError):self.call(action="rollback",board="custom-f407zg")

    def test_failed_commit_unpublishes_only_new_packages(self):
        with patch.object(sdk,"_store",side_effect=OSError("busy")):
            with self.assertRaises(OSError):self.submit()
        self.assertEqual(self.call()["changes"],["gcc","csp-stm32f4","bsp-stm32f407-atk-explorer"])
        self.assertFalse(sdk.history())

    def test_zip_names_and_links(self):
        row=self.fixtures["packages"]["gcc"]
        for tail in ("../marker","bin/CON","x:stream",r"sub\file","/new","LPT1.exe","link"):
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,"w") as z:
                z.comment=row["commit"].encode()
                info=zipfile.ZipInfo(row["root"]+"/"+tail)
                # ZipInfo normally rewrites the invalid separator before writing on Windows.
                info.filename=row["root"]+"/"+tail
                if tail=="link":info.external_attr=0o120777<<16
                z.writestr(info,b"Z"*row["expanded"])
            with self.subTest(tail=tail),zipfile.ZipFile(buf) as z,self.assertRaises(ValueError):
                sdk._members(z,row)

    def test_artifact_no_mixed_evidence(self):
        with patch.object(evidence,"_summarize",return_value={"ok":True,"note":"smoke"}), \
             patch.object(evidence,"_html",return_value="<p>test</p>"), \
             patch.object(evidence.artifacts,"EXPORTS",self.home/"exports"):
            first=evidence.evidence("Test",export=True)["export"]
            self.assertEqual(first,evidence.evidence("Test",export=True)["export"])
            p=Path(first["html"])
            p.write_text("local",encoding="utf8")
            with self.assertRaises(FileExistsError):evidence.evidence("Test",export=True)
            self.assertEqual(p.read_text(),"local")

    def test_retry_cannot_publish_changed_or_taken_directory(self):
        src=self.home/"staged"
        src.mkdir()
        dest=self.home/"published"
        exc=PermissionError("transient")
        exc.winerror=5
        with patch.object(Path,"rename",side_effect=exc),patch.object(core.time,"sleep"):
            with self.assertRaisesRegex(ValueError,"changed"):
                core.publish_directory(src,dest,verify=lambda:False)
        dest.mkdir()
        with self.assertRaises(FileExistsError):core.publish_directory(src,dest)
        self.assertTrue(src.exists())

if __name__=="__main__":
    unittest.main()
