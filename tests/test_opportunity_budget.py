import random,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from hermes_initiative.core import Store,Daily,Activity,Policy,Message
from hermes_initiative.dispatch import dispatch,BeforeSubmission
from hermes_initiative.diagnostics import daily
from hermes_initiative.native_links import Links
from hermes_initiative.native_history import Binding
from hermes_initiative.recent_contacts import read_recent
from hermes_initiative.native_delivery import encode_receipt
from hermes_initiative.native_response import RenderOutcome
from hermes_initiative.outbox import Outbox

class BudgetTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);self.store=Store(self.root/"inference.db")
        self.now=datetime(2026,12,7,9,tzinfo=timezone.utc)
        self.rule=Daily(540,720,2,2,60)
        self.policy=Policy()
        self.due=int(self.now.timestamp())
        with self.store.tx() as db:
            db.execute("INSERT INTO plans VALUES (?,?)",("job",self.now.date().isoformat()))
            for m in (0,60):db.execute("INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)",("job",self.due+m*60,self.due+180*60))
    def test_preflight_defer_preserves_budget(self):
        res=self.store.postpone_due("job",self.now,self.rule,"channel_unavailable",self.policy)
        self.assertEqual(res["status"],"deferred")
        self.assertEqual(daily(self.store.path,"job",self.now)["planned"],2)
        self.assertEqual(daily(self.store.path,"job",self.now)["pending"],2)
    def test_partial_repack_retains_feasible_slots(self):
        result=self.store.postpone_due("job",self.now,self.rule,"paused",self.policy,not_before=self.due+130*60)
        self.assertEqual(result["status"],"deferred")
        self.assertGreaterEqual(result["next_due"],self.due+130*60)
        info=daily(self.store.path,"job",self.now)
        self.assertEqual((info["planned"],info["pending"],info["completed_decisions"]),(2,1,0))
        self.assertEqual(info["terminal_without_completed_decision"],1)
    def test_context_failure_requeues_no_model(self):
        def fail():raise OSError("context unavailable")
        calls=[]
        res=dispatch(self.store,"job",self.now,Activity("rev"),self.policy,random.Random(1),"scope",fail,calls.append,rule=self.rule,defer_on_blocked=True)
        self.assertEqual(res["status"],"deferred")
        self.assertEqual(calls,[])
        self.assertEqual(daily(self.store.path,"job",self.now)["pending"],2)
    def test_pre_registration_stale_requeues(self):
        def fail(_):raise BeforeSubmission("verified not armed")
        res=dispatch(self.store,"job",self.now,Activity("rev"),self.policy,random.Random(1),"scope",lambda:[],fail,rule=self.rule,defer_on_blocked=True)
        self.assertEqual(res["status"],"deferred")
        self.assertEqual(daily(self.store.path,"job",self.now)["pending"],2)
    def test_uncertain_registration_never_requeues(self):
        def fail(_):raise TimeoutError("unknown registration")
        res=dispatch(self.store,"job",self.now,Activity("rev"),self.policy,random.Random(1),"scope",lambda:[],fail,rule=self.rule,defer_on_blocked=True)
        self.assertEqual(res["status"],"submission_unknown")
        self.assertEqual(daily(self.store.path,"job",self.now)["pending"],1)
    def test_native_identity_cannot_move(self):
        self.store.gate("job",self.now,Activity("rev"),self.policy,random.Random(1))
        Links(self.store.path).reserve("scope","job",self.due,"rev")
        with self.assertRaises(RuntimeError):
            self.store.postpone_due("job",self.now,self.rule,"stale",self.policy,claimed_due=self.due)
    def test_hook_replacement_is_not_second_budget(self):
        self.store.gate("job",self.now,Activity("rev"),self.policy,random.Random(1))
        result=self.store.defer("job",self.due,self.now,self.rule,random.Random(1),delay_minutes=20)
        self.assertEqual(result["status"],"deferred_by_hook")
        self.assertEqual(daily(self.store.path,"job",self.now)["planned"],2)
    def test_silent_consumes_decision(self):
        self.store.gate("job",self.now,Activity("rev"),self.policy,random.Random(1))
        self.store.finish("job",self.due,"silent")
        info=daily(self.store.path,"job",self.now)
        self.assertEqual((info["planned"],info["pending"],info["completed_decisions"]),(2,1,1))

    def test_recent_confirmed_contacts_and_dedupe(self):
        a=Binding("photon","chat","user","key")
        b=Binding("photon","other","other","other-key")
        box=Outbox(self.root/"outbox.db")
        box.prepare("run",a.scope,"rev","RAW MEDIA PATH MUST NOT LEAK",9999999999)
        box.begin_send("run",a.scope,"rev",1)
        receipt=encode_receipt("sid",RenderOutcome("confirmed",("mid",),"visible text",1))
        box.confirm("run",receipt);box.mark_mirrored("run",receipt)
        box.prepare("unknown",a.scope,"rev","uncertain",9999999999)
        box.begin_send("unknown",a.scope,"rev",1);box.uncertain("unknown")
        contacts,ids=read_recent(self.root/"outbox.db",(a,),datetime.now(timezone.utc)+timedelta(seconds=1))
        self.assertEqual(len(contacts),1)
        self.assertEqual(contacts[0]["text"],"visible text")
        self.assertTrue(contacts[0]["user_contact_after"])
        self.assertEqual(ids,{(a.scope,"mid")})
        calls=[]
        msgs=[Message("assistant","visible text",a.scope,True,platform="photon",message_id="mid",origin_scope=a.scope),
              Message("assistant","different same-platform route",a.scope,True,platform="photon",message_id="mid",origin_scope=b.scope)]
        dispatch(self.store,"job",self.now,Activity("rev"),self.policy,random.Random(1),a.scope,lambda:msgs,calls.append,read_contacts=lambda:(contacts,ids))
        self.assertEqual([m["text"] for m in calls[0].context],["different same-platform route"])
        self.assertEqual(calls[0].recent_contacts,contacts)
        self.assertEqual(read_recent(self.root/"outbox.db",(b,)),((),set()))

    def test_status_uses_cached_scope_and_does_not_mutate(self):
        from dataclasses import asdict
        from hermes_initiative.channels import configured
        from hermes_initiative.diagnostics import contacts
        a=Binding("photon","a","a","a")
        b=Binding("telegram","b","b","b")
        cfg=configured({"binding":asdict(a),"linked_channels":[asdict(b)],"delivery_mode":"auto"})
        box=Outbox(self.root/"outbox.db")
        with box.tx() as db:
            db.execute("CREATE TABLE interaction_state(scope TEXT PRIMARY KEY,last_user_at REAL NOT NULL)")
            db.executemany("INSERT INTO interaction_state VALUES (?,?)",[(a.scope,10),(b.scope,20),("foreign",100)])
        before=(self.root/"outbox.db").read_bytes()
        info=contacts(self.root/"outbox.db",cfg,self.now,{a.scope,b.scope})
        self.assertEqual(info["candidate_platform"],"telegram")
        self.assertEqual(len(info["channels"]),2)
        self.assertEqual(before,(self.root/"outbox.db").read_bytes())

    def test_failed_native_without_permit_replaced_once(self):
        from hermes_initiative.prepermit import replace_failed
        from hermes_initiative.cadence import freeze
        self.store.gate("job",self.now,Activity("rev"),self.policy,random.Random(1))
        links=Links(self.store.path)
        run=links.reserve("scope","job",self.due,"rev").run
        links.begin_registration(run);links.bind_job(run,"native");links.begin_submission(run)
        row={"id":"exec","job_id":"native","status":"failed"}
        self.assertEqual(links.observe(run,list_attempts=lambda _: [row],read_execution=lambda _:row),"failed")
        raw={}
        freeze(self.store,run,raw)
        native={"id":"native","name":links.get(run).name,"enabled":False,"state":"completed","monitor_script":"initiative-guard-"+run+".py","deliver":"local","failure_deliver":"local","attach_to_session":False,"wrap_response":False,"schedule":{"kind":"once"},"repeat":{"times":1,"completed":1}}
        when=self.now+timedelta(minutes=2)
        self.assertFalse(replace_failed(self.store,run,when,self.rule,raw,native={**native,"enabled":True}))
        with self.store.tx() as db:
            db.execute("CREATE TABLE execution_permits(run TEXT PRIMARY KEY,consumed_at REAL)")
            db.execute("INSERT INTO execution_permits VALUES (?,?)",(run,self.due))
        self.assertFalse(replace_failed(self.store,run,when,self.rule,raw,native=native))
        with self.store.tx() as db:db.execute("DELETE FROM execution_permits")
        self.assertTrue(replace_failed(self.store,run,when,self.rule,raw,native=native))
        self.assertFalse(replace_failed(self.store,run,when,self.rule,raw,native=native))
        info=daily(self.store.path,"job",self.now)
        self.assertEqual((info["planned"],info["pending"],info["completed_decisions"]),(2,2,0))
        self.assertEqual(links.get(run).execution_id,"exec")
