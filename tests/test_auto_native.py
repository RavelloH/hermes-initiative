import unittest
from datetime import datetime,timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from hermes_initiative.native_links import Links
from hermes_initiative.dispatch import Submission
from hermes_initiative.auto_native import arm_once

class AutoNativeTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.links=Links(Path(t.name)/"links.db")
        self.now=datetime(2026,12,4,10,tzinfo=timezone.utc)
        stamp=int(self.now.timestamp())
        self.req=Submission("ignored","j",stamp,stamp+300,"rev","lane",())
        self.calls=[]
    def register(self,r,now):
        self.calls.append("register")
        return dict(id="native",name=r.name,state="paused",enabled=False,deliver="local",
                    failure_deliver="local",attach_to_session=False,wrap_response=False,enabled_toolsets=[])
    def activate(self,j,at):
        self.calls.append("activate")
        return dict(id=j,enabled=True)
    def arm(self,**kwargs):
        opts=dict(clock=lambda:self.now,register=self.register,activate=self.activate)
        opts.update(kwargs)
        return arm_once(self.links,self.req,**opts)
    def test_armed_once(self):
        result=self.arm()
        self.assertEqual(result.job_id,"native")
        self.assertEqual(self.links.get(result.run).phase,"submitting")
        self.assertIsNone(self.arm())
        self.assertEqual(self.calls,["register","activate"])
    def test_ambiguous_registration(self):
        def broken(*a,**kw):raise TimeoutError()
        with self.assertRaises(TimeoutError):self.arm(register=broken)
        self.assertIsNone(self.arm())
        self.assertEqual(self.calls,[])
    def test_ambiguous_activation(self):
        def broken(*a):raise TimeoutError()
        with self.assertRaises(TimeoutError):self.arm(activate=broken)
        self.assertIsNone(self.arm())
        self.assertEqual(self.calls,["register"])
    def test_unsafe_job(self):
        def unsafe(*a,**kw):
            return dict(self.register(*a,**kw),deliver="origin")
        with self.assertRaises(RuntimeError):self.arm(register=unsafe)
        self.assertEqual(self.calls,["register"])
    def test_expired(self):
        from datetime import timedelta
        with self.assertRaises(ValueError):self.arm(clock=lambda:self.now+timedelta(minutes=5))
        self.assertEqual(self.calls,[])
