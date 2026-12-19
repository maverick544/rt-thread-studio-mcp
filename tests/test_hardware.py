"""Hardware adapters with synthetic ELF, fake ST-LINK and in-memory serial channels.

These tests do not enumerate host ports, start a vendor tool, or access a probe.
"""
import ctypes as ct
import hashlib
import importlib.util
import json
from contextlib import nullcontext
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock


MCP = Path(__file__).resolve().parents[1] / "MCP"
SERIAL_NO = "1234567890ABCDEF12345678"
UID = "11223344556677889900AABB"
ADDR = 0x08000000
CHIP = "STM32F407ZGT6"
BOARD = "custom-f407zg"
PROJECT = "TestBoard"


def module(name):
    spec = importlib.util.spec_from_file_location(name, MCP/(name+".py"))
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def write_json(path, doc):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sample_elf(size=512, stack=0x20002000, reset=ADDR+393):
    raw = bytearray(256+size+4)
    raw[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHIII", raw, 16, 2, 40, 1, reset, 52)
    struct.pack_into("<HH", raw, 42, 32, 3)
    struct.pack_into("<8I", raw, 52, 1, 256, ADDR, ADDR, size, size, 5, 4)
    struct.pack_into("<8I", raw, 84, 1, 256+size, 0x20000000, ADDR+size, 4, 16, 6, 4)
    struct.pack_into("<8I", raw, 116, 1, 0, 0x20000010, ADDR+size+16, 0, 512, 6, 4)
    vectors = [stack, reset]+[ADDR+393]*96
    for index in (7,8,9,10,13):
        vectors[index] = 0
    struct.pack_into("<98I", raw, 256, *vectors)
    raw[648:650] = b"\xfe\xe7"
    raw[-4:] = b"DATA"
    return bytes(raw)


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        (self.base/"state").mkdir()
        self.core = SimpleNamespace(
            HERE=self.base, IDE=self.base/"IDE", NO_WINDOW=0,
            file_sha256=sha, atomic_data=write_json, exclusive=nullcontext,
            decode=lambda b:b.decode("utf8"), SAFE_NAME=re.compile("[A-Za-z][A-Za-z0-9_-]+"),
            is_sim_project=lambda p:p=="RTT_QueueDemo",
        )
        catalog = SimpleNamespace(_path=lambda base, rel:base/rel, _ports=lambda:["COM12"])
        self.board = SimpleNamespace(identify=lambda p:dict(
            ok=True, project=p, chip=CHIP, board=BOARD, hardware_only=True,
            profile="stm32f407zg-v1", settings={"pwm_pin":"PA6"}))
        imports = patch.dict(sys.modules, {"studio_core":self.core, "studio_catalog":catalog, "studio_board":self.board})
        imports.start()
        self.addCleanup(imports.stop)
        self.ser = module("studio_serial")
        sys.modules["studio_serial"] = self.ser
        self.hw = module("studio_hardware")
        # Even a broken test path must not reach hardware or start software.
        self.ser._windows_api = Mock(side_effect=AssertionError("No device access in offline tests"))
        self.run = Mock(side_effect=AssertionError("No vendor process in offline tests"))
        self.hw.sp = SimpleNamespace(run=self.run, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE,
                                     STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired)


class FirmwareTests(Fixture):
    def setUp(self):
        super().setUp()
        self.elf = self.base/"rtthread.elf"
        self.elf.write_bytes(sample_elf())
        self.core.checked_build = lambda project, cfg: (self.elf, dict(
            input_hash="a"*64, schema=2, elf_hashes={self.elf.name:sha(self.elf)}))
        self.debug_root = self.core.IDE/self.hw._STLINK
        self.files = {}
        self.install_fake("1.6.0")
        self.core.file_sha256 = lambda p:self.files[p] if p in self.files else sha(p)
        self.targets = [UID, UID]
        self.calls = []
        self.report = f"ST-LINK SN   : {SERIAL_NO}\nDevice ID : 0x413\nFlash size  : 1 MBytes\n"
        self.result = "File download complete\nDownload verified successfully\nSoftware reset is performed\n"

    def install_fake(self, version):
        for rel, digest in self.hw._FILES.items():
            path = self.debug_root/version/"tools"/rel
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"test-only")
            self.files[path] = digest

    def execute(self, args, **kwargs):
        self.calls.append(args)
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(args[1:4], ["-c","port=SWD","sn="+SERIAL_NO])
        self.assertFalse(set(args) & {"-e", "--erase", "all", "-rdu", "-ob", "-y", "--yes"})
        if "-u" in args:
            self.assertEqual(args[4:-1], ["mode=HOTPLUG","-u","0x1FFF7A10","12"])
            Path(args[-1]).write_bytes(bytes.fromhex(self.targets.pop(0)))
            text = self.report
        else:
            self.assertEqual(args[4:6], ["mode=NORMAL", "-w"])
            self.assertEqual(args[7:], ["0x08000000", "-v", "-rst"])
            self.assertEqual(Path(args[6]).read_bytes(), self.elf.read_bytes()[256:])
            text = self.report+self.result
        return SimpleNamespace(returncode=0, stdout=text.encode())

    def call(self, action="preview", **extras):
        args = dict(project=PROJECT, chip=CHIP, board=BOARD, probe_serial=SERIAL_NO, action=action)
        if action != "preview":
            args.update(confirm=True, expected_sha256=self.plan["plan_sha256"])
            if action == "program":
                args.update(expected_uid=UID)
        return self.hw.flash(**dict(args, **extras))

    def authorize(self):
        self.plan = self.call()
        self.run.side_effect = self.execute
        probe = self.call("probe")
        self.assertEqual(probe["target_uid"], UID)
        self.assertFalse(probe["program_attempted"])
        self.assertNotIn(UID, self.hw._receipt(self.plan).read_text(encoding="utf8"))

    def test_image_places_bytes_at_physical_addresses(self):
        elf = sample_elf()
        self.assertEqual(self.hw._flash_image(elf), elf[256:])
        self.assertEqual(self.call()["binary_bytes"], 516)
        self.assertEqual(self.call()["erase_sectors"], [0])
        self.elf.write_bytes(sample_elf(65536))
        self.assertEqual(self.call()["erase_sectors"], [0,1,2,3,4])
        self.assertEqual(self.call()["erase_through"], "0x0801FFFF")
        self.assertFalse(self.call()["hardware_accessed"])

    def test_image_rejects_corrupt_or_unsupported_loads(self):
        bad = [sample_elf()[:56], sample_elf()[:-1], sample_elf(896*1024),
               sample_elf(stack=0x20000004), sample_elf(reset=ADDR+64),
               sample_elf(reset=ADDR+10001), sample_elf(reset=ADDR+1)]
        for offset,value in [(18,0), (28,123456), (52+12,ADDR+4), (52+24,4), (256+16*4,0),
                             (84+12,ADDR), (84+12,0x1fff0000), (116+8,0x70000000)]:
            data = bytearray(sample_elf())
            struct.pack_into("<I", data, offset, value)
            bad.append(data)
        for elf in bad:
            with self.assertRaises(ValueError):
                self.hw._flash_image(elf)

    def test_identifies_pack_by_actual_bytes(self):
        self.assertTrue(self.hw.programmer_status()["ready"])
        self.install_fake("2.11.0")
        self.assertEqual(self.hw.programmer_status()["package"], "2.11.0")
        self.files[self.debug_root/"2.11.0/tools/bin/FlashLoader/0x413.stldr"] = "a"*64
        self.assertEqual(self.hw.programmer_status()["package"], "1.6.0")
        self.files[self.debug_root/"1.6.0/tools"/self.hw._PROGRAMMER] = self.hw._LEGACY
        self.assertEqual(self.hw.programmer_status()["version"], "2.7.0")
        self.assertEqual(self.call()["reason"], "programmer_unavailable")
        self.files[self.debug_root/"1.6.0/tools"/self.hw._PROGRAMMER] = "b"*64
        self.assertFalse(self.hw.programmer_status()["ready"])

    def test_unknown_dependency_and_absence(self):
        (self.debug_root/"1.6.0/tools/bin/other.dll").write_bytes(b"unexpected")
        self.assertFalse(self.hw.programmer_status()["ready"])
        self.core.IDE = self.base/"empty"
        self.assertEqual(self.hw.programmer_status()["reason"],"missing")

    def test_preview_is_local_and_rejects_simulation_or_changed_identity(self):
        self.assertNotIn(SERIAL_NO, json.dumps(self.call()))
        for params in (dict(project="RTT_QueueDemo"),dict(configuration="Release"), dict(confirm=True),
                       dict(chip="STM32F407ZG"),dict(board="unknown"),dict(probe_serial="1 -e all"),
                       dict(probe_serial=SERIAL_NO+"1"),dict(action="write")):
            with self.assertRaises(ValueError):
                self.hw.flash(**dict(dict(project=PROJECT, chip=CHIP, board=BOARD, probe_serial=SERIAL_NO), **params))
        self.board.identify = lambda p:{"ok":True,"project":p,"hardware_only":False}
        with self.assertRaises(ValueError):
            self.call()
        self.run.assert_not_called()

    def test_only_current_build(self):
        self.core.checked_build = Mock(side_effect=ValueError("rebuild"))
        with self.assertRaisesRegex(ValueError, "rebuild"):
            self.call()
        self.core.checked_build = lambda p,c: (self.elf,dict(schema=2,elf_hashes={self.elf.name:"a"*64}))
        with self.assertRaises(ValueError):
            self.call()

    def test_all_f1_identities_are_compile_only_even_with_mixed_fields(self):
        self.core.checked_build = Mock(side_effect=AssertionError("Do not inspect an F1 image for flash"))
        original = self.board.identify(PROJECT)
        for family in ("STM32F103C8","STM32F103C8T6","STM32F103ZE","STM32F103ZET6"):
            for altered in (dict(chip=family),dict(board="custom-f103c8"),
                            dict(profile="stm32f103-v1"),
                            dict(chip=family,board="custom-f103ze",profile="stm32f103-v1")):
                self.board.identify = lambda p:dict(original, **altered)
                for claimed in (CHIP, family):
                    with self.assertRaises(ValueError):
                        self.call(chip=claimed)
        self.core.checked_build.assert_not_called()
        self.run.assert_not_called()

    def test_confirm_and_plan_are_mandatory(self):
        self.plan = self.call()
        for x in ({"confirm":False}, {"confirm":1}, {"expected_sha256":""}, {"expected_sha256":"a"*64},
                  {"probe_serial":"B"*24}, {"expected_uid":UID}):
            with self.assertRaises(ValueError):
                self.call("probe",**x)
        with self.assertRaises(ValueError):
            self.call("program")
        self.elf.write_bytes(sample_elf(480))
        with self.assertRaises(ValueError):
            self.call("probe")
        self.run.assert_not_called()

    def test_verified_download_only_once(self):
        self.authorize()
        result = self.call("program")
        self.assertTrue(result["ok"] and result["verified"] and result["programmed"])
        self.assertFalse(result["execution_verified"])
        self.assertEqual(len(self.calls),3)
        with self.assertRaises(ValueError):
            self.call("program")
        self.assertEqual(len(self.calls),3)
        self.assertFalse(list((self.base/"state").glob("stlink-*")))

    def test_expired_or_unrelated_probe(self):
        self.authorize()
        for uid in ("", "F"*24):
            with self.assertRaises(ValueError):
                self.call("program",expected_uid=uid)
        with patch.object(self.hw,"time", SimpleNamespace(time=lambda:0)):
            with self.assertRaises(ValueError):
                self.call("program")
        self.assertEqual(len(self.calls),1)

    def test_disconnected_or_swapped_board_stops_write(self):
        self.authorize()
        self.targets = ["AB"*12]
        self.assertEqual(self.call("program")["reason"],"target_uid_mismatch")
        self.assertTrue(all("-u" in x for x in self.calls))
        with self.assertRaises(ValueError):
            self.call("program")

    def test_rejects_wrong_hardware_family_or_probe(self):
        self.plan = self.call()
        self.run.side_effect = self.execute
        original = self.report
        for old,new,reason in [(SERIAL_NO,"1"*24,"probe_mismatch"), ("0x413","0x419","device_family_mismatch"),
                               ("1 MBytes","512 KBytes","flash_size_mismatch")]:
            self.report = original.replace(old,new)
            self.targets = [UID]
            self.assertEqual(self.call("probe")["reason"],reason)
        self.report = original.replace("1 MBytes","1024 KB")
        self.targets = ["FF"*12]
        self.assertEqual(self.call("probe")["reason"],"target_uid_invalid")
        self.targets = ["FF"*11]
        self.assertEqual(self.call("probe")["reason"],"target_uid_missing")
        self.assertTrue(all("-u" in x for x in self.calls))

    def test_firmware_drift_during_probe_blocks_write(self):
        self.authorize()
        def change(*args, **kwargs):
            result = self.execute(*args, **kwargs)
            self.elf.write_bytes(sample_elf(576))
            return result
        self.run.side_effect = change
        with self.assertRaisesRegex(ValueError, "Inputs changed"):
            self.call("program")
        self.assertTrue(all("-u" in x for x in self.calls))

    def test_unverified_or_unknown_write_is_not_a_success(self):
        self.authorize()
        self.result = "File download complete\n"
        outcome = self.call("program")
        self.assertFalse(outcome["ok"])
        self.assertIsNone(outcome["programmed"])
        self.assertTrue(outcome["program_attempted"])
        self.assertEqual(outcome["reason"], "verification_unconfirmed")
        with self.assertRaises(ValueError):
            self.call("program")

    def test_cli_error_classification_does_not_leak_output(self):
        self.plan = self.call()
        self.run.side_effect = [subprocess.TimeoutExpired("cmd",25),
                                SimpleNamespace(returncode=1,stdout=("Error: no target "+UID).encode())]
        self.assertEqual(self.call("probe")["reason"], "programmer_timeout")
        result = self.call("probe")
        self.assertEqual(result["reason"], "target_not_found")
        self.assertNotIn(UID, json.dumps(result))


class Clock:
    def __init__(self):
        self.now = 0

    def monotonic(self):
        return self.now

    def sleep(self, delay):
        self.now += delay


class Channel:
    def __init__(self, data, replies=()):
        self.data, self.replies = data, iter(replies)
        self.sent = []

    def read(self, size):
        block, self.data = self.data[:size], self.data[size:]
        return block

    def send(self, command):
        self.sent.append(command)
        self.data += next(self.replies, b"")


class SerialTests(Fixture):
    def sample(self, channel, **kwargs):
        opts = dict(port="COM12", baud=115200, duration_ms=800, confirm=True)
        self.ser.time = Clock()
        self.ser._open_port = Mock(return_value=nullcontext(channel))
        return self.ser.serial(**dict(opts,**kwargs))

    def test_preview_does_not_open_or_store(self):
        result = self.ser.serial("com12",115200,commands=["version"])
        self.assertTrue(result["preview"] and result["present"])
        self.assertFalse(result["opened"])
        self.ser._windows_api.assert_not_called()
        self.assertFalse(list((self.base/"state").iterdir()))
        missing = self.ser.serial("COM11",115200,confirm=True)
        self.assertEqual(missing["reason"], "port_not_listed")

    def test_closed_set_of_serial_arguments(self):
        for args in (dict(port="COM0"),dict(port=r"\\.\COM12"),dict(port="COM12 "),
                     dict(baud=0),dict(duration_ms=249),dict(duration_ms=30001),
                     dict(include_text=1),dict(confirm=1),dict(commands="version"),
                     dict(commands=["version","version"]),dict(commands=["list thread\r"]),
                     dict(commands=["version","list thread","stats","hw_status","free"]),
                     dict(commands=["reset"]),dict(commands=["stats;reset"])):
            with self.assertRaises(ValueError):
                self.ser.serial(**dict(dict(port="COM12",baud=115200),**args))
        self.ser._windows_api.assert_not_called()

    def test_capture_is_redacted_and_verifiable(self):
        raw = (b"private-board-label\r\n- RT - Thread Operating System\r\n / | \\ 5.2.1 build Dec 19\r\n"
               b"thread   pri  status sp stack size max used left tick error tcb addr\n"
               b"sensor  10  suspend 0x00001010 0x00000400 88% 0x00000005 EINTRPT 0x20000020\n"
               b"main    20  running 0x00001010 0x00000400 02% 0x00000008 OK 0x20001000\n"
               b"msh >board tick=100 sent=2 received=1 gaps=0 errors=0 adc=-1\r\n"
               b"board tick=350 sent=3 received=2 gaps=0 errors=0 adc=804\r\n")
        channel = Channel(raw)
        result = self.sample(channel)
        self.ser._open_port.assert_called_once_with("COM12",115200,False)
        self.assertTrue(result["ok"])
        self.assertFalse(channel.sent)
        self.assertNotIn("serial_text", result)
        saved = self.ser.read_capture(result["capture_id"])
        self.assertEqual(saved,result["summary"])
        self.assertFalse(saved["firmware_verified"])
        self.assertEqual(saved["thread_count"],2)
        self.assertEqual(saved["peak_stack_percent"],88)
        self.assertTrue(saved["tick_changed"])
        self.assertEqual(saved["last_heartbeat"]["adc"],804)
        self.assertEqual(saved["versions"],["5.2.1"])
        self.assertEqual(saved["raw_sha256"],hashlib.sha256(raw).hexdigest())
        doc = self.ser._capture_path(result["capture_id"]).read_bytes()
        for part in (b"sensor", b"private-board-label", b"0x20000020"):
            self.assertNotIn(part,doc)

    def test_empty_timeout_and_fault_markers(self):
        self.assertEqual(self.sample(Channel(b""))["reason"], "no_data")
        result = self.sample(Channel(b"simulation only\n\x1b[0mHardFault\n"))
        self.assertTrue(result["summary"]["fault_detected"])
        self.assertTrue(result["summary"]["simulation_marker"])
        event = self.sample(Channel(b"board tick=300 sent=2 received=0 gaps=0 errors=0 adc=-2\n"))
        self.assertTrue(event["summary"]["fault_detected"])

    def test_numeric_metrics_only(self):
        result = self.sample(Channel(
            b"device type ref count\n---- ----- ----------\nuart1 Character Device 2\n"
            b"msh >list msgqueue\nmsgqueue entry suspend thread\n-------- ----- -----\n"
            b"samples  0002  1:private-thread\n"
            b"msh >free\ntotal    : 12500\nused     : 5500\nmaximum  : 5800\navailable: 7000\n"
            b"msh >hw_status\nproject=private-label chip=STM32F407ZG clock=84000000 uart_drops=2\n"))
        doc = self.ser.read_capture(result["capture_id"])
        self.assertTrue(doc["fault_detected"])
        self.assertNotIn("private", json.dumps(doc))
        self.assertEqual(doc["metrics"],dict(heap_total=12500,heap_maximum=5800,heap_used=5500,
                       heap_available=7000,device_count=1,clock_hz=84000000,uart_drops=2,
                       queue_count=1,queue_entries=2,queue_waiters=1))

    def test_command_rejection_does_not_send_followup(self):
        channel = Channel(b"msh >", [b"stats: command not found.\r\nmsh >"])
        result = self.sample(channel,commands=["stats","version"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"],"command_rejected")
        self.assertEqual(channel.sent,["stats"])

    def test_explicit_raw_capture_and_hard_limit(self):
        result = self.sample(Channel(b"private\n"+b"X"*100000), include_text=True)
        self.assertIn("private", result["serial_text"])
        self.assertTrue(result["text_truncated"])
        self.assertEqual(len(result["serial_text"]),4096)
        self.assertEqual(result["summary"]["byte_count"],65536)
        self.assertTrue(result["summary"]["truncated"])
        self.assertNotIn("private", self.ser._capture_path(result["capture_id"]).read_text(encoding="utf8"))

    def test_disk_edits_rejected_even_with_new_digest(self):
        doc = self.sample(Channel(b"hello\n"))
        key = doc["capture_id"]
        altered = dict(doc["summary"],serial_text="unexpected")
        write_json(self.ser._capture_path(key),altered)
        second = self.ser._digest(altered)
        write_json(self.ser._capture_path(second),altered)
        for value in (key,second,"../outside","f"*64):
            with self.assertRaises(ValueError):
                self.ser.read_capture(value)

    def test_never_send_without_idle_prompt(self):
        for text in (b"\nlist thread\n", b"msh >pending", b"other msh >", b"prefix\nmsh >x\n"):
            channel = Channel(text)
            r = self.sample(channel,commands=["list thread"])
            self.assertEqual(r["reason"],"missing_prompt")
            self.assertFalse(channel.sent)

    def test_command_boundary_and_timeout(self):
        commands = ["version","list thread"]
        channel = Channel(b"msh >", [b"version\nno second prompt\n"])
        r = self.sample(channel,commands=commands)
        self.assertEqual(channel.sent,["version"])
        self.assertFalse(r["commands_complete"])
        channel = Channel(b"\r\nmsh >", [b"version\r\nmsh >", b"list thread\nmsh >"])
        r = self.sample(channel,commands=commands)
        self.assertTrue(r["commands_complete"])
        self.assertEqual(channel.sent,commands)
        self.ser._open_port.assert_called_once_with("COM12",115200,True)

    def test_windows_port_contract_and_restore_on_failure(self):
        # Emulate Win32 calls at the ctypes boundary without opening a Windows resource.
        self.assertEqual(ct.sizeof(self.ser._DCB),28)
        self.assertEqual(ct.sizeof(self.ser._Timeouts),20)
        events = []
        def record(handle, cptr):
            doc = cptr._obj
            events.append((handle, doc.BaudRate if hasattr(doc,"BaudRate") else doc.ReadIntervalTimeout))
            return True
        kernel = SimpleNamespace(CreateFileW=Mock(return_value=20),
                    GetCommState=Mock(return_value=True), GetCommTimeouts=Mock(return_value=True),
                    SetCommState=record, SetCommTimeouts=record,
                    CloseHandle=Mock(return_value=True))
        self.ser._windows_api = lambda:kernel
        with self.assertRaisesRegex(OSError, "disconnect"):
            with self.ser._open_port("COM12",115200,False) as serial:
                with self.assertRaises(ValueError):
                    serial.send("version")
                raise OSError("disconnect")
        kernel.CreateFileW.assert_called_once_with(r"\\.\COM12",0x80000000,0,None,3,0,None)
        kernel.CloseHandle.assert_called_once_with(20)
        self.assertEqual(events,[(20,115200),(20,0xffffffff),(20,0),(20,0)])

    def test_serial_io_failure_reports_partial_state(self):
        self.ser._open_port = Mock(side_effect=OSError("untrusted details"))
        result = self.ser.serial("COM12",115200,confirm=True)
        self.assertEqual(result["reason"],"serial_io")
        self.assertNotIn("untrusted details",json.dumps(result))


if __name__=="__main__":
    unittest.main()
