import random,unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime,timezone,timedelta
from hermes_initiative.core import Store,Daily
from hermes_initiative.profile_schedule import ensure_key,read_key,PROFILE_JOB
from hermes_initiative.runtime import job_key
from hermes_initiative.native_history import Binding

class ProfileScheduleTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.store=Store(Path(t.name)/"i.db")
        self.now=datetime(2026,12,7,tzinfo=timezone.utc)
        self.rule=Daily()
        self.a=job_key(timezone.utc,self.rule,Binding("photon","a","a","a"))
        self.b=job_key(timezone.utc,self.rule,Binding("telegram","b","b","b"))
    def test_adopt_old_plan_without_moving_rows(self):
        old=self.store.ensure_day(self.a,self.now,self.rule,random.Random(0))
        self.assertEqual(ensure_key(self.store,self.now),self.a)
        self.assertEqual(read_key(self.store.path,self.now,self.b),self.a)
        self.assertEqual(self.store.ensure_day(ensure_key(self.store,self.now),self.now,self.rule,random.Random(99)),old)
        tomorrow=self.now+timedelta(days=1)
        self.assertEqual(ensure_key(self.store,tomorrow),PROFILE_JOB)
    def test_new_profile_plan_independent_of_route(self):
        self.assertEqual(ensure_key(self.store,self.now),PROFILE_JOB)
        self.store.ensure_day(PROFILE_JOB,self.now,self.rule,random.Random(0))
        self.assertEqual(read_key(self.store.path,self.now,self.a),PROFILE_JOB)
        self.assertEqual(read_key(self.store.path,self.now,self.b),PROFILE_JOB)
    def test_ambiguous_prior_plans_fail_closed(self):
        for k in (self.a,self.b):self.store.ensure_day(k,self.now,self.rule,random.Random(0))
        with self.assertRaises(RuntimeError):ensure_key(self.store,self.now)
        with self.assertRaises(RuntimeError):read_key(self.store.path,self.now,self.a)
