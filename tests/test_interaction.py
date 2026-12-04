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
