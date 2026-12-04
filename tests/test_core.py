import random, unittest
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from hermes_initiative.core import *

class CoreTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"test.db"
        self.s=Store(self.path)
        self.day=datetime(2026,12,4,tzinfo=timezone.utc)
        self.plan=self.s.ensure_day("j",self.day,Daily(),random.Random(4))
        self.due=datetime.fromtimestamp(self.plan[0],timezone.utc)
    def test_sampling(self):
        rule=Daily()
        for seed in range(1000):
            times=rule.sample(random.Random(seed))
            self.assertTrue(rule.low<=len(times)<=rule.high)
            self.assertTrue(all(rule.start<=t<rule.end for t in times))
            self.assertTrue(all(b-a>=rule.gap for a,b in zip(times,times[1:])))
    def test_invalid(self):
        with self.assertRaises(ValueError): Daily(start=0,end=3,low=2,high=2,gap=3)
    def test_restart(self):
        self.assertEqual(self.plan,Store(self.path).ensure_day("j",self.day,Daily(),random.Random(99)))
    def test_not_due(self):
        self.assertFalse(self.s.gate("j",self.day,Activity("1"),Policy(),random.Random(1))["wakeAgent"])
    def test_claim(self):
        def claim(i): return self.s.gate("j",self.due,Activity("1"),Policy(),random.Random(i))["wakeAgent"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(claim,range(8))),1)
        self.assertFalse(Store(self.path).gate("j",self.due,Activity("1"),Policy(),random.Random(1))["wakeAgent"])
    def test_cooldown(self):
        a=Activity("1",last_chat=self.due-timedelta(minutes=1))
        self.assertEqual(self.s.gate("j",self.due,a,Policy(),random.Random(0))["reason"],"cooldown")
    def test_unanswered(self):
        self.assertEqual(self.s.gate("j",self.due,Activity("1",unanswered=3),Policy(),random.Random(0))["reason"],"unanswered")
    def test_expiry(self):
        self.assertFalse(self.s.gate("j",self.due+timedelta(seconds=61),Activity("1"),Policy(),random.Random(0),grace=60)["wakeAgent"])
    def test_projection(self):
        msgs=[Message("user","hello","s",True),Message("assistant","x"*500000,"s",False,"tool_call"),Message("user","private","other",True),Message("assistant","secret","s",True,"reasoning"),Message("assistant","hi","s",True,"delivered_proactive")]
        self.assertEqual(project(msgs,"s"),[{"role":"user","text":"hello"},{"role":"assistant","text":"hi"}])
    def test_projection_bound(self):
        result=project([Message("user","Chinese"*50000,"s",True)],"s",max_bytes=100)
        self.assertLessEqual(len(result[0]["text"].encode("utf-8")),100)
    def test_stale_silent(self):
        a=Activity("1")
        self.assertEqual(delivery_decision(a,Activity("2"),"hi",self.due,Policy()),"stale")
        self.assertEqual(delivery_decision(a,a,"[SILENT]",self.due,Policy()),"silent")
        self.assertEqual(delivery_decision(a,a,"hi",self.due,Policy()),"ready")
    def test_terminal(self):
        self.s.gate("j",self.due,Activity("1"),Policy(),random.Random(1))
        self.s.finish("j",self.plan[0],"unknown")
        with self.assertRaises(ValueError): self.s.finish("j",self.plan[0],"delivered")
