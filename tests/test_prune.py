import unittest,random
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone
from hermes_initiative.core import Store,Daily,Activity,Policy
from hermes_initiative.native_links import Links
from hermes_initiative.prune import prune

class PruneTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.root=self.home/"plugin-data"/"fixture"
        self.root.mkdir(parents=True)
        self.store=Store(self.root/"inference.db")
        self.links=Links(self.store.path)
        self.now=datetime(2026,12,4,tzinfo=timezone.utc)
        self.jobs={}
        self.removed=[]
    def seed(self,name,status="completed_local",days=10):
        from datetime import timedelta
        day=self.now-timedelta(days=days)
        due=self.store.ensure_day(name,day,Daily(540,541,1,1,1),random.Random(0))[0]
        self.store.gate(name,datetime.fromtimestamp(due,timezone.utc),Activity("rev"),Policy(),random.Random(0),run_timeout=300)
        l=self.links.reserve("lane",name,due,"rev")
        self.links.begin_registration(l.run)
        self.links.bind_job(l.run,name)
        self.links.begin_submission(l.run)
        row={"id":"e-"+name,"job_id":name,"status":"completed","delivery_outcome":"suppressed"}
        self.links.observe(l.run,list_attempts=lambda _: [row],read_execution=lambda _:row)
        with self.store.tx() as db:
            db.execute("UPDATE occurrences SET status=? WHERE job=?",(status,name))
        self.jobs[name]={"id":name,"name":l.name,"enabled":False,"monitor_script":"initiative-guard-"+l.run+".py","deliver":"local","failure_deliver":"local","attach_to_session":False,"enabled_toolsets":[]}
    def remove(self,jid):
        self.removed.append(jid)
        self.jobs.pop(jid)
        return True
    def clean(self,observe=lambda *args:"completed_local"):
        return prune(self.home,"fixture",now=self.now.timestamp(),get_job=self.jobs.get,remove_job=self.remove,observe=observe)
    def test_only_confirmed_old_disabled(self):
        self.seed("old")
        self.seed("recent",days=1)
        self.seed("unknown",status="unknown")
        self.seed("enabled");self.jobs["enabled"]["enabled"]=True
        self.seed("other");self.jobs["other"]["name"]="unrelated"
        self.assertEqual(self.clean(),{"removed":1,"retained":2,"missing":0})
        self.assertEqual(self.removed,["old"])
        with self.store.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM occurrences").fetchone()[0],5)
    def test_ambiguous_not_removed(self):
        self.seed("old")
        self.assertEqual(self.clean(lambda *args:"ambiguous")["retained"],1)
        self.assertEqual(self.removed,[])
    def test_armed_refused(self):
        self.seed("old")
        (self.root/"inference-enabled").touch()
        with self.assertRaises(ValueError):self.clean()
        self.assertEqual(self.removed,[])
