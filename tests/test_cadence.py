import json,random,unittest,time
from dataclasses import asdict
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch,MagicMock
from hermes_initiative.cadence import validate_changes,freeze,frozen_config,apply,authorized_run,limits,values,DEFAULTS
from hermes_initiative.management import fingerprint,policy
from hermes_initiative.runtime import job_key,config
from hermes_initiative.core import Store,Daily,Activity,Policy,delivery_decision
from hermes_initiative.native_history import Binding
from hermes_initiative.native_links import Links
from hermes_initiative.bridge_intents import reserve_intent

class CadenceTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        def cleanup():
            for attempt in range(10):
                try:tmp.cleanup();return
                except OSError:
                    if attempt==9:raise
                    time.sleep(.1)
        self.addCleanup(cleanup)
        self.home=Path(tmp.name)
        self.data=self.home/"plugin-data"/"fixture"
        self.data.mkdir(parents=True)
        (self.data/"inference-enabled").touch()
        self.b=Binding("telegram","chat","user","key")
        self.raw={"enabled":True,"delivery_enabled":True,"cadence_autonomy":True,
                  "binding":asdict(self.b),"enabled_toolsets":["search","no_mcp"],"prompt":"Be natural."}
        self.write(self.raw)
        self.now=datetime(2026,12,4,12,tzinfo=timezone.utc)
        self.store=Store(self.data/"inference.db")
        self.key=job_key(timezone.utc,Daily(),self.b)
        due=self.store.ensure_day(self.key,self.now,Daily(720,721,1,1,1),random.Random(0))[0]
        self.store.gate(self.key,self.now,Activity("rev"),Policy(),random.Random(0),run_timeout=300)
        links=Links(self.store.path)
        self.run=links.reserve(self.b.scope,self.key,due,"rev").run
        links.begin_registration(self.run)
        links.bind_job(self.run,"native")
        links.begin_submission(self.run)
        self.name=links.get(self.run).name
        freeze(self.store,self.run,self.raw)
        reserve_intent(self.store,self.run,self.raw)
        with self.store.tx() as db:
            db.execute("CREATE TABLE execution_permits(run TEXT PRIMARY KEY,consumed_at REAL)")
            db.execute("INSERT INTO execution_permits VALUES (?,?)",(self.run,self.now.timestamp()))
        self.ctx=MagicMock()
        self.ctx.current_cron_execution.return_value=NS(job_id="native",job_name=self.name,execution_id="exec",
                                                        source="builtin",scheduled_instant=self.now.isoformat(),profile="default")
        self.ctx.in_delegated_child.return_value=False
        self.ctx.fork_origin.return_value=None
        self.ctx.set_config.side_effect=lambda key,changes:self.write({**config(self.home),**changes})
    def write(self,raw):
        p={"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":raw}}}}}
        (self.home/"config.yaml").write_text(json.dumps(p),encoding="utf8")
    def test_fingerprint_and_job_key_stable(self):
        changed=validate_changes(self.raw,{"start":600,"end":1320,"high":3,"cooldown_minutes":720})
        self.assertEqual(fingerprint(changed),fingerprint(self.raw))
        self.assertEqual(job_key(timezone.utc,Daily(600,1320,2,3,90),self.b),self.key)
        self.assertNotEqual(job_key(timezone(timedelta(hours=1)),Daily(),self.b),self.key)
        for key,val in (("enabled",False),("delivery_enabled",False),("prompt","other"),("binding",None),
                        ("enabled_toolsets",[]),("cadence_autonomy",False),("utc_offset_minutes",480),
                        ("unanswered_weights",[1,0]),("cadence_limits",{"high":[1,5]})):
            self.assertNotEqual(fingerprint({**self.raw,key:val}),fingerprint(self.raw),key)
    def test_current_delivery_policy_frozen(self):
        changed=validate_changes(self.raw,{"cooldown_minutes":720,"max_daily":1})
        frozen=frozen_config(self.store,self.run,changed)
        self.assertEqual(policy(frozen),policy(self.raw))
        a=Activity("rev",last_chat=self.now-timedelta(hours=2),sent_today=1)
        self.assertEqual(delivery_decision(a,a,"hello",self.now,policy(changed)),"stale")
        self.assertEqual(delivery_decision(a,a,"hello",self.now,policy(frozen)),"ready")
        self.assertEqual(delivery_decision(a,Activity("new"),"hello",self.now,policy(frozen)),"stale")
        with self.assertRaises(PermissionError):frozen_config(self.store,self.run,{**changed,"prompt":"changed"})
    def test_bounds_no_privilege_fields(self):
        for changes in ({"binding":None},{"enabled":False},{"enabled_toolsets":[]},{"delivery_enabled":False},{"prompt":"x"},
                        {"cadence_autonomy":False},{"cadence_limits":{"high":[1,12]}},{"max_daily":13},{"cooldown_minutes":-1},{"start":-1},{"end":1441},{"high":True},{"gap":4},{"min_gap_minutes":4},
                        {"low":4,"high":1},{"unanswered_weights":[1,0]}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):validate_changes(self.raw,changes)
    def test_one_adjustment_and_narrow_write(self):
        result=apply(self.ctx,self.data,"adjust",{"cooldown_minutes":720},authorize=lambda *a:self.run)
        self.assertTrue(result["ok"])
        self.ctx.set_config.assert_called_once_with("inference",{"cooldown_minutes":720})
        self.assertEqual(fingerprint(config(self.home)),fingerprint(self.raw))
        with self.assertRaises(PermissionError):apply(self.ctx,self.data,"adjust",{"max_daily":2},authorize=lambda *a:self.run)
        self.assertEqual(apply(self.ctx,self.data,"get",authorize=lambda *a:self.run)["cadence"]["cooldown_minutes"],720)
        with self.store.tx() as db:self.assertEqual(db.execute("SELECT status FROM bridge_intents").fetchone()[0],"pending")
    def test_exact_cron_authorization(self):
        # Use the real authorization logic and a synthetic native execution ledger.
        self.raw["utc_offset_minutes"]=0
        self.write(self.raw)
        # Rebuild the snapshot hash to match this fixture's explicit timezone.
        with self.store.tx() as db:
            db.execute("UPDATE cadence_snapshots SET security_hash=?",(fingerprint(self.raw),))
        native={"id":"exec","job_id":"native","status":"running"}
        with patch("hermes_cli.config.get_hermes_home",return_value=str(self.home)),patch("hermes_cli.profiles.current_profile_name",return_value="default"),patch("cron.executions.list_executions",return_value=[native]),patch("cron.executions.get_execution",return_value=native):
            call=lambda:authorized_run(self.ctx,self.home,self.data,self.raw,clock=lambda:self.now.timestamp())
            self.assertEqual(call(),self.run)
            self.ctx.current_cron_execution.return_value.source="direct"
            with self.assertRaises(PermissionError):call()
            self.ctx.current_cron_execution.return_value.source="builtin"
            self.ctx.in_delegated_child.return_value=True
            with self.assertRaises(PermissionError):call()
            self.ctx.in_delegated_child.return_value=False
            self.ctx.current_cron_execution.return_value.job_id="unrelated"
            with self.assertRaises(PermissionError):call()
            self.ctx.current_cron_execution.return_value.job_id="native"
            self.raw["prompt"]="changed"
            with self.assertRaises(PermissionError):call()
    def test_today_plan_not_resampled(self):
        first=self.store.ensure_day(self.key,self.now,Daily(),random.Random(1))
        changed=self.store.ensure_day(self.key,self.now,Daily(600,1000,1,1,90),random.Random(2))
        self.assertEqual(first,changed)
        tomorrow=self.store.ensure_day(self.key,self.now+timedelta(days=1),Daily(600,601,1,1,60),random.Random(3))
        self.assertEqual(datetime.fromtimestamp(tomorrow[0],timezone.utc).hour,10)

    def test_expanded_defaults_do_not_change_current_pacing(self):
        self.assertEqual(values(self.raw),DEFAULTS)
        changed=validate_changes(self.raw,{"start":0,"end":1440,"low":1,"high":12,
                                          "gap":5,"max_daily":12,"min_gap_minutes":5,"cooldown_minutes":0})
        self.assertEqual(changed["high"],12)
        self.assertEqual(fingerprint(changed),fingerprint(self.raw))
        self.assertEqual(limits(self.raw)["start"],(0,1439))
        self.assertEqual(limits(self.raw)["max_daily"],(1,12))

    def test_custom_limits_and_feasibility(self):
        raw={**self.raw,"cadence_limits":{"high":[2,6],"cooldown_minutes":[30,120]}}
        self.assertEqual(limits(raw)["high"],(2,6))
        self.assertEqual(limits(raw)["start"],(0,1439))
        self.assertEqual(validate_changes(raw,{"high":6,"cooldown_minutes":30})["high"],6)
        for changes in ({"high":7},{"cooldown_minutes":29},{"cadence_limits":{"high":[1,12]}},
                        {"start":1439,"end":1440,"high":6}):
            with self.assertRaises(ValueError):validate_changes(raw,changes)
        with self.assertRaises(PermissionError):frozen_config(self.store,self.run,raw)
        # Owner-set existing values outside a grant are retained unless edited.
        self.assertEqual(validate_changes(raw,{"high":3})["high"],3)

    def test_malformed_limits_refused(self):
        from hermes_initiative.shadow import settings
        for bad in (None,[],{"unknown":[1,2]},{"start":[-1,10]},{"end":[10,9]},
                    {"high":[1,13]},{"gap":[0,5]},{"cooldown_minutes":[False,10]},
                    {"high":[1]},{"high":"1,12"}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                settings({**self.raw,"cadence_limits":bad})

    def test_effective_limit_read_and_narrow_write(self):
        self.raw["cadence_limits"]={"high":[2,6],"max_daily":[1,6]}
        self.write(self.raw)
        auth=lambda *a:self.run
        result=apply(self.ctx,self.data,"get",authorize=auth)
        self.assertEqual(result["limits"]["high"],(2,6))
        with self.assertRaises(ValueError):
            apply(self.ctx,self.data,"adjust",{"high":7},authorize=auth)
        with self.assertRaises(ValueError):
            apply(self.ctx,self.data,"adjust",{"cadence_limits":{"high":[1,12]}},authorize=auth)
        self.ctx.set_config.assert_not_called()
        result=apply(self.ctx,self.data,"adjust",{"high":6},authorize=auth)
        self.assertEqual(result["limits"]["high"],(2,6))
        self.ctx.set_config.assert_called_once_with("inference",{"high":6})
        self.assertEqual(config(self.home)["cadence_limits"],self.raw["cadence_limits"])

    def test_autonomous_pause_is_separately_granted_and_expires(self):
        from hermes_initiative.cadence import autonomous_pause
        authorize=lambda *a:self.run
        with self.assertRaises(ValueError):
            apply(self.ctx,self.data,"pause",{"minutes":30},authorize=authorize,clock=lambda:100)
        raw={**self.raw,"autonomous_pause_max_minutes":60,"pause_until":99999}
        self.write(raw)
        with self.assertRaises(ValueError):
            apply(self.ctx,self.data,"pause",{"minutes":61},authorize=authorize,clock=lambda:100)
        result=apply(self.ctx,self.data,"pause",{"minutes":30},authorize=authorize,clock=lambda:100)
        self.assertEqual(result["pause_until"],1900)
        self.assertEqual(config(self.home),raw)
        self.assertEqual(autonomous_pause(self.store.path,raw,200),1900)
        self.assertEqual(autonomous_pause(self.store.path,raw,200,except_run=self.run),0)
        self.assertEqual(autonomous_pause(self.store.path,raw,1900),0)
        self.assertEqual(autonomous_pause(self.store.path,{**raw,"autonomous_pause_max_minutes":0},200),0)
        with self.assertRaises(PermissionError):
            apply(self.ctx,self.data,"pause",{"minutes":10},authorize=authorize,clock=lambda:100)
