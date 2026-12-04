import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS
from hermes_initiative.native_links import Links
from hermes_initiative.native_usage import select_usage

class LinkTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path=Path(t.name)/"runs.db"
        self.links=Links(self.path)
        self.run=self.links.reserve("lane","j",100,"rev").run
    def setup_submission(self):
        self.assertTrue(self.links.begin_registration(self.run))
        self.assertTrue(self.links.bind_job(self.run,"native"))
        self.assertTrue(self.links.begin_submission(self.run))
    def row(self,**kwargs):
        return dict({"id":"e","job_id":"native","status":"completed","delivery_outcome":"suppressed"},**kwargs)
    def test_restart_no_second_registration(self):
        self.assertTrue(self.links.begin_registration(self.run))
        reopened=Links(self.path)
        self.assertFalse(reopened.begin_registration(self.run))
        self.assertEqual(reopened.observe(self.run),"unverified")
    def test_atomic_submission(self):
        self.links.begin_registration(self.run)
        self.links.bind_job(self.run,"native")
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _:Links(self.path).begin_submission(self.run),range(8)))
        self.assertEqual(sum(results),1)
    def test_recovery(self):
        self.setup_submission()
        reopened=Links(self.path)
        self.assertFalse(reopened.begin_submission(self.run))
        self.assertEqual(reopened.observe(self.run,list_attempts=lambda j:[self.row()],read_execution=lambda e:self.row()),"completed_local")
        self.assertEqual(reopened.get(self.run).execution_id,"e")
        self.assertEqual(reopened.observe(self.run,list_attempts=lambda j:[self.row(id="other")],read_execution=lambda e:self.row(id="other")),"identity_mismatch")
    def test_ambiguous(self):
        self.setup_submission()
        self.assertEqual(self.links.observe(self.run,list_attempts=lambda j:[self.row(),self.row(id="other")]),"ambiguous")
        self.assertIsNone(self.links.get(self.run).execution_id)
    def test_no_attempt(self):
        self.setup_submission()
        self.assertEqual(self.links.observe(self.run,list_attempts=lambda j:[]),"unverified")
        self.assertFalse(self.links.begin_submission(self.run))
    def test_reservation_conflict(self):
        with self.assertRaises(ValueError):self.links.reserve("lane","j",100,"new")
    def test_scope_isolation(self):
        self.assertNotEqual(self.links.reserve("other","j",100,"rev").run,self.run)

class UsageTests(unittest.TestCase):
    def row(self,**kwargs):
        s=NS(session_id="s",source="cron",ended_at=1,input_tokens=100,output_tokens=20,cache_read_tokens=10,cache_write_tokens=0,api_call_count=1)
        for k,v in kwargs.items():setattr(s,k,v)
        return NS(cron_job_id="j",cron_execution_id="e",entry=NS(session=s,lineage_ids=()))
    def test_exact(self):
        self.assertEqual(select_usage([self.row()],"j","e").cache_read_tokens,10)
        self.assertIsNone(select_usage([self.row()],"j","other"))
    def test_ambiguous(self):
        self.assertIsNone(select_usage([self.row(),self.row()],"j","e"))
    def test_main_or_unfinished(self):
        for kw in ({"source":"telegram"},{"ended_at":None},{"api_call_count":0}):
            self.assertIsNone(select_usage([self.row(**kw)],"j","e"))
    def test_lineage(self):
        r=self.row()
        r.entry.lineage_ids=("s","t")
        self.assertIsNone(select_usage([r],"j","e"))
