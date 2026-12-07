import unittest,random,json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone,timedelta
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hermes_initiative.core import Store,Daily,Activity,Policy
from hermes_initiative.native_links import Links
from hermes_initiative.native_history import Binding
from hermes_initiative.execution_guard import permit

class GuardTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        root=self.home/"plugin-data"/"test"
        root.mkdir(parents=True)
        self.store=Store(root/"inference.db")
        day=datetime(2026,12,4,tzinfo=timezone.utc)
        due=self.store.ensure_day("j",day,Daily(540,600,1,1,1),random.Random(0))[0]
        self.now=datetime.fromtimestamp(due,timezone.utc)
        self.store.gate("j",self.now,Activity("rev"),Policy(),random.Random(0),run_timeout=300)
        self.b=Binding("telegram","chat","user","key")
        links=Links(self.store.path)
        self.run=links.reserve(self.b.scope,"j",due,"rev").run
        links.begin_registration(self.run)
        links.bind_job(self.run,"native")
        links.begin_submission(self.run)
        self.configure()
    def configure(self,enabled=True,disabled=False,binding=None):
        cfg={"plugins":{"enabled":["initiative"],"disabled":["initiative"] if disabled else [],
             "entries":{"initiative":{"settings":{"inference":{"enabled":enabled,"binding":asdict(binding or self.b)}}}}}}
        (self.home/"config.yaml").write_text(json.dumps(cfg),encoding="utf8")
    def check(self,activity=None,now=None):
        return permit(self.home,"test",self.run,clock=lambda:now or self.now,
                      activity_reader=lambda *a:activity or Activity("rev"))
    def test_once(self):
        self.assertEqual(self.check(),"allowed")
        self.assertEqual(self.check(),"consumed")
    def test_concurrent(self):
        with ThreadPoolExecutor(max_workers=8) as p:
            out=list(p.map(lambda _:self.check(),range(8)))
        self.assertEqual(out.count("allowed"),1)
    def test_disabled(self):
        self.configure(disabled=True)
        self.assertEqual(self.check(),"disabled")
        self.configure(enabled=False)
        self.assertEqual(self.check(),"disabled")
    def test_binding_change(self):
        self.configure(binding=Binding("telegram","other","user","key"))
        self.assertEqual(self.check(),"identity")
    def test_stale(self):
        self.assertEqual(self.check(Activity("different")),"stale")
    def test_busy(self):
        self.assertEqual(self.check(Activity("rev",busy=True)),"busy_or_cooldown")
    def test_expiry(self):
        self.assertEqual(self.check(now=self.now+timedelta(seconds=241)),"expired")
    def test_delayed_start(self):
        self.assertEqual(self.check(now=self.now+timedelta(seconds=240)),"allowed")
        self.assertEqual(self.check(now=self.now+timedelta(seconds=240)),"consumed")
    def test_delayed_start_respects_deadline(self):
        with self.store.tx() as db:
            db.execute("UPDATE occurrences SET deadline=?",(self.now.timestamp()+180,))
        self.assertEqual(self.check(now=self.now+timedelta(seconds=181)),"expired")
    def test_delayed_start_respects_window(self):
        with self.store.tx() as db:
            db.execute("UPDATE occurrences SET window_end=?",(self.now.timestamp()+180,))
        self.assertEqual(self.check(now=self.now+timedelta(seconds=180)),"expired")
    def test_delayed_start_rechecks_activity(self):
        self.assertEqual(self.check(Activity("different"),now=self.now+timedelta(seconds=120)),"stale")
        self.assertEqual(self.check(Activity("rev",busy=True),now=self.now+timedelta(seconds=120)),"busy_or_cooldown")
        self.assertEqual(self.check(now=self.now+timedelta(seconds=120)),"allowed")
    def test_unavailable(self):
        def broken(*args):raise OSError("unavailable")
        with self.assertRaises(OSError):
            permit(self.home,"test",self.run,clock=lambda:self.now,activity_reader=broken)

    def test_changed_prompt_revokes_old_configuration(self):
        from hermes_initiative.management import fingerprint
        path=self.home/"config.yaml"
        cfg=json.loads(path.read_text(encoding="utf8"))
        raw=cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]
        expected=fingerprint(raw)
        raw["prompt"]="Different conversation preference"
        path.write_text(json.dumps(cfg),encoding="utf8")
        self.assertEqual(permit(self.home,"test",self.run,clock=lambda:self.now,activity_reader=lambda *a:Activity("rev"),expected_config=expected),"configuration_changed")
    def test_custom_cooldown(self):
        path=self.home/"config.yaml"
        cfg=json.loads(path.read_text(encoding="utf8"))
        cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]["cooldown_minutes"]=60
        path.write_text(json.dumps(cfg),encoding="utf8")
        self.assertEqual(self.check(Activity("rev",last_chat=self.now-timedelta(minutes=30))),"busy_or_cooldown")

    def test_toolset_tamper_denied(self):
        path=self.home/"config.yaml"
        cfg=json.loads(path.read_text(encoding="utf8"))
        raw=cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]
        raw["enabled_toolsets"]=["xumu_stickers","no_mcp"]
        path.write_text(json.dumps(cfg),encoding="utf8")
        link=Links(self.store.path).get(self.run)
        native=dict(id="native",name=link.name,monitor_script="initiative-guard-"+self.run+".py",
                    deliver="local",failure_deliver="local",attach_to_session=False,wrap_response=False,enabled_toolsets=["xumu_stickers"])
        def check():
            return permit(self.home,"test",self.run,clock=lambda:self.now,
                          activity_reader=lambda *a:Activity("rev"),job_reader=lambda _:native)
        self.assertEqual(check(),"native_identity")
        native["enabled_toolsets"]=["xumu_stickers","no_mcp"]
        self.assertEqual(check(),"allowed")


    def test_linked_route_requires_frozen_group_revision(self):
        from unittest.mock import patch
        from hermes_initiative.channels import Group,freeze
        path=self.home/"config.yaml"
        cfg=json.loads(path.read_text())
        raw=cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]
        raw["binding"]=asdict(Binding("photon","other","other-owner","other-key"))
        raw["linked_channels"]=[asdict(self.b)]
        raw["delivery_mode"]="auto"
        path.write_text(json.dumps(cfg))
        original=Group(self.b,Activity("rev"),"group-a")
        changed=Group(self.b,Activity("rev"),"group-b")
        with patch("hermes_initiative.channels.group_activity",return_value=original):
            self.assertEqual(self.check(),"stale") # no frozen group proof
        freeze(self.store,self.run,original)
        with patch("hermes_initiative.channels.group_activity",return_value=changed):
            self.assertEqual(self.check(),"stale") # other lane changed
        with patch("hermes_initiative.channels.group_activity",return_value=original):
            self.assertEqual(self.check(),"allowed")
            self.assertEqual(self.check(),"consumed")
        raw["linked_channels"]=[]
        path.write_text(json.dumps(cfg))
        self.assertEqual(self.check(),"identity")

    def test_owner_pause_denies_permit_and_expires(self):
        path=self.home/"config.yaml"
        cfg=json.loads(path.read_text())
        raw=cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]
        raw["pause_until"]=int(self.now.timestamp()+60)
        path.write_text(json.dumps(cfg))
        self.assertEqual(self.check(),"paused")
        self.assertEqual(self.check(now=self.now+timedelta(seconds=60)),"allowed")

    def test_configuration_changes_during_history_read(self):
        path=self.home/"config.yaml"
        def changing(*args):
            cfg=json.loads(path.read_text())
            cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]["prompt"]="changed mid-read"
            path.write_text(json.dumps(cfg))
            return Activity("rev")
        self.assertEqual(permit(self.home,"test",self.run,clock=lambda:self.now,activity_reader=changing),"configuration_changed")
        with self.store.tx() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_permits'").fetchone())
