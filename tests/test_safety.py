import random, unittest
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from hermes_initiative.core import *
from hermes_initiative.outbox import Outbox

class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        self.s=Store(self.path)
        self.o=Outbox(self.path)
        self.day=datetime(2026,12,4,tzinfo=timezone.utc)
    def test_quiet_boundary(self):
        plan=self.s.ensure_day("j",self.day,Daily(540,541,1,1,1),random.Random(1))
        at=datetime.fromtimestamp(plan[0],timezone.utc)
        self.assertFalse(self.s.gate("j",at+timedelta(minutes=1),Activity("1"),Policy(),random.Random(1))["wakeAgent"])
    def test_expired_delivery(self):
        a=Activity("1")
        self.assertEqual(delivery_decision(a,a,"hi",self.day,Policy(),deadline=int(self.day.timestamp())-1),"stale")
    def test_active_claim_blocks_second(self):
        plan=self.s.ensure_day("j",self.day,Daily(540,542,2,2,1),random.Random(1))
        for i,t in enumerate(plan):
            g=self.s.gate("j",datetime.fromtimestamp(t,timezone.utc),Activity("1"),Policy(),random.Random(1))
            self.assertEqual(g["wakeAgent"],i==0)
    def test_negative_activity(self):
        self.assertEqual(Policy().blocked(Activity("1",unanswered=-1),self.day),"invalid_activity")
    def test_prepare_idempotency(self):
        self.assertTrue(self.o.prepare("r","s","v","hi",100))
        self.assertFalse(self.o.prepare("r","s","v","hi",100))
        with self.assertRaises(ValueError): self.o.prepare("r","other","v","hi",100)
    def test_single_send(self):
        self.o.prepare("r","s","v","hi",100)
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes=list(pool.map(lambda _: Outbox(self.path).begin_send("r","s","v",50),range(8)))
        self.assertEqual(outcomes.count("hi"),1)
    def test_unknown_never_resends(self):
        self.o.prepare("r","s","v","hi",100)
        self.assertEqual(self.o.begin_send("r","s","v",50),"hi")
        self.o.uncertain("r")
        self.assertIsNone(Outbox(self.path).begin_send("r","s","v",51))
        self.assertEqual(self.o.pending_mirror("s"),[])
    def test_restart_after_send_claim(self):
        self.o.prepare("r","s","v","hi",100)
        self.o.begin_send("r","s","v",50)
        self.assertIsNone(Outbox(self.path).begin_send("r","s","v",51))
    def test_mirror_recovery(self):
        self.o.prepare("r","s","v","hi",100)
        self.o.begin_send("r","s","v",50)
        self.o.confirm("r","receipt")
        self.o.confirm("r","receipt")
        reopened=Outbox(self.path)
        self.assertEqual(reopened.pending_mirror("s"),[("r","hi","receipt")])
        self.assertEqual(reopened.pending_mirror("other"),[])
        reopened.mark_mirrored("r","receipt")
        reopened.mark_mirrored("r","receipt")
        self.assertEqual(reopened.pending_mirror("s"),[])
        self.assertIsNone(reopened.begin_send("r","s","v",51))
    def test_stale(self):
        self.o.prepare("r","s","v","hi",100)
        self.assertIsNone(self.o.begin_send("r","s","new",50))
        self.assertIsNone(self.o.begin_send("r","s","v",51))
    def test_scope(self):
        self.o.prepare("r","s","v","hi",100)
        self.assertIsNone(self.o.begin_send("r","other","v",50))
    def test_expired_outbox(self):
        self.o.prepare("r","s","v","hi",100)
        self.assertIsNone(self.o.begin_send("r","s","v",101))
    def test_unconfirmed_not_mirrored(self):
        self.o.prepare("r","s","v","hi",100)
        with self.assertRaises(ValueError): self.o.mark_mirrored("r","receipt")
