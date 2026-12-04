import unittest
from datetime import datetime,timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from hermes_initiative.shadow import Shadow,settings

class ShadowTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p=Path(t.name)/"plugin"
        self.now=datetime(2026,12,4,9,0,tzinfo=timezone.utc)
    def service(self,config):
        return Shadow(self.p,lambda:config,lambda:self.now)
    def test_default_disabled_no_files(self):
        s=self.service({})
        self.assertFalse(s.execute("status")["enabled"])
        self.assertEqual(s.execute("tick")["status"],"disabled")
        self.assertFalse(self.p.exists())
    def test_preview_no_writes(self):
        self.assertTrue(self.service({}).execute("preview")["sample_only"])
        self.assertFalse(self.p.exists())
    def test_tick_persisted_and_no_model(self):
        s=self.service({"enabled":True,"utc_offset_minutes":0,"start":540,"end":541,"low":1,"high":1,"gap":1})
        a=s.execute("tick")
        b=s.execute("tick")
        self.assertEqual(a["status"],"would_run")
        self.assertEqual(b["status"],"not_due")
        self.assertEqual(a["plan"],b["plan"])
        self.assertEqual(a["model_calls"]+a["platform_sends"],0)
        self.assertEqual(s.execute("status")["counts"],{"silent":1})
    def test_invalid_config(self):
        for raw in ({"enabled":"true"},{"low":True},{"utc_offset_minutes":999},{"live":True}):
            with self.assertRaises(ValueError):settings(raw)
    def test_unsupported_action(self):
        with self.assertRaises(ValueError): self.service({}).execute("live")

    def test_bound_activity(self):
        from hermes_initiative.core import Activity
        from datetime import timedelta
        cfg={"enabled":True,"utc_offset_minutes":0,"start":540,"end":541,"low":1,"high":1,"gap":1,
             "binding":{"source":"telegram","chat_id":"1","user_id":"2","session_key":"lane"}}
        calls=[]
        def read(home,binding):
            calls.append(binding)
            return Activity("rev",last_chat=self.now-timedelta(minutes=1))
        s=Shadow(self.p,lambda:cfg,lambda:self.now,activity_reader=read)
        self.assertEqual(s.execute("tick")["status"],"cooldown")
        self.assertEqual(s.execute("status")["decisions"],{"cooldown":1})
        self.assertEqual(len(calls),1)
        def fail(*args):
            raise OSError("store unavailable")
        s.activity_reader=fail
        self.assertEqual(s.execute("tick")["status"],"activity_unavailable")
        self.assertEqual(s.execute("status")["decisions"],{"activity_unavailable":1})
        s.clock=lambda:self.now+timedelta(minutes=2)
        self.assertEqual(s.execute("tick")["status"],"not_due")
        self.assertEqual(s.execute("status")["counts"],{"skipped":1})
    def test_bound_busy(self):
        from hermes_initiative.core import Activity
        cfg={"enabled":True,"utc_offset_minutes":0,"start":540,"end":541,"low":1,"high":1,"gap":1,
             "binding":{"source":"telegram","chat_id":"1","user_id":"2","session_key":"lane"}}
        s=Shadow(self.p,lambda:cfg,lambda:self.now,activity_reader=lambda *a:Activity("rev",busy=True))
        self.assertEqual(s.execute("tick")["status"],"busy")
        self.assertEqual(s.execute("status")["decisions"],{"busy":1})
