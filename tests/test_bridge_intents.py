import unittest,random
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone
from hermes_initiative.core import Store,Daily,Activity,Policy
from hermes_initiative.native_links import Links
from hermes_initiative.bridge_intents import reserve_intent,pending,finish_intent
from hermes_initiative.revocation import revoke_pending
from hermes_initiative.compat import check_modules

class BridgeIntentTests(unittest.TestCase):
    def test_old_intent_not_resurrected(self):
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            data=home/"plugin-data"/"fixture"
            data.mkdir(parents=True)
            st=Store(data/"inference.db")
            links=Links(st.path)
            now=datetime(2026,12,4,9,tzinfo=timezone.utc)
            due=st.ensure_day("test",now,Daily(540,541,1,1,1),random.Random(0))[0]
            st.gate("test",now,Activity("rev"),Policy(),random.Random(0),run_timeout=300)
            link=links.reserve("scope","test",due,"rev")
            reserve_intent(st,link.run,{"enabled":True,"delivery_enabled":True})
            self.assertEqual(len(pending(st)),1)
            revoke_pending(home,"fixture",get_job=lambda _:None,pause_job=lambda _:None)
            self.assertEqual(pending(st),[])
            with self.assertRaises(RuntimeError):reserve_intent(st,link.run,{"enabled":True,"delivery_enabled":True})
            with st.tx() as db:self.assertEqual(db.execute("SELECT status FROM bridge_intents").fetchone()[0],"revoked")
    def test_missing_runtime_reported(self):
        self.assertEqual(check_modules({"nonexistent_initiative_fixture":("missing",)}),["nonexistent_initiative_fixture"])
        self.assertEqual(check_modules({"math":("sqrt","missing")}),["math.missing"])
