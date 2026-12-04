import unittest,random
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone
from unittest.mock import patch
from hermes_initiative.core import Store,Daily,Activity,Policy
from hermes_initiative.native_links import Links
from hermes_initiative.native_results import record_completed,totals
from hermes_initiative.native_usage import Usage

class ResultTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Store(Path(tmp.name)/"inference.db")
        self.links=Links(self.s.path)
        day=datetime(2026,12,4,tzinfo=timezone.utc)
        self.due=self.s.ensure_day("j",day,Daily(540,541,1,1,1),random.Random(0))[0]
        now=datetime.fromtimestamp(self.due,timezone.utc)
        self.s.gate("j",now,Activity("rev"),Policy(),random.Random(0),run_timeout=300)
        link=self.links.reserve("lane","j",self.due,"rev")
        self.run=link.run
        self.links.begin_registration(self.run)
        self.links.bind_job(self.run,"j-native")
        self.links.begin_submission(self.run)
        row={"id":"e","job_id":"j-native","status":"completed","delivery_outcome":"suppressed"}
        self.links.observe(self.run,list_attempts=lambda j:[row],read_execution=lambda e:row)
        p=patch.object(self.links,"observe",return_value="completed_local")
        p.start()
        self.addCleanup(p.stop)
    def record(self,value):
        return record_completed(self.links,self.run,"unused",usage_reader=lambda *a:value,finalize_occurrence=True)
    def test_idempotent_finalize(self):
        u=Usage("session",100,20,10,0,1)
        self.assertTrue(self.record(u))
        self.assertTrue(self.record(u))
        self.assertEqual(totals(self.s.path)["input_tokens"],100)
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"completed_local")
    def test_unknown_usage_backfill(self):
        self.record(None)
        self.assertIsNone(totals(self.s.path)["input_tokens"])
        self.record(Usage("session",100,20,0,0,1))
        self.record(None)
        self.assertEqual(totals(self.s.path)["usage_known"],1)
        self.assertEqual(totals(self.s.path)["input_tokens"],100)
    def test_invalid_occurrence_rolls_back(self):
        with self.s.tx() as db:
            db.execute("UPDATE occurrences SET status='skipped'")
        with self.assertRaises(ValueError):
            self.record(Usage("session",100,20,0,0,1))
        self.assertEqual(totals(self.s.path)["completed"],0)
