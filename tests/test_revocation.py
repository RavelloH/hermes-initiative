import unittest,random
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone
from hermes_initiative.core import Store,Daily,Activity,Policy
from hermes_initiative.native_links import Links
from hermes_initiative.revocation import revoke_pending

class RevocationTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        root=self.home/"plugin-data"/"test"
        root.mkdir(parents=True)
        self.st=Store(root/"inference.db")
        self.links=Links(self.st.path)
        self.jobs={}
        self.paused=[]
        self.now=datetime(2026,12,4,9,tzinfo=timezone.utc)
    def create(self,name,consumed=False):
        due=self.st.ensure_day(name,self.now,Daily(540,541,1,1,1),random.Random(0))[0]
        self.st.gate(name,self.now,Activity("rev"),Policy(),random.Random(0),run_timeout=300)
        l=self.links.reserve("lane",name,due,"rev")
        self.links.begin_registration(l.run)
        self.links.bind_job(l.run,name)
        self.links.begin_submission(l.run)
        self.jobs[name]={"id":name,"name":l.name,"monitor_script":"initiative-guard-"+l.run+".py","deliver":"local","failure_deliver":"local","enabled":True}
        if consumed:
            with self.st.tx() as db:
                db.execute("CREATE TABLE IF NOT EXISTS execution_permits(run TEXT PRIMARY KEY,consumed_at REAL NOT NULL)")
                db.execute("INSERT INTO execution_permits VALUES (?,?)",(l.run,self.now.timestamp()))
        return l
    def pause(self,jid,reason):
        self.paused.append(jid)
        self.jobs[jid]["enabled"]=False
        return self.jobs[jid]
    def stop(self):
        return revoke_pending(self.home,"test",get_job=self.jobs.get,pause_job=self.pause)
    def test_pending_vs_consumed(self):
        self.create("pending")
        self.create("running",consumed=True)
        self.assertEqual(self.stop(),{"revoked":1,"paused":1,"unverified":0})
        self.assertEqual(self.paused,["pending"])
        with self.st.tx() as db:
            self.assertEqual(dict(db.execute("SELECT job,status FROM occurrences")),{"pending":"cancelled","running":"claimed"})
        self.assertEqual(self.stop(),{"revoked":0,"paused":0,"unverified":0})
    def test_wrong_identity_fenced_but_not_paused(self):
        self.create("pending")
        self.jobs["pending"]["name"]="unrelated"
        self.assertEqual(self.stop(),{"revoked":1,"paused":0,"unverified":1})
        self.assertFalse(self.paused)
    def test_failed_pause_retried_without_rearming(self):
        self.create("pending")
        def bad(*a,**kw):raise OSError("unavailable")
        self.assertEqual(revoke_pending(self.home,"test",get_job=self.jobs.get,pause_job=bad)["unverified"],1)
        self.assertEqual(self.stop(),{"revoked":0,"paused":1,"unverified":0})
