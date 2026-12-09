import random
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import MagicMock,patch
from hermes_initiative.budget import timeouts
from hermes_initiative.budget_hook import make_hook,install
from hermes_initiative.shadow import settings
from hermes_initiative.management import fingerprint
from hermes_initiative.core import Store,Daily,Activity,Policy
from hermes_initiative.dispatch import dispatch
from hermes_initiative.native_probe import register_dry_run


class BudgetTests(unittest.TestCase):
    def test_defaults_and_limits(self):
        self.assertEqual(timeouts({}),(720,540))
        for raw,expected in [({"run_timeout_seconds":60},(60,45)),({"run_timeout_seconds":3600},(3600,540)),({"run_timeout_seconds":60,"soft_timeout_seconds":30},(60,30)),({"run_timeout_seconds":3600,"soft_timeout_seconds":3599},(3600,3599))]:
            self.assertEqual(timeouts(raw),expected)
            settings(raw)
        for raw in ({"run_timeout_seconds":True},{"run_timeout_seconds":59},{"run_timeout_seconds":3601},{"run_timeout_seconds":720.0},{"soft_timeout_seconds":29},{"soft_timeout_seconds":720},{"soft_timeout_seconds":False},{"soft_timeout_seconds":None}):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                settings(raw)

    def test_security_fingerprint(self):
        for raw in ({"run_timeout_seconds":900},{"soft_timeout_seconds":450},{"toolset_mode":"denylist"},{"disabled_toolsets":["terminal"]}):
            self.assertNotEqual(fingerprint({}),fingerprint(raw))

    def test_dispatch_anchors(self):
        with TemporaryDirectory() as temp:
            s=Store(Path(temp)/"test.db")
            tz=timezone(timedelta(hours=8))
            day=datetime(2026,12,4,tzinfo=tz)
            due=s.ensure_day("j",day,Daily(540,541,1,1,1),random.Random(1))[0]
            now=datetime.fromtimestamp(due,tz)
            calls=[]
            outcome=dispatch(s,"j",now,Activity("v"),Policy(),random.Random(2),"s",lambda:[],calls.append,run_timeout=720,soft_timeout=540)
            self.assertEqual(outcome["status"],"submitted")
            req=calls[0]
            self.assertEqual(req.deadline,due+720)
            self.assertEqual(req.interaction["local_time"],now.isoformat())
            self.assertEqual(req.interaction["soft_deadline"],(now+timedelta(seconds=540)).isoformat())
            self.assertEqual(req.interaction["deadline"],(now+timedelta(seconds=720)).isoformat())
            with patch("cron.jobs.list_jobs",return_value=[]),patch("cron.jobs.create_job",side_effect=lambda **kw:kw):
                prompt=register_dry_run(req,now=now)["prompt"]
            self.assertIn(req.interaction["deadline"],prompt)
            self.assertIn(req.interaction["soft_deadline"],prompt)
            self.assertIn("stale and discarded",prompt)


class HookTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"inference.db"
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("CREATE TABLE occurrences(job TEXT,due INTEGER,deadline INTEGER)")
            db.execute("CREATE TABLE native_links(name TEXT,job TEXT,due INTEGER,job_id TEXT,execution_id TEXT)")
            db.execute("INSERT INTO occurrences VALUES ('job',1000,1720)")
            db.execute("INSERT INTO native_links VALUES ('initiative-fixture','job',1000,'native',NULL)")
        self.info=NS(job_name="initiative-fixture",job_id="native",execution_id="execution",started_at=datetime.fromtimestamp(1000,timezone.utc).isoformat())
        self.ctx=MagicMock()
        self.ctx.state.data_dir=self.root
        self.ctx.current_cron_execution.return_value=self.info
        self.now=1000
        self.hook=make_hook(self.ctx,clock=lambda:self.now,config_reader=lambda _:{})

    def test_registration(self):
        install(self.ctx)
        self.assertEqual(self.ctx.register_hook.call_args.args[0],"transform_tool_result")
        callback=self.ctx.register_hook.call_args.args[1]
        self.ctx.current_cron_execution.return_value=None
        self.assertIsNone(callback(result="ok"))
        self.assertIsNone(callback(result={"image":"fixture"}))

    def test_scope_and_identity(self):
        self.now=1650
        self.ctx.current_cron_execution.return_value=None
        self.assertEqual(self.hook(result="ok"),"ok")
        self.ctx.current_cron_execution.return_value=NS(job_name="ordinary",execution_id="execution")
        self.assertEqual(self.hook(result="ok"),"ok")
        self.ctx.current_cron_execution.return_value=NS(job_name="initiative-fixture",job_id="wrong",execution_id="execution")
        self.assertEqual(self.hook(result="ok"),"ok")

    def test_tiers_once_and_multimodal(self):
        self.now=1539
        self.assertEqual(self.hook(result="ok"),"ok")
        self.now=1540
        value={"image":"fixture"}
        self.assertIs(self.hook(result=value),value)
        self.assertIn("Initiative 时间提醒",self.hook(result="ok"))
        self.assertEqual(self.hook(result="ok"),"ok")
        self.now=1630
        self.assertIn("Initiative 紧急收尾提醒",self.hook(result="ok"))
        self.assertEqual(self.hook(result="ok"),"ok")

    def test_fail_open_missing_or_invalid_db(self):
        self.now=1650
        self.path.unlink()
        self.assertEqual(self.hook(result="ok"),"ok")
        self.assertFalse(self.path.exists())
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("CREATE TABLE native_links(name TEXT)")
        self.assertEqual(self.hook(result="ok"),"ok")

    def test_parallel_once(self):
        from concurrent.futures import ThreadPoolExecutor
        self.now=1540
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:self.hook(result="ok"),range(32)))
        self.assertEqual(sum("Initiative 时间提醒" in item for item in results),1)
