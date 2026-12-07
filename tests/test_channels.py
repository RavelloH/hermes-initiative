import unittest
from dataclasses import asdict
from datetime import datetime,timezone,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch,MagicMock
from hermes_initiative.channels import configured,choose,group_activity,freeze,verify,publish_availability,available_scopes
from hermes_initiative.native_history import Binding,linked_history
from hermes_initiative.core import Activity,Store,project
from hermes_initiative.outbox import Outbox
from hermes_initiative.runtime import job_key
from hermes_initiative.shadow import settings

class ChannelsTests(unittest.TestCase):
    def setUp(self):
        self.a=Binding("photon","a-chat","a-owner","a-key")
        self.b=Binding("telegram","b-chat","b-owner","b-key")
        self.raw={"binding":asdict(self.a),"linked_channels":[asdict(self.b)],"delivery_mode":"auto"}
        self.channels=configured(self.raw)
        self.now=datetime.now(timezone.utc)
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
    def test_legacy_fixed_and_explicit_auto(self):
        self.assertEqual(configured({"binding":asdict(self.a)}).mode,"fixed")
        self.assertEqual(choose(self.channels,{self.a.scope:10,self.b.scope:20}),self.b)
        self.assertEqual(choose(self.channels,{self.a.scope:10,self.b.scope:20},{self.a.scope}),self.a)
        self.assertEqual(choose(configured({**self.raw,"delivery_mode":"fixed"}),{self.a.scope:10,self.b.scope:20}),self.a)
        with self.assertRaises(RuntimeError):choose(self.channels,{self.a.scope:0,self.b.scope:0})
        with self.assertRaises(RuntimeError):choose(configured({**self.raw,"delivery_mode":"fixed"}),{self.b.scope:20},{self.b.scope})
    def test_identity_and_config_validation(self):
        for extra in ([asdict(self.a)],[asdict(Binding("telegram","other","other",self.a.session_key))],[asdict(Binding("cron","c","u","k"))]):
            with self.assertRaises(ValueError):configured({**self.raw,"linked_channels":extra})
        self.assertIsNone(self.channels.by_scope(Binding("telegram","other","other","other-key").scope))
        settings({**self.raw,"defer_on_blocked":True})
        with self.assertRaises(ValueError):settings({**self.raw,"delivery_mode":"all"})
    def test_group_contact_and_revision(self):
        now=self.now
        box=Outbox(self.root/"outbox.db")
        box.prepare("run",self.a.scope,"a-rev","hi",9999999999)
        box.begin_send("run",self.a.scope,"a-rev",1)
        box.confirm("run","receipt")
        box.mark_mirrored("run","receipt")
        with box.tx() as db:
            db.execute("UPDATE outbox SET confirmed_at=?",(now.timestamp()-100,))
        latest={self.a.scope:now.timestamp()-200,self.b.scope:now.timestamp()-20}
        revisions={self.a.scope:"a-rev",self.b.scope:"b-rev"}
        # Assistant activity on A is newer; only B's inbound event selects B.
        reader=MagicMock()
        with patch("persistence_assembly.open_persistence_reader",return_value=reader),patch("hermes_initiative.channels._resolve_exact",side_effect=lambda s,b:b.session_key),patch("hermes_initiative.channels.read_activity",side_effect=lambda h,b:Activity(revisions[b.scope],last_chat=now-timedelta(seconds=1 if b==self.a else 20))),patch("hermes_initiative.channels.current_revision",side_effect=lambda h,b:(b.session_key,revisions[b.scope])),patch("hermes_initiative.channels.latest_user_contact",side_effect=lambda db,sid,b,watermark:max(watermark,latest[b.scope])):
            group=group_activity(self.root,self.channels,self.root,now)
            self.assertEqual(group.target,self.b)
            self.assertEqual((group.activity.unanswered,group.activity.sent_today),(0,1))
            self.assertEqual(group.activity.revision,"b-rev")
            self.assertEqual(group.activity.last_chat,now-timedelta(seconds=1))
            store=Store(self.root/"inference.db")
            freeze(store,"run",group)
            with store.tx() as db:self.assertTrue(verify(db,"run",group))
            revisions[self.a.scope]="new-inbound"
            newer=group_activity(self.root,self.channels,self.root,now,target=self.b)
            self.assertEqual(newer.target,self.b)
            self.assertEqual(newer.activity.revision,"b-rev")
            with store.tx() as db:self.assertFalse(verify(db,"run",newer))
            # Any uncertain prior delivery blocks another route.
            box.prepare("uncertain",self.a.scope,"a-rev","hi",9999999999)
            box.begin_send("uncertain",self.a.scope,"a-rev",1)
            box.uncertain("uncertain")
            self.assertTrue(group_activity(self.root,self.channels,self.root,now).activity.waiting)
    def test_availability_expires_and_is_config_bound(self):
        store=Store(self.root/"i.db")
        self.assertEqual(available_scopes(store,"hash",1000),set())
        publish_availability(store,"hash",[self.b.scope],1000)
        self.assertEqual(available_scopes(store,"hash",1060),{self.b.scope})
        self.assertEqual(available_scopes(store,"hash",1121),set())
        self.assertEqual(available_scopes(store,"changed",1060),set())
        publish_availability(store,"hash",[],1070)
        self.assertEqual(available_scopes(store,"hash",1070),set())
    def test_linked_history_resets_and_scope(self):
        from persistence.core.conventions import RowVisibility
        def record(b,parent=None):
            return NS(**asdict(b),chat_type="dm",lineage_kind=NS(value="reset"),parent_session_id=parent)
        def row(content,ts,mid):
            return NS(role="user",content=content,timestamp=ts,platform_message_id=mid,message_uid=None,
                visibility=RowVisibility.ACTIVE,tool_calls=None,tool_name=None,tool_call_id=None,
                compressed_summary=False,display_kind=None,display_metadata=None)
        records={"a-key":record(self.a,"old"),"old":record(self.a,"foreign"),"foreign":record(Binding("photon","foreign","foreign","f")),"b-key":record(self.b)}
        rows={"a-key":[],"old":[row("old reply",1,"a1")],"foreign":[row("private",3,"f")],"b-key":[row("new reply",2,"b1")]}
        reader=MagicMock()
        reader.__enter__.return_value.sessions.get.side_effect=lambda sid:records[sid]
        reader.__enter__.return_value.messages.read_transcript.side_effect=lambda sid,request:rows[sid]
        with patch("persistence_assembly.open_persistence_reader",return_value=reader),patch("hermes_initiative.native_history._resolve_exact",side_effect=lambda s,b:b.session_key):
            context=project(linked_history(self.root,self.channels,self.b),self.b.scope)
            self.assertEqual([r["text"] for r in context],["old reply","new reply"])
            self.assertEqual([r["platform"] for r in context],["photon","telegram"])
            context=project(linked_history(self.root,configured({**self.raw,"context_scope":"channel"}),self.b),self.b.scope)
            self.assertEqual([r["text"] for r in context],["new reply"])
