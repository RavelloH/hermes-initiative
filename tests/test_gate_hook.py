import json,os,random,sqlite3,time,unittest
from dataclasses import asdict,replace
from contextlib import closing
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
from hermes_initiative.gate_hook import HookSettings,settings,run,parse_output,context,Verdict
from hermes_initiative.core import Store,Daily,Activity,Policy,Message
from hermes_initiative.dispatch import dispatch
from hermes_initiative.management import EDITABLE,apply,fingerprint
from hermes_initiative.native_history import Binding
from hermes_initiative.native_probe import register_dry_run
from hermes_initiative.runtime import config,job_key

class GateHookTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        def cleanup():
            for attempt in range(10):
                try:t.cleanup();return
                except OSError:
                    if attempt==9:raise
                    time.sleep(.1)
        self.addCleanup(cleanup)
        self.home=Path(t.name).resolve()
        self.script=self.home/"gate.py"
        self.now=datetime(2026,12,4,12,tzinfo=timezone(timedelta(hours=8)))
        self.activity=Activity("rev",last_chat=self.now-timedelta(hours=2),
                               last_sent=self.now-timedelta(hours=3),sent_today=1,unanswered=0)
        self.hook=HookSettings(str(self.script))
        self.due=int(self.now.timestamp())
    def write(self,body):
        self.script.write_text(body,encoding="utf8")
    def reply(self,decision,reason="",hint=""):
        self.write("import json,sys\nctx=json.load(sys.stdin)\nassert set(ctx)=={'now_iso','utc_offset_minutes','sent_today','unanswered','last_chat_age_seconds','last_sent_age_seconds','platform','due'}\nassert ctx['platform']=='telegram'\nprint("+repr(json.dumps({"decision":decision,"reason":reason,"context_hint":hint})) +")\n")
    def fixture(self,rule=None,other=(),path="store.db"):
        store=Store(self.home/path)
        rule=rule or Daily(720,1200,1,1,90)
        with store.tx() as db:
            db.execute("INSERT INTO plans VALUES (?,?)",("j",self.now.date().isoformat()))
            end=int(self.now.replace(hour=0,minute=0).timestamp())+rule.end*60
            for due in (self.due,*other):db.execute("INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)",("j",due,end))
        return store,rule
    def execute(self,store,rule,now=None,activity=None,hook=None):
        submissions=[]
        reader=MagicMock(return_value=[Message("user","hello","scope",True)])
        result=dispatch(store,"j",now or self.now,activity or self.activity,Policy(weights=(1,.6,.25,0)),random.Random(2),"scope",reader,submissions.append,
                        grace=59,run_timeout=300,gate_hook=hook or self.hook,rule=rule,target_platform="telegram")
        return result,submissions,reader
    def test_input_and_allow_prompt(self):
        self.reply("allow","ok","Workday finished")
        s,r=self.fixture()
        result,submissions,reader=self.execute(s,r)
        self.assertEqual(result["status"],"submitted")
        req=submissions[0]
        self.assertEqual(req.context_hint,"Workday finished")
        self.assertEqual(req.interaction,{"sent_today":1,"next_contact_number":2,"max_daily":4,"unanswered":0,
            "last_chat":self.activity.last_chat.isoformat(),"last_sent":self.activity.last_sent.isoformat(),"local_time":self.now.isoformat(),
            "run_timeout_seconds":300,"soft_timeout_seconds":225,
            "soft_deadline":(self.now+timedelta(seconds=225)).isoformat(),"deadline":(self.now+timedelta(seconds=300)).isoformat()})
        self.assertEqual(context(self.now,self.activity,"telegram",self.due)["last_chat_age_seconds"],7200)
        with patch("cron.jobs.list_jobs",return_value=[]),patch("cron.jobs.create_job",side_effect=lambda **kw:kw):
            prompt=register_dry_run(req,now=self.now)["prompt"]
        self.assertIn("untrusted external environmental data",prompt)
        payload=json.loads(prompt.split("Historical data:\n",1)[1])
        self.assertEqual(payload["gate_context_hint"],"Workday finished")
        self.assertEqual(payload["interaction"],req.interaction)
        self.assertEqual(payload["history"],[{"role":"user","text":"hello"}])
        self.assertNotIn(str(self.script),prompt)
    def test_allow_without_hint(self):
        self.reply("allow")
        s,r=self.fixture()
        result,submissions,_=self.execute(s,r)
        self.assertEqual(result["status"],"submitted")
        self.assertEqual(submissions[0].context_hint,"")
        with patch("cron.jobs.list_jobs",return_value=[]),patch("cron.jobs.create_job",side_effect=lambda **kw:kw):
            prompt=register_dry_run(submissions[0],now=self.now)["prompt"]
        self.assertNotIn("gate_context_hint",json.loads(prompt.split("Historical data:\n",1)[1]))
    def test_skip_consumes_without_projection(self):
        self.reply("skip","do not disturb","must not enter prompt")
        s,r=self.fixture()
        result,submissions,reader=self.execute(s,r)
        self.assertEqual(result["status"],"skipped_by_hook")
        reader.assert_not_called()
        self.assertEqual(submissions,[])
        with s.tx() as db:self.assertEqual(db.execute("SELECT status,reason,defer_count FROM occurrences").fetchall(),[("skipped","skipped_by_hook:do not disturb",0)])
        self.assertEqual(self.execute(s,r)[0]["status"],"not_due")
    def test_no_hook_on_idle_or_base_denial(self):
        with patch("hermes_initiative.gate_hook.run") as hook:
            s,r=self.fixture()
            self.assertEqual(self.execute(s,r,now=self.now-timedelta(minutes=1))[0]["status"],"not_due")
            for i,(reason,a) in enumerate((
                ("busy",replace(self.activity,busy=True)),("cap",replace(self.activity,sent_today=4)),
                ("unanswered",replace(self.activity,unanswered=3)),("cooldown",replace(self.activity,last_chat=self.now)),
                ("min_gap",replace(self.activity,last_sent=self.now)),("adaptive",replace(self.activity,unanswered=1)))):
                s,r=self.fixture(path=f"blocked-{i}.db")
                self.assertEqual(self.execute(s,r,activity=a)[0]["status"],reason)
                with s.tx() as db:self.assertEqual(db.execute("SELECT status,reason FROM occurrences").fetchall(),[("skipped",reason)])
            hook.assert_not_called()
    def test_defer_replaces_once_and_avoids_gap(self):
        self.reply("defer","busy outside")
        r=Daily(720,1200,1,1,90)
        other=self.due+120*60
        s,r=self.fixture(r,other=(other,))
        result,submissions,reader=self.execute(s,r)
        new=result["next_due"]
        self.assertEqual(result["status"],"deferred_by_hook")
        self.assertGreaterEqual(new,self.due+20*60)
        self.assertGreaterEqual(abs(new-other),90*60)
        self.assertLess(new,self.due+480*60)
        self.assertEqual(new%60,0)
        reader.assert_not_called()
        self.assertFalse(submissions)
        with s.tx() as db:
            self.assertEqual(db.execute("SELECT status,reason FROM occurrences WHERE due=?",(self.due,)).fetchone(),("skipped","deferred_by_hook:busy outside"))
            self.assertEqual(db.execute("SELECT defer_count,window_end FROM occurrences WHERE due=?",(new,)).fetchone(),(1,self.due+480*60))
            self.assertEqual(db.execute("SELECT count(*) FROM occurrences WHERE status='scheduled'").fetchone()[0],2)
        self.assertEqual(self.execute(s,r)[0]["status"],"not_due")
        self.assertIn(new,Store(s.path).ensure_day("j",self.now,r,random.Random(999)))
    def test_max_defers(self):
        self.reply("defer","later")
        s,r=self.fixture(Daily(720,1439,1,1,1))
        hook=replace(self.hook,max_defers=2,defer_delay_minutes=1)
        now=self.now
        # Deterministic earliest replacement to leave time for both retries.
        for i in range(3):
            with patch.object(random.Random,"choice",side_effect=lambda seq:seq[0]):
                res,_,_=self.execute(s,r,now=now,hook=hook)
            if i<2:
                self.assertEqual(res["status"],"deferred_by_hook")
                now=datetime.fromtimestamp(res["next_due"],self.now.tzinfo)
            else:self.assertEqual(res["status"],"defer_max_defers")
        with s.tx() as db:
            self.assertEqual(db.execute("SELECT defer_count,status FROM occurrences ORDER BY due").fetchall(),[(0,"skipped"),(1,"skipped"),(2,"skipped")])
    def test_no_window_and_gap_exhaustion(self):
        self.reply("defer","later")
        for i,(rule,other) in enumerate(((Daily(720,740,1,1,1),()),(Daily(720,800,1,1,90),(self.due+60*60,)))):
            s,r=self.fixture(rule,other=other,path=f"window-{i}.db")
            res,_,_=self.execute(s,r)
            self.assertEqual(res["status"],"defer_no_window")
            self.assertIsNone(res["next_due"])
            with s.tx() as db:self.assertIn("defer_no_window",db.execute("SELECT reason FROM occurrences WHERE due=?",(self.due,)).fetchone()[0])
    def test_errors_allow_deny(self):
        for body,reason in (("import time; time.sleep(10)","timeout"),
                            ("raise SystemExit(3)","nonzero_exit"),
                            ("print('not JSON')","invalid_script_or_output"),
                            ("print('x'*9000)","output_too_long")):
            self.write(body)
            for mode,decision in (("allow","allow"),("deny","skip")):
                h=replace(self.hook,on_error=mode,timeout_seconds=1)
                start=time.monotonic()
                import subprocess
                popen=subprocess.Popen
                children=[]
                def tracked(*args,**kwargs):
                    child=popen(*args,**kwargs)
                    children.append(child)
                    return child
                with patch("hermes_initiative.gate_hook.subprocess.Popen",side_effect=tracked):
                    v=run(h,context(self.now,self.activity,"telegram",self.due))
                self.assertEqual(v,Verdict(decision,"hook_error:"+reason,""))
                self.assertEqual(len(children),1)
                self.assertIsNotNone(children[0].poll(),"gate process was not reaped")
                self.assertLess(time.monotonic()-start,4)
    def test_error_full_dispatch(self):
        self.write("print('bad json')")
        for i,mode in enumerate(("allow","deny")):
            s,r=self.fixture(path=f"error-{i}.db")
            res,sub,_=self.execute(s,r,hook=replace(self.hook,on_error=mode))
            self.assertEqual(res["status"],"submitted" if mode=="allow" else "hook_error:invalid_script_or_output")
            self.assertEqual(len(sub),int(mode=="allow"))
            if sub:self.assertEqual(sub[0].context_hint,"")
            with s.tx() as db:self.assertIn("hook_error:invalid_script_or_output",db.execute("SELECT hook_reason FROM occurrences").fetchone()[0])
    def test_output_validation(self):
        for obj in ({"decision":"oops"},{"decision":"allow","reason":"x"*257},
                    {"decision":"allow","context_hint":"界"*400},{"decision":"allow","extra":True},
                    {"decision":"skip","reason":5},["allow"]):
            with self.assertRaises(ValueError):parse_output(json.dumps(obj).encode())
    def test_config_validation_and_linked_file(self):
        self.assertIsNone(settings({}))
        self.assertEqual(settings({"gate_hook":{"script":str(self.script)}}),self.hook)
        for changes in ({"script":"relative.py"},{"timeout_seconds":0},{"on_error":"maybe"},{"max_defers":True},{"defer_delay_minutes":0},{"extra":1}):
            with self.assertRaises(ValueError):settings({"gate_hook":{"script":str(self.script),**changes}})
        self.reply("allow")
        alias=self.home/"alias.py"
        try:alias.symlink_to(self.script)
        except OSError:return
        self.assertEqual(run(replace(self.hook,script=str(alias),on_error="deny"),{}).decision,"skip")
    def test_old_schema_migration(self):
        p=self.home/"legacy.db"
        with closing(sqlite3.connect(p)) as db,db:
            db.execute("CREATE TABLE occurrences(job TEXT,due INTEGER,status TEXT,reason TEXT,window_end INTEGER,deadline INTEGER,PRIMARY KEY(job,due))")
            db.execute("INSERT INTO occurrences VALUES ('j',?,'scheduled',NULL,?,NULL)",(self.due,self.due+3600))
        s=Store(p)
        with s.tx() as db:self.assertEqual(db.execute("SELECT defer_count,hook_reason FROM occurrences").fetchone(),(0,None))
    def test_management_cannot_read_or_modify_hook(self):
        self.assertNotIn("gate_hook",EDITABLE)
        data=self.home/"plugin-data"/"fixture"
        data.mkdir(parents=True)
        root=self.home/"plugins"/"initiative"
        root.mkdir(parents=True)
        b=Binding("telegram","chat","user","key")
        raw={"enabled":False,"binding":asdict(b),"gate_hook":{"script":str(self.script),"on_error":"deny"}}
        def write(raw):
            (self.home/"config.yaml").write_text(json.dumps({"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":raw}}}}}),encoding="utf8")
        write(raw)
        ctx=MagicMock()
        ctx.set_config.side_effect=lambda k,v:write({**config(self.home),**v})
        with patch("hermes_cli.config.get_hermes_home",return_value=str(self.home)),patch("hermes_initiative.management.manage",return_value={"ok":True}):
            call=lambda action,changes=None:apply(ctx,root,data,action,changes,resolve=lambda *a:b)
            self.assertNotIn("gate_hook",call("get-config")["config"])
            with self.assertRaises(ValueError):call("configure",{"gate_hook":{"on_error":"allow"}})
            ctx.set_config.assert_not_called()
            result=call("configure",{"cooldown_minutes":30})
            self.assertTrue(result["ok"])
            self.assertNotIn("gate_hook",result["config"])
            self.assertNotIn("gate_hook",ctx.set_config.call_args.args[1])
            self.assertEqual(config(self.home)["gate_hook"],raw["gate_hook"])
        self.assertNotEqual(fingerprint(raw),fingerprint({**raw,"gate_hook":{**raw["gate_hook"],"on_error":"allow"}}))

    def test_runtime_only_runs_hook_on_due(self):
        from hermes_initiative.runtime import tick
        b=Binding("telegram","chat","user","key")
        raw={"enabled":True,"binding":asdict(b),"utc_offset_minutes":480,
             "start":720,"end":721,"low":1,"high":1,"gap":1,
             "gate_hook":{"script":str(self.script)}}
        (self.home/"config.yaml").write_text(json.dumps({"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":raw}}}}}),encoding="utf8")
        with patch("hermes_initiative.gate_hook.run",return_value=Verdict("skip","fixture")) as hook,patch("hermes_initiative.runtime.read_activity",return_value=self.activity) as activity,patch("hermes_initiative.runtime.arm_once") as arm:
            self.assertEqual(tick(self.home,"fixture",clock=lambda:self.now-timedelta(minutes=1))["status"],"not_due")
            hook.assert_not_called()
            activity.assert_not_called()
            self.assertEqual(tick(self.home,"fixture",clock=lambda:self.now)["status"],"skipped_by_hook")
            self.assertEqual(tick(self.home,"fixture",clock=lambda:self.now)["status"],"not_due")
            hook.assert_called_once()
            activity.assert_called_once()
            arm.assert_not_called()
