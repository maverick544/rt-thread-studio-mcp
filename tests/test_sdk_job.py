"""Simulate interrupted pinned SDK downloads and consumer restarts, without a network."""
from pathlib import Path
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"MCP"))
SUPPORTED=sys.platform=="win32" and sys.version_info>=(3,12)
if SUPPORTED:
    import studio_core as core
    import studio_environment as env
    import studio_sdk_job as jobs
    import studio_sdk_install as sdk


class Reply(io.BytesIO):
    def __init__(self, data, status=200, content_range=""):
        super().__init__(data)
        self.status=status
        self.headers={"Content-Range":content_range}


@unittest.skipUnless(SUPPORTED,"Windows Studio SDK")
class TransferTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.home=self.base/"MCP"
        self.home.mkdir()
        self.ide=self.base/"IDE"
        self.ide.mkdir()
        local=patch.multiple(core,HERE=self.home,IDE=self.ide)
        local.start()
        self.addCleanup(local.stop)
        self.args={"action":"start","chip":"STM32F407ZGT6","board":"custom-f407zg","with_sdk":False}
        doc=sdk.catalog()
        self.row=doc["packages"]["gcc"]
        self.data=b"fixed-archive-test"*15000
        self.row.update(size=len(self.data),sha256=hashlib.sha256(self.data).hexdigest())
        self.file=sdk.cache_root()/sdk.package_name(self.row)
        self.lock=patch.object(sdk,"catalog",return_value=doc)
        self.lock.start()
        self.addCleanup(self.lock.stop)
        self.http=patch.object(sdk.urllib.request,"build_opener")
        self.net=self.http.start().return_value.open
        self.addCleanup(self.http.stop)
        self.spawn=patch.object(jobs.sp,"Popen")
        self.popen=self.spawn.start()
        self.addCleanup(self.spawn.stop)
        # The simulated process is driven manually by each test.
        self.handoff=jobs._wait_for_worker
        waiter=patch.object(jobs,"_wait_for_worker")
        self.waiter=waiter.start()
        self.addCleanup(waiter.stop)

    def start(self):
        preview=jobs.job(**self.args)
        self.assertTrue(preview["can_apply"])
        return jobs.job(**self.args,apply=True,expected_sha256=preview["plan_sha256"])

    def partial(self):
        stop=len(self.data)//4
        row=self.start()
        self.net.return_value=Reply(self.data[:stop])
        with patch.object(sdk,"MAX_CACHE_ATTEMPTS",1):
            self.assertEqual(jobs._work(row["job_id"]),1)
        self.assertEqual(jobs.job()["stage"],"failed")
        self.assertFalse(self.file.exists())
        return stop

    def test_preview_not_interchangeable_with_foreground(self):
        self.assertFalse(jobs.job()["found"])
        pv=jobs.job(**self.args)
        self.assertEqual(pv["changes"],["gcc"])
        self.net.assert_not_called()
        self.popen.assert_not_called()
        other=env.environment(chip=self.args["chip"],board=self.args["board"],with_sdk=False,action="cache")
        with self.assertRaises(ValueError):
            jobs.job(**self.args,apply=True,expected_sha256=other["plan_sha256"])
        self.assertFalse(self.file.exists())
        self.assertFalse(jobs.job()["found"])
        self.assertFalse((self.ide/"repo").exists())

    def test_preview_reports_busy_or_invalid_cache_without_starting(self):
        self.assertFalse((self.home/"state").exists())
        preview=jobs.job(**self.args)
        self.assertTrue(preview["can_apply"])
        self.assertFalse((self.home/"state").exists())
        self.file.parent.mkdir(exist_ok=True,parents=True)
        self.file.write_bytes(b"unrelated")
        invalid=jobs.job(**self.args)
        self.assertFalse(invalid["can_apply"])
        self.assertIn("blocked",invalid["next_step"])
        self.file.unlink()
        row=self.start()
        self.assertEqual(row["request"],preview["request"])
        duplicate=jobs.job(**self.args)
        self.assertFalse(duplicate["can_apply"])
        self.assertIn(jobs._BUSY,duplicate["blocked"])
        self.net.assert_not_called()

    def test_expired_worker_never_resumes_a_stopped_queue(self):
        row=self.start()
        with patch.object(jobs.time,"time",return_value=jobs.time.time()+100):
            with jobs._gate() as locked:
                self.assertTrue(locked)
                self.assertFalse(jobs.status()["active"])
            self.assertEqual(jobs._work(row["job_id"]),1)
        result=jobs.status()
        self.assertEqual((result["stage"],result["last_stage"]),("interrupted","queued"))
        self.net.assert_not_called()

    def test_handoff_detects_early_exit_without_waiting_for_queue_expiry(self):
        first=self.start()
        self.waiter.assert_called_once_with(first["job_id"],self.popen.return_value)
        self.popen.return_value.poll.return_value=1
        self.handoff(first["job_id"],self.popen.return_value)
        self.assertEqual(jobs.status()["stage"],"interrupted")
        self.assertFalse(jobs.status()["active"])
        self.assertTrue(jobs.job(**self.args)["can_apply"])
        self.net.assert_not_called()

    def test_handoff_observes_writer_and_reports_subsequent_loss(self):
        task=self.start()
        journal=jobs.Journal(jobs._record(task["job_id"]))
        self.popen.return_value.poll.return_value=None
        with patch.object(jobs.time,"sleep",side_effect=lambda _:journal.update("checking")):
            self.handoff(task["job_id"],self.popen.return_value)
        result=jobs.status()
        self.assertEqual((result["stage"],result["last_stage"]),("interrupted","checking"))
        self.assertIn("连接",result["next_step"])
        self.net.assert_not_called()

    def test_cancel_wins_over_network_timeout_or_range_retry(self):
        self.partial()
        for err in [TimeoutError(),urllib.error.HTTPError("https://example.invalid",416,"range",{},None)]:
            row=self.start()
            def cancel(*args,**kw):
                options=dict(action="cancel",job_id=row["job_id"])
                token=jobs.job(**options)["plan_sha256"]
                self.assertTrue(jobs.job(**options,apply=True,expected_sha256=token)["cancel_requested"])
                raise err
            self.net.reset_mock()
            self.net.side_effect=cancel
            self.assertEqual(jobs._work(row["job_id"]),1)
            self.net.assert_called_once()
            self.assertEqual(jobs.status()["stage"],"cancelled")
            self.assertFalse(self.file.exists())

    def test_atomic_progress_retry_is_bounded_and_limited_to_sharing_errors(self):
        file=self.home/"state"/"progress.json"
        core.atomic_data(file,{"n":1})
        replace=os.replace
        busy=PermissionError("busy")
        busy.winerror=5
        def release(src,dst):
            if move.call_count==1:
                raise busy
            return replace(src,dst)
        with patch.object(core.os,"replace",side_effect=release) as move:
            core.atomic_data(file,{"n":2})
            self.assertEqual(move.call_count,2)
        for err,limit in [(busy,6),(OSError("no space"),1)]:
            with patch.object(core.time,"sleep"), patch.object(core.os,"replace",side_effect=err) as move:
                with self.assertRaises(OSError):
                    core.atomic_data(file,{"n":3})
                self.assertEqual(move.call_count,limit)
            self.assertEqual(json.loads(file.read_bytes()),{"n":2})
            self.assertEqual(list(file.parent.glob("*.tmp")),[])

    def test_background_finished_and_no_install(self):
        token=jobs.job(**self.args)["plan_sha256"]
        row=self.start()
        self.popen.assert_called_once()
        self.assertEqual(self.popen.call_args.args[0][-2:],["--worker",row["job_id"]])
        self.assertTrue(row["active"])
        self.assertFalse(jobs.job(**self.args)["can_apply"])
        with self.assertRaises(ValueError):
            jobs.job(**self.args,apply=True,expected_sha256=token)
        self.net.return_value=Reply(self.data)
        self.assertEqual(jobs._work(row["job_id"]),0)
        current=jobs.job(job_id=row["job_id"])
        self.assertTrue(current["successful"])
        self.assertFalse(current["active"])
        self.assertEqual(current["bytes_completed"],len(self.data))
        self.assertEqual(self.file.read_bytes(),self.data)
        self.assertFalse((self.ide/"repo").exists())
        self.assertTrue(self.start()["unchanged"])
        self.popen.assert_called_once()
        with self.assertRaises(ValueError):jobs._work(row["job_id"])

    def test_http_range_verified_and_reused(self):
        offset=self.partial()
        nextjob=self.start()
        self.net.return_value=Reply(self.data[offset:],206,f"bytes {offset}-{len(self.data)-1}/{len(self.data)}")
        self.assertEqual(jobs._work(nextjob["job_id"]),0)
        self.assertEqual(self.net.call_args.args[0].get_header("Range"),f"bytes={offset}-")
        self.assertEqual(self.file.read_bytes(),self.data)
        self.assertEqual(jobs.status()["resumed_bytes"],offset)

    def test_retries_timeout_then_short_body_with_checked_range(self):
        task=self.start()
        cut=301
        self.net.side_effect=[TimeoutError(),Reply(self.data[:cut]),
                              Reply(self.data[cut:],206,f"bytes {cut}-{len(self.data)-1}/{len(self.data)}")]
        with patch.object(sdk.time,"sleep"):
            self.assertEqual(jobs._work(task["job_id"]),0)
        self.assertEqual(self.net.call_count,3)
        self.assertEqual(jobs.status()["attempt"],3)
        self.assertEqual(jobs.status()["resumed_bytes"],cut)
        self.assertEqual(self.net.call_args.args[0].get_header("Range"),f"bytes={cut}-")
        self.assertEqual(self.file.read_bytes(),self.data)

    def test_retry_is_bounded_and_stops_on_wrong_hash_or_http_404(self):
        for response,attempts in [(ConnectionResetError(),3),
                                  (urllib.error.HTTPError("https://example.invalid",404,"absent",{},None),1),
                                  (Reply(b"X"*len(self.data)),1)]:
            task=self.start()
            self.net.reset_mock()
            self.net.side_effect=[response]*3
            with patch.object(sdk.time,"sleep"):
                self.assertEqual(jobs._work(task["job_id"]),1)
            self.assertEqual(self.net.call_count,attempts)
            self.assertEqual(jobs.status()["attempt"],attempts)
            self.assertEqual(jobs.status()["stage"],"failed")
            self.assertFalse(self.file.exists())

    def test_cancel_during_backoff_sends_no_further_requests(self):
        task=self.start()
        self.net.side_effect=TimeoutError()
        def cancel(delay):
            self.assertEqual(jobs.status()["stage"],"retrying")
            q=dict(action="cancel",job_id=task["job_id"])
            jobs.job(**q,apply=True,expected_sha256=jobs.job(**q)["plan_sha256"])
        # Status checks the same lock for a bounded interval. Patch only the transfer wait.
        from types import SimpleNamespace
        clock=SimpleNamespace(sleep=cancel,monotonic=sdk.time.monotonic)
        with patch.object(sdk,"time",clock):
            self.assertEqual(jobs._work(task["job_id"]),1)
        self.net.assert_called_once()
        self.assertEqual(jobs.status()["stage"],"cancelled")

    def test_foreground_cache_never_retries(self):
        options=dict(self.args,action="cache")
        plan=env.environment(**options)
        self.net.side_effect=TimeoutError()
        with self.assertRaises(RuntimeError):
            env.environment(**options,apply=True,expected_sha256=plan["plan_sha256"])
        self.net.assert_called_once()
        self.assertEqual(jobs.status()["max_attempts"],1)

    def test_ignored_range_and_416_restart_from_zero(self):
        self.partial()
        task=self.start()
        self.net.return_value=Reply(self.data[:400])
        with patch.object(sdk,"MAX_CACHE_ATTEMPTS",1):
            self.assertEqual(jobs._work(task["job_id"]),1)
        task=self.start()
        self.net.side_effect=[urllib.error.HTTPError("https://example.invalid",416,"range",{},None),Reply(self.data)]
        self.assertEqual(jobs._work(task["job_id"]),0)
        self.assertEqual(self.file.read_bytes(),self.data)
        self.assertIsNone(self.net.call_args.args[0].get_header("Range"))

    def test_reject_wrong_range_wrong_hash_and_stale_request(self):
        off=self.partial()
        row=self.start()
        self.net.return_value=Reply(self.data[off:],206,"bytes 0-24/25")
        self.assertEqual(jobs._work(row["job_id"]),1)
        self.assertFalse(self.file.exists())
        row=self.start()
        self.net.return_value=Reply(b"x"*len(self.data))
        self.assertEqual(jobs._work(row["job_id"]),1)
        self.assertIn("SHA-256",jobs.status()["reason"])
        self.assertFalse(self.file.exists())
        row=self.start()
        self.file.write_bytes(b"unrelated")
        requests=self.net.call_count
        self.assertEqual(jobs._work(row["job_id"]),1)
        self.assertEqual(self.net.call_count,requests)
        self.assertEqual(self.file.read_bytes(),b"unrelated")

    def test_cancel_requires_own_preview(self):
        first=self.start()
        jid=first["job_id"]
        for bad in ("", "../other", "a"*45):
            with self.assertRaises(ValueError):jobs.job("cancel",job_id=bad)
        preview=jobs.job("cancel",job_id=jid)
        self.assertFalse(preview["cancel_requested"])
        with self.assertRaises(ValueError):jobs.job("cancel",job_id=jid,apply=True,expected_sha256="0"*64)
        confirm=jobs.job("cancel",job_id=jid,apply=True,expected_sha256=preview["plan_sha256"])
        self.assertTrue(confirm["cancel_requested"])
        self.assertEqual(jobs._work(jid),1)
        self.assertEqual(jobs.job()["stage"],"cancelled")
        self.net.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_process_lost_and_foreground_lock(self):
        first=self.start()
        with patch.object(jobs.time,"time",return_value=jobs.time.time()+100):
            self.assertEqual(jobs.status()["stage"],"interrupted")
            second=self.start()
        with self.assertRaises(ValueError):jobs._work(first["job_id"])
        self.assertNotEqual(first["job_id"],second["job_id"])
        with jobs._gate() as locked:
            self.assertTrue(locked)
            self.assertFalse(jobs.job(**self.args)["can_apply"])
            with self.assertRaises(ValueError):
                jobs.job(**self.args,apply=True,expected_sha256="0"*64)
        self.net.assert_not_called()

    def test_foreground_cache_progress_and_readonly_status(self):
        self.net.return_value=Reply(self.data)
        options=dict(self.args,action="cache")
        plan=env.environment(**options)
        output=env.environment(**options,apply=True,expected_sha256=plan["plan_sha256"])
        self.assertEqual(output["job_id"],jobs.status()["job_id"])
        self.assertFalse(jobs.status()["background"])
        self.assertTrue(jobs.status()["successful"])
        with self.assertRaises(ValueError):jobs.job("cancel",job_id=output["job_id"])
        with self.assertRaises(ValueError):jobs.job(apply=True)
        self.assertFalse((self.ide/"repo").exists())


if __name__=="__main__":
    unittest.main()
