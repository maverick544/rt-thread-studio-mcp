"""Session, command timing, and stale-build checks without a window or QEMU."""
import csv
from contextlib import nullcontext
from copy import deepcopy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess  # load the platform-specific backend before mocking the Windows panel lock
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


MCP = Path(__file__).resolve().parents[1]/"MCP"
sys.path.insert(0,str(MCP))
import studio_panel_trace as trace


def sample(tick, pin=1, auto=1, flips=0):
    return dict(tick=tick, odr=pin, auto=auto, flips=flips, mode=1, sent=tick//5,
                received=tick//5, gaps=0, errors=0)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.status = dict(session="1"*32, session_id="1"*32, project="PulseLab", build_time="2026-12-19 11:30:12",
                           running=True, elf_sha256="a"*64, input_sha256="b"*64, image_sha256="c"*64,
                           ack="2"*32, sample_time=time.time())
        self.history = trace.Timeline()
        self.ms = 0
        self.history.clock_ms = lambda:self.ms
        self.history.append(sample(100))
        self.ms = 50
        on = self.history.issue("on","mcp")
        self.ms = 660
        self.history.reply(on, sample(670,0,0))
        self.ms = 670
        self.history.append(sample(680,0,0),on)
        self.ms = 750
        self.history.append(sample(760,0,0))
        self.packet = self.history.packet(self.status)
        self.status.update(capture_sha256=trace.digest(self.packet))

    def test_event_timing_and_csv_match_same_instance(self):
        data, raw = trace.describe(self.packet, self.status)
        self.assertEqual(data["source"], "live_panel")
        self.assertEqual(data["samples"],3)
        self.assertNotIn("observations_passed",data)  # independent studio_trace has a different contract
        self.assertEqual(data["changes_seen"],1)
        self.assertEqual(data["uncertain_before"],[2])
        self.assertFalse(data["queue_fault_seen"])
        self.assertEqual(data["csv_sha256"],hashlib.sha256(raw).hexdigest())
        rows=list(csv.DictReader(io.StringIO(raw.decode("ascii"))))
        self.assertEqual([r["action"] for r in rows],["","on",""])
        self.assertEqual(rows[1]["origin"],"mcp")
        self.assertEqual((rows[1]["issued_ms"],rows[1]["reply_ms"],rows[1]["tick"]),("50","660","680"))
        self.assertEqual({r["elf_sha256"] for r in rows},{self.packet["elf_sha256"]})
        self.assertEqual({r["session_id"] for r in rows},{self.packet["session_id"]})

    def test_old_samples_and_their_events_leave_together(self):
        for i in range(240):
            self.ms+=80
            self.history.append(sample(840+i*80))
        packet=self.history.packet(self.status)
        data,_=trace.describe(packet,dict(self.status,capture_sha256=trace.digest(packet)))
        self.assertEqual((data["samples"],data["discarded_samples"]),(240,3))
        self.assertEqual(data["events"],[])
        self.assertEqual(data["points"][0][0],4)

    def test_tick_wrap_starts_fresh_window(self):
        self.ms+=80
        self.history.append(sample(2))
        packet=self.history.packet(self.status)
        with self.assertRaisesRegex(ValueError,"next tick"):
            trace.describe(packet,dict(self.status,capture_sha256=trace.digest(packet)))
        self.assertEqual(packet["events"],[])

    def test_wrong_session_elf_and_ack_are_rejected(self):
        for field,value in (("ack","f"*32),("session","3"*32),("session_id","4"*32),("elf_sha256","a"*63+"b"),
                            ("project","Different"),("capture_sha256","a"*64),("running",False),
                            ("input_sha256","0"*64),("image_sha256","0"*64)):
            with self.subTest(field=field),self.assertRaises(ValueError):
                trace.describe(self.packet,dict(self.status,**{field:value}))

    def test_invalid_data_never_reaches_export(self):
        for group,index,key,value in (("points",0,0,10),("points",1,2,0),("points",1,3,"</script>"),
                ("points",2,9,True),("events",0,"issued_ms",680),("events",0,"reply_ms",700),
                ("events",0,"tick",681),("events",0,"origin","unknown"),("events",0,"action","=1+1"),
                ("events",0,"issued_utc","text"),("events",0,"sample",0)):
            doc=deepcopy(self.packet)
            doc[group][index][key]=value
            with self.subTest(group=group,key=key),self.assertRaises(ValueError):
                trace.describe(doc,dict(self.status,capture_sha256=trace.digest(doc)))

    def test_missed_changes_and_faults_are_visible(self):
        doc=deepcopy(self.packet)
        doc["points"][1][3]=1
        doc["points"][2][5]=4
        doc["points"][2][9]=1
        data,_=trace.describe(doc,dict(self.status,capture_sha256=trace.digest(doc)))
        self.assertEqual(data["uncertain_before"],[2,3])
        self.assertEqual(data["command_mismatch_samples"],[2])
        self.assertTrue(data["queue_fault_seen"])

    def test_export_files_immutable_and_no_root_path(self):
        with TemporaryDirectory() as tmp:
            core=SimpleNamespace(HERE=Path(tmp),file_sha256=lambda p:hashlib.sha256(p.read_bytes()).hexdigest())
            art=SimpleNamespace(_file=lambda p,b:p,_mkdir_checked=lambda p:p.mkdir(exist_ok=True))
            with patch.dict(sys.modules,dict(studio_core=core, studio_artifacts=art)), \
                 patch.object(Path,"is_junction",lambda _:False,create=True):
                result=trace.export(self.packet,self.status)
                self.assertEqual(result,trace.export(self.packet,self.status))
                for key,digest in (("html","html_sha256"),("csv","csv_sha256"),("trace_json","trace_sha256")):
                    file=Path(result[key])
                    self.assertEqual(core.file_sha256(file),result[digest])
                    self.assertNotIn(tmp.encode(),file.read_bytes())
                self.assertEqual(json.loads(Path(result["trace_json"]).read_bytes())["points"],self.packet["points"])
                changed=Path(result["html"])
                changed.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError,"No files overwritten"):
                    trace.export(self.packet,self.status)
                self.assertEqual(changed.read_bytes(),b"changed")

    def test_panel_route_refuses_stale_or_unowned_sessions(self):
        meta=dict(timestamp=self.status["build_time"],input_hash=self.status["input_sha256"],
                  elf_hashes={"rtthread.elf":self.status["elf_sha256"]})
        with TemporaryDirectory() as tmp:
            core=SimpleNamespace(HERE=Path(tmp),DEMO="Demo",exclusive=nullcontext,
                                 is_sim_project=lambda p:True,checked_demo=lambda p:(None,meta))
            with patch.dict(sys.modules,dict(studio_core=core,msvcrt=SimpleNamespace())), \
                 patch.object(Path,"is_junction",lambda _:False,create=True):
                spec=importlib.util.spec_from_file_location("panel_api",MCP/"panel_api.py")
                ipc=importlib.util.module_from_spec(spec)
                spec.loader.exec_module(ipc)
                ipc.active=lambda:False
                with self.assertRaisesRegex(ValueError,"Open"):
                    ipc.request("capture","PulseLab")
                ipc.active=lambda:True
                ipc.publish(ipc.STATUS,self.status)
                with self.assertRaisesRegex(ValueError,"different project"):
                    ipc.request("capture","Another")
                self.assertTrue(ipc.request("status","PulseLab")["latest_image"])
                for stale in (dict(self.status,input_sha256="c"*64),dict(self.status,elf_sha256="4"*64),
                              dict(self.status,build_time="2026-12-19 11:30:15")):
                    ipc.publish(ipc.STATUS,stale)
                    self.assertFalse(ipc.request("status","PulseLab")["latest_image"])
                    with self.assertRaisesRegex(RuntimeError,"previous build"):
                        ipc.request("capture","PulseLab")
                self.assertFalse(ipc.REQUEST.exists())


if __name__=="__main__":
    unittest.main()
