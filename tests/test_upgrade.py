import json,sqlite3,unittest,random
from contextlib import closing
from datetime import datetime,timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from dataclasses import asdict
from hermes_initiative.core import Store,Daily
from hermes_initiative.outbox import Outbox
from hermes_initiative.native_history import Binding
from hermes_initiative.channels import configured
from hermes_initiative.shadow import settings
from hermes_initiative.management import policy
from hermes_initiative.runtime import config,job_key

class UpgradeTests(unittest.TestCase):
    def test_old_config_remains_fixed_and_explicit_permissions_preserved(self):
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            binding=Binding("photon","private","owner","key")
            old={"enabled":True,"delivery_enabled":True,"binding":asdict(binding),"unanswered_weights":[1,.6,.25,0],"cadence_autonomy":True,"prompt":"user preference","enabled_toolsets":["search","no_mcp"],"gate_hook":{"script":str(home/"fixture.py")}}
            (home/"config.yaml").write_text(json.dumps({"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":old}}}}}))
            raw=config(home)
            self.assertEqual(raw,old)
            self.assertTrue(settings(raw)[0])
            self.assertEqual(configured(raw).mode,"fixed")
            self.assertEqual(policy(raw).weights,(1,.6,.25,0))
            self.assertIsNone(policy({**raw,"unanswered_weights":None}).weights)
    def test_previous_occurrence_schema_upgrade_preserves_plan_and_receipt(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);now=datetime(2026,12,7,tzinfo=timezone.utc)
            key=job_key(timezone.utc,Daily(),Binding("photon","private","owner","key"))
            due=int(now.timestamp())+12*3600
            path=root/"inference.db"
            with closing(sqlite3.connect(path)) as db,db:
                db.execute("CREATE TABLE plans(job TEXT,day TEXT,PRIMARY KEY(job,day))")
                db.execute("CREATE TABLE occurrences(job TEXT,due INTEGER,status TEXT DEFAULT 'scheduled',reason TEXT,window_end INTEGER,deadline INTEGER,defer_count INTEGER DEFAULT 0,hook_reason TEXT,PRIMARY KEY(job,due))")
                db.execute("INSERT INTO plans VALUES (?,?)",(key,now.date().isoformat()))
                db.execute("INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)",(key,due,due+3600))
            store=Store(path)
            self.assertEqual(store.ensure_day(key,now,Daily(),random.Random(99)),[due])
            with store.tx() as db:
                self.assertEqual(db.execute("SELECT due,status,postpone_count,replacement_due FROM occurrences").fetchone(),(due,"scheduled",0,None))
            box=Outbox(root/"outbox.db")
            box.prepare("r","scope","rev","text",due+60)
            box.begin_send("r","scope","rev",due)
            box.confirm("r","original-receipt")
            box.mark_mirrored("r","original-receipt")
            with box.tx() as db:before=db.execute("SELECT * FROM outbox").fetchall()
            with Outbox(root/"outbox.db").tx() as db:self.assertEqual(db.execute("SELECT * FROM outbox").fetchall(),before)
