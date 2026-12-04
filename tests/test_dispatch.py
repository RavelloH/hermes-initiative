import random, unittest
from datetime import datetime, timezone, timedelta
from tempfile import TemporaryDirectory
from pathlib import Path
from hermes_initiative.core import Daily, Store, Message, Activity, Policy
from hermes_initiative.dispatch import dispatch

class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Store(Path(tmp.name)/"test.db")
        self.day=datetime(2026,12,4,tzinfo=timezone.utc)
        due=self.s.ensure_day("j",self.day,Daily(540,541,1,1,1),random.Random(1))[0]
        self.due=datetime.fromtimestamp(due,timezone.utc)
        self.calls=[]
    def run_gate(self,now,reader=None,submit=None,store=None):
        return dispatch(store or self.s,"j",now,Activity("v"),Policy(),random.Random(2),"s",reader or (lambda: [Message("user","hi","s",True)]),submit or self.calls.append)
    def test_idle_no_read_or_submit(self):
        def forbidden(): raise AssertionError("must not read")
        self.assertEqual(self.run_gate(self.day,forbidden)["status"],"not_due")
        self.assertEqual(self.calls,[])
    def test_due_one_submission(self):
        a=self.run_gate(self.due)
        self.assertEqual(a["status"],"submitted")
        self.assertFalse(a["wakeAgent"])
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0].context,({"role":"user","text":"hi"},))
        self.run_gate(self.due)
        self.assertEqual(len(self.calls),1)
    def test_reader_error(self):
        def fail(): raise RuntimeError("db unavailable")
        self.assertEqual(self.run_gate(self.due,fail)["status"],"context_failed")
        self.assertEqual(self.calls,[])
    def test_submission_unknown_no_retry(self):
        def fail(req):
            self.calls.append(req)
            raise TimeoutError("registration result unknown")
        self.assertEqual(self.run_gate(self.due,submit=fail)["status"],"submission_unknown")
        self.run_gate(self.due)
        self.assertEqual(len(self.calls),1)
    def test_gate_error(self):
        class Broken:
            def gate(self,*a): raise RuntimeError("db unavailable")
        self.assertEqual(self.run_gate(self.due,store=Broken())["status"],"check_failed")
        self.assertEqual(self.calls,[])
