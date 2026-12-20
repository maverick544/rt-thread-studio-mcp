"""Bounded serial health checks, all synthetic, no hardware and no port enumeration."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

MCP = Path(__file__).resolve().parents[1]/"MCP"
sys.path.insert(0, str(MCP))
NATIVE = sys.platform == "win32" and sys.version_info >= (3, 12)
if NATIVE:
    import studio_serial as serial


def beat(tick, sent, received=None, gaps=0, errors=0, adc=110):
    if received is None:
        received = sent
    return (f"board tick={tick} sent={sent} received={received} "
            f"gaps={gaps} errors={errors} adc={adc}\r\n")


def status(drops):
    return f"project=private chip=STM32F103C8T6 clock=72000000 uart_drops={drops}\r\n"


@unittest.skipUnless(NATIVE, "Studio host tests use Windows with Python 3.12+")
class HealthTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for prevent in (patch.object(serial, "_windows_api", side_effect=AssertionError("device access")),
                        patch.object(serial.catalog, "_ports", return_value=["COM17"]),
                        patch.multiple(serial.core, HERE=self.root, exclusive=nullcontext)):
            prevent.start()
            self.addCleanup(prevent.stop)

    def summary(self, text):
        raw = text.encode()
        summary = serial._summary(raw, serial._clean(raw), "COM17", 115200, 5000, [])
        self.assertLessEqual(len(raw), serial.LIMIT)
        self.assertTrue(serial._valid_schema(summary))
        return summary

    def test_drop_peak_persists_after_zero_and_tick_regression(self):
        doc = self.summary(status(3)+beat(45000, 226)+status(0)+beat(50, 1))
        self.assertEqual(doc["metrics"]["uart_drops"], 0)
        self.assertTrue(doc["fault_detected"])
        h = doc["health"]
        self.assertEqual(h["state"], "fault")
        self.assertEqual((h["uart_drops_last"], h["uart_drops_peak"], h["uart_decreases"]), (0, 3, 1))
        self.assertEqual((h["possible_resets"], h["tick_wraps"]), (1, 0))
        self.assertFalse(any(w in json.dumps(doc) for w in ("COM17", "private", "STM32F103C8T6")))

    def test_wrap_repeat_and_incomplete_evidence_are_distinct(self):
        h = self.summary(beat(4294966796, 226)+beat(500, 231))["health"]
        self.assertEqual((h["tick_wraps"], h["possible_resets"], h["state"]), (1, 0, "observed"))
        h = self.summary(beat(10, 4294967295)+beat(200, 1))["health"]
        self.assertEqual((h["counter_wraps"], h["possible_resets"]), (2, 0))
        h = self.summary(beat(1200, 6)*2)["health"]
        self.assertEqual((h["duplicate_frames"], h["state"]), (1, "review"))
        h = self.summary(beat(45000, 226)+beat(50, 1))["health"]
        self.assertEqual((h["possible_resets"], h["tick_regressions"], h["state"]), (1, 1, "review"))
        h = self.summary(beat(45000, 226)+beat(50, 227))["health"]
        self.assertEqual((h["possible_resets"], h["tick_regressions"]), (0, 1))
        self.assertEqual(self.summary("msh >")["health"]["state"], "insufficient")
        self.assertEqual(self.summary(beat(1000, 6))["health"]["state"], "insufficient")

    def test_stack_peaks_errors_and_malformed_beats(self):
        txt = ("thread pri status sp stack size max used left tick error tcb addr\n"
               "privateTask 10 suspend 0x00001010 0x00000400 92% 0x00000005 EINTRPT 0x20000020\n"
               "other 3 running 0x00001000 0x00000400 12% 0x00000009 OK 0x20000010\n"
               "privateTask 10 suspend 0x00001010 0x00000400 32% 0x00000009 EINTRPT 0x20000020\n")
        doc = self.summary(txt+beat(110, 1)+beat(300, 2))
        self.assertEqual((doc["thread_count"], doc["peak_stack_percent"]), (2, 92))
        self.assertEqual(doc["health"]["high_stack_threads"], 1)
        self.assertEqual(doc["health"]["state"], "review")
        self.assertNotIn("privateTask", json.dumps(doc))
        bad = self.summary(beat(10, 3, adc=4096)+beat(20, 4, adc=-9)+beat(0, 4294967296))
        self.assertEqual((bad["heartbeat_count"], bad["health"]["invalid_heartbeats"]), (0, 3))
        self.assertEqual(bad["health"]["state"], "review")
        for problem in (beat(10, 1, adc=-2), beat(10, 1, gaps=1), beat(10, 1, errors=1),
                        "HardFault\n", "assertion failed at line 2\n", "Stack overflow\n"):
            self.assertEqual(self.summary(problem)["health"]["state"], "fault")

    def test_chart_is_bounded_and_does_not_drop_faults_from_summary(self):
        text = "".join(beat(i*250, i, gaps=9 if i==1 else 0, adc=-2 if i==1 else 513)
                       for i in range(700))
        doc = self.summary(text)
        h = doc["health"]
        self.assertEqual((h["gaps_peak"], h["adc_timeouts"], h["state"]), (9, 1, "fault"))
        self.assertNotIn(2, [x["sample"] for x in h["timeline"]])
        self.assertEqual((len(h["timeline"]), h["omitted"]), (32, 668))
        self.assertEqual((h["timeline"][0]["sample"], h["timeline"][-1]["sample"]), (1, 700))
        key = serial._digest(doc)
        path = serial._capture_path(key)
        serial.core.atomic_data(path, doc)
        self.assertLess(path.stat().st_size, 16384)
        self.assertEqual(serial.read_capture(key), doc)

    def test_legacy_files_and_strict_numeric_chart(self):
        doc = self.summary(beat(500, 5)+beat(700, 6))
        legacy = dict(doc, port="COM17")
        legacy.pop("health")
        key = serial._digest(legacy)
        serial.core.atomic_data(serial._capture_path(key), legacy)
        self.assertEqual(serial.read_capture(key), legacy)
        for tamper in (lambda h:h.update(message="private"), lambda h:h.update(state="unsafe"),
                       lambda h:h["timeline"][0].update(adc="private"),
                       lambda h:h["timeline"][0].update(sample=True),
                       lambda h:h["timeline"][1].update(tick=701),
                       lambda h:h["timeline"].append(h["timeline"][0]),
                       lambda h:h.update(transport="private"),
                       lambda h:h.update(possible_resets=3)):
            bad = deepcopy(doc)
            tamper(bad["health"])
            key = serial._digest(bad)
            serial.core.atomic_data(serial._capture_path(key), bad)
            with self.assertRaises(ValueError):
                serial.read_capture(key)

    def test_transport_does_not_imply_healthy_firmware(self):
        with patch.object(serial, "_open_port", return_value=nullcontext(None)), \
             patch.object(serial, "_capture", return_value=(b"HardFault\n", [], True)):
            item = serial.serial("COM17", 115200, confirm=True)
        self.assertTrue(item["ok"])
        self.assertFalse(item["firmware_verified"])
        self.assertEqual(item["summary"]["health"]["transport"], "complete")
        self.assertEqual(item["summary"]["health"]["state"], "fault")
        self.assertNotIn("COM17", serial._capture_path(item["capture_id"]).read_text())
        with patch.object(serial, "_open_port", return_value=nullcontext(None)), \
             patch.object(serial, "_capture", return_value=(beat(1, 1).encode(), [], False)):
            item = serial.serial("COM17", 115200, commands=["stats"], confirm=True)
        self.assertFalse(item["ok"])
        self.assertEqual(item["summary"]["health"]["transport"], "missing_prompt")
        self.assertEqual(item["summary"]["health"]["state"], "review")
