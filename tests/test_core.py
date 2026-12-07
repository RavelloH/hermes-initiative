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
        self.assertEqual(self.s.gate("j",self.due,Activity("1",unanswered=3),Policy(weights=(1,.6,.25,0)),random.Random(0))["reason"],"unanswered")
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

    def test_unanswered_default_is_advisory(self):
        self.assertTrue(self.s.gate("j",self.due,Activity("1",unanswered=100),Policy(),random.Random(1))["wakeAgent"])

    def test_blocked_postpones_without_consuming_opportunity(self):
        rule=Daily()
        original=len(self.plan)
        a=Activity("1",last_chat=self.due)
        result=self.s.gate("j",self.due,a,Policy(),random.Random(0),grace=59,defer_rule=rule)
        self.assertEqual(result["reason"],"deferred")
        self.assertGreaterEqual(result["next_due"],self.due.timestamp()+900)
        plan=Store(self.path).ensure_day("j",self.day,rule,random.Random(99))
        self.assertEqual(len(plan),original)
        self.assertNotIn(self.plan[0],plan)
        self.assertTrue(all(b-a>=rule.gap*60 for a,b in zip(plan,plan[1:])))
        when=datetime.fromtimestamp(result["next_due"],timezone.utc)
        self.assertTrue(self.s.gate("j",when,Activity("1"),Policy(),random.Random(1),grace=59,defer_rule=rule)["wakeAgent"])

    def test_missed_tick_is_rescheduled(self):
        result=self.s.gate("j",self.due+timedelta(minutes=2),Activity("1"),Policy(),random.Random(0),grace=59,defer_rule=Daily())
        self.assertEqual(result["reason"],"deferred")
        self.assertEqual(result["blocked_by"],"missed_tick")

    def test_postpone_repacks_pending_slots(self):
        rule=Daily(540,720,2,2,60)
        day=self.day.replace(hour=9)
        with self.s.tx() as db:
            db.execute("DELETE FROM occurrences")
            db.executemany("INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)",[("j",int((day+timedelta(minutes=m)).timestamp()),int((day+timedelta(minutes=180)).timestamp())) for m in (0,65)])
        result=self.s.gate("j",day,Activity("1",last_chat=day),Policy(),random.Random(1),grace=59,defer_rule=rule)
        # A free slot after the existing one exists here; verify both retained.
        self.assertEqual(result["reason"],"deferred")
        with self.s.tx() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM occurrences WHERE status='scheduled'").fetchone()[0],2)
        # Now force a dense schedule where only moving both slots works.
        with self.s.tx() as db:
            db.execute("DELETE FROM occurrences")
            db.executemany("INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)",[("j",int((day+timedelta(minutes=m)).timestamp()),int((day+timedelta(minutes=120)).timestamp())) for m in (0,60)])
        result=self.s.gate("j",day,Activity("1",last_chat=day),Policy(),random.Random(1),grace=59,defer_rule=rule)
        self.assertEqual(result["next_due"],day.timestamp()+15*60)
        with self.s.tx() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT due FROM occurrences ORDER BY due")],[int(day.timestamp()+15*60),int(day.timestamp()+75*60)])
