import unittest
from datetime import datetime,timezone,timedelta
from tempfile import TemporaryDirectory
from pathlib import Path
from hermes_initiative.interaction import contact_counts
from hermes_initiative.management import policy
from hermes_initiative.outbox import Outbox

class InteractionTests(unittest.TestCase):
    def test_count_only_since_user(self):
        now=datetime(2026,12,4,12,tzinfo=timezone(timedelta(hours=8)))
        a=(now-timedelta(hours=20)).timestamp()
        b=(now-timedelta(hours=3)).timestamp()
        c=(now-timedelta(hours=1)).timestamp()
        last,total,unanswered=contact_counts([a,b,c],b+1,now)
        self.assertEqual(last.timestamp(),c)
        self.assertEqual((total,unanswered),(2,1))
        self.assertEqual(contact_counts([a,b,c],c+1,now)[2],0)
    def test_confirmation_timestamp_is_durable(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"o.db"
            b=Outbox(path)
            b.prepare("run","scope","rev","hello",9999999999)
            self.assertEqual(b.begin_send("run","scope","rev",1),"hello")
            b.confirm("run","receipt")
            with b.tx() as db:
                stamp=db.execute("SELECT confirmed_at FROM outbox").fetchone()[0]
            self.assertGreater(stamp,0)
            b.confirm("run","receipt")
            b.mark_mirrored("run","receipt")
            with Outbox(path).tx() as db:
                self.assertEqual(db.execute("SELECT confirmed_at FROM outbox").fetchone()[0],stamp)
    def test_custom_policy(self):
        p=policy({"max_daily":2,"min_gap_minutes":30,"unanswered_weights":[1,.5,0]})
        self.assertEqual((p.cap,p.min_gap,p.weights),(2,timedelta(minutes=30),(1,.5,0)))
        for invalid in ({"max_daily":0},{"min_gap_minutes":-1},{"unanswered_weights":[1,1]},{"unanswered_weights":[1,True,0]}):
            with self.assertRaises(ValueError):policy(invalid)

    def test_gateway_reply_resets_unanswered(self):
        from unittest.mock import patch,MagicMock
        from types import SimpleNamespace as NS
        from hermes_initiative.interaction import activity
        from hermes_initiative.core import Activity
        from hermes_initiative.native_history import Binding
        try:
            from persistence.core.conventions import RowVisibility
        except ImportError:
            self.skipTest("Hermes persistence unavailable")
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            binding=Binding("telegram","fixture","fixture","fixture")
            box=Outbox(root/"outbox.db")
            box.prepare("run",binding.scope,"rev","hello",9999999999)
            box.begin_send("run",binding.scope,"rev",1)
            box.confirm("run","receipt")
            box.mark_mirrored("run","receipt")
            with box.tx() as db:
                stamp=db.execute("SELECT confirmed_at FROM outbox").fetchone()[0]
            def row(meta,ts,content="reply"):
                return NS(role="user",platform_message_id="u1",timestamp=ts,content=content,
                          visibility=RowVisibility.ACTIVE,tool_calls=None,tool_name=None,tool_call_id=None,
                          compressed_summary=False,display_kind=None,display_metadata=meta)
            store=MagicMock()
            store.sessions.get.return_value=NS(source=binding.source,chat_id=binding.chat_id,user_id=binding.user_id,session_key=binding.session_key,thread_id=binding.thread_id,chat_type="dm",lineage_kind=None,ended_at=None,parent_session_id=None)
            store.messages.read_transcript.return_value=[
                row({"gateway_input_owner":"fixture","reply_expected":True},stamp-1),
                row({"model_only":True},stamp+10)]
            reader=MagicMock()
            reader.__enter__.return_value=store
            now=datetime.fromtimestamp(stamp+20,timezone.utc)
            with patch("persistence_assembly.open_persistence_reader",return_value=reader),patch("hermes_initiative.interaction._resolve_exact",return_value="sid"),patch("hermes_initiative.interaction.current_revision",return_value=("sid","rev")) as revision,patch("hermes_initiative.interaction.read_activity",return_value=Activity("rev")) as base:
                self.assertEqual(activity(root,binding,root,now).unanswered,1)
                before=store.messages.read_transcript.call_count
                self.assertEqual(activity(root,binding,root,now).unanswered,1)
                self.assertEqual(store.messages.read_transcript.call_count,before)
                revision.return_value=("sid","rev2");base.return_value=Activity("rev2")
                store.messages.read_transcript.return_value.append(row({"gateway_input_owner":"fixture","reply_expected":True},stamp+1))
                self.assertEqual(activity(root,binding,root,now).unanswered,0)
                revision.return_value=("sid","rev3");base.return_value=Activity("rev3")
                store.messages.read_transcript.return_value[-1]=row({"gateway_input_owner":"fixture","typed_ask":True},stamp+2,[{"type":"image_url"}])
                self.assertEqual(activity(root,binding,root,now).unanswered,0)
                self.assertAlmostEqual(activity(root,binding,root,now).last_user_at.timestamp(),stamp+2,places=5)


    def test_reset_preserves_verified_contact(self):
        from unittest.mock import patch,MagicMock
        from types import SimpleNamespace as NS
        from hermes_initiative.interaction import activity
        from hermes_initiative.core import Activity
        from hermes_initiative.native_history import Binding
        from persistence.core.conventions import RowVisibility
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            b=Binding("photon","chat","owner","lane")
            box=Outbox(root/"outbox.db")
            box.prepare("run",b.scope,"rev","hello",9999999999)
            box.begin_send("run",b.scope,"rev",1)
            box.confirm("run","receipt")
            box.mark_mirrored("run","receipt")
            with box.tx() as db:
                stamp=db.execute("SELECT confirmed_at FROM outbox").fetchone()[0]
            def record(parent,ended):
                return NS(source=b.source,chat_id=b.chat_id,user_id=b.user_id,session_key=b.session_key,thread_id=b.thread_id,chat_type="dm",lineage_kind=NS(value="reset"),ended_at=ended,parent_session_id=parent)
            row=NS(role="user",platform_message_id="reply",timestamp=stamp+1,visibility=RowVisibility.ACTIVE,tool_calls=None,tool_name=None,tool_call_id=None,compressed_summary=False,display_kind=None,display_metadata={"gateway_input_owner":"owner"})
            store=MagicMock()
            store.sessions.get.side_effect=lambda sid: {"new":record("old",None),"old":record(None,stamp+2)}[sid]
            store.messages.read_transcript.side_effect=lambda sid,request: [] if sid=="new" else [row]
            reader=MagicMock()
            reader.__enter__.return_value=store
            now=datetime.fromtimestamp(stamp+10,timezone.utc)
            with patch("persistence_assembly.open_persistence_reader",return_value=reader),patch("hermes_initiative.interaction._resolve_exact",return_value="new"),patch("hermes_initiative.interaction.current_revision",return_value=("new","rev")),patch("hermes_initiative.interaction.read_activity",return_value=Activity("rev")):
                self.assertEqual(activity(root,b,root,now).unanswered,0)
                store.sessions.get.side_effect=lambda sid: record(None,None)
                store.messages.read_transcript.side_effect=lambda sid,request: []
                self.assertEqual(activity(root,b,root,now).unanswered,0)
