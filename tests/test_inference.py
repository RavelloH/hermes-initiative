import random,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from hermes_initiative.core import Daily,Store,Activity,Policy,Message
from hermes_initiative.inference import inference_tick

class InferenceTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(Path(tmp.name)/"inference.db")
        self.now=datetime(2026,12,4,9,0,tzinfo=timezone.utc)
        self.plan=self.store.ensure_day("j",self.now,Daily(540,600,1,1,1),random.Random(0))
        self.now=datetime.fromtimestamp(self.plan[0],timezone.utc)
        self.act=Activity("r1")
        self.snapshot=SimpleNamespace(revision="r1",messages=(Message("user","hi","s",True),Message("tool","x"*500000,"s",False,"tool_result")))
        self.calls=[]
    def runner(self,claim,history):
        self.calls.append((claim,history))
        return "Hello."
    def tick(self,**overrides):
        kw=dict(clock=lambda:self.now,read_activity=lambda:self.act,read_snapshot=lambda:self.snapshot,run=self.runner)
        kw.update(overrides)
        return inference_tick(self.store,"j",self.plan,Policy(),random.Random(0),"s",**kw)
    def test_idle_does_not_read(self):
        self.now-=timedelta(minutes=1)
        def forbidden(): raise AssertionError("unexpected read")
        self.assertEqual(self.tick(read_activity=forbidden).status,"not_due")
        self.assertFalse(self.calls)
    def test_due_once(self):
        res=self.tick()
        self.assertEqual(res.status,"generated")
        self.assertEqual(res.response_bytes,6)
        self.assertIsNone(res.input_tokens)
        self.assertEqual(self.calls[0][1],({"role":"user","text":"hi"},))
        self.assertEqual(self.tick().status,"not_due")
        self.assertEqual(len(self.calls),1)
    def test_busy(self):
        self.act=Activity("r1",busy=True)
        self.assertEqual(self.tick().status,"busy")
        self.assertFalse(self.calls)
    def test_stale_snapshot(self):
        self.snapshot.revision="changed"
        self.assertEqual(self.tick().status,"stale")
        self.assertFalse(self.calls)
    def test_stale_after_inference(self):
        def run(*args):
            self.act=Activity("r2")
            return self.runner(*args)
        self.assertEqual(self.tick(run=run).status,"stale")
        self.assertEqual(len(self.calls),1)
    def test_expired_after_inference(self):
        def run(*args):
            self.now+=timedelta(minutes=6)
            return self.runner(*args)
        self.assertEqual(self.tick(run=run).status,"stale")
    def test_silent(self):
        self.assertEqual(self.tick(run=lambda *a:"[SILENT]").status,"silent")
    def test_uncertain_not_retried(self):
        def broken(*args):
            self.calls.append(args)
            raise TimeoutError()
        self.assertEqual(self.tick(run=broken).status,"unknown")
        self.assertEqual(self.tick().status,"not_due")
        self.assertEqual(len(self.calls),1)
    def test_unavailable(self):
        def broken():raise OSError("unavailable")
        self.assertEqual(self.tick(read_activity=broken).status,"activity_unavailable")
        self.assertFalse(self.calls)

    def test_metadata_atomic_and_no_body(self):
        self.assertEqual(self.tick().status,"generated")
        with self.store.tx() as db:
            row=db.execute("SELECT status,elapsed_ms,response_bytes,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens FROM inference_runs").fetchone()
            self.assertEqual(row[0],"generated")
            self.assertGreaterEqual(row[1],0)
            self.assertEqual(row[2:],(6,None,None,None,None))
            self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"generated")
        self.assertEqual(self.tick().status,"not_due")
        with self.store.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM inference_runs").fetchone()[0],1)

    def test_launch_window_independent_of_inference_timeout(self):
        def run(*args):
            self.now+=timedelta(minutes=2)
            return self.runner(*args)
        self.assertEqual(self.tick(run=run).status,"generated")
    def test_idle_sweep_does_not_retry_expired_claim(self):
        claim=self.store.gate("j",self.now,self.act,Policy(),random.Random(1),grace=59,run_timeout=120)
        self.assertTrue(claim["wakeAgent"])
        self.now+=timedelta(minutes=3)
        self.assertEqual(self.tick().status,"not_due")
        with self.store.tx() as db:
            self.assertEqual(db.execute("SELECT status,reason FROM occurrences").fetchone(),("unknown","claim_expired"))
        self.assertFalse(self.calls)
