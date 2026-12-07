import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from hermes_initiative.outbox import Outbox
from hermes_initiative.recovery import resolve,unresolved
from hermes_initiative.native_delivery import encode_receipt
from hermes_initiative.native_response import RenderOutcome
from hermes_initiative.core import Store
from hermes_initiative.bridge_intents import reserve_intent

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.box=Outbox(self.root/"outbox.db");self.run="a"*64
        self.box.prepare(self.run,"scope","rev","body",100)
        self.box.begin_send(self.run,"scope","rev",1)
    def resolve(self,decision,**kw):
        return resolve(self.root,self.run,decision,reason="operator verified",now=300,**kw)
    def test_unknown_attested_without_fake_receipt(self):
        self.box.uncertain(self.run)
        self.assertEqual(self.resolve("confirmed",confirmed_at=90)["state"],"operator_confirmed")
        self.assertIsNone(self.box.begin_send(self.run,"scope","rev",50))
        with self.box.tx() as db:
            self.assertEqual(db.execute("SELECT state,confirmed_at,receipt FROM outbox").fetchone(),("operator_confirmed",90,None))
            self.assertEqual(db.execute("SELECT prior_state,resolution FROM recovery_audit").fetchone(),("unknown","confirmed"))
        self.assertEqual(unresolved(self.root/"outbox.db"),[])
    def test_unknown_blocks_other_routes_until_closed(self):
        self.box.uncertain(self.run)
        self.box.prepare("next","other","rev","new",999)
        self.assertIsNone(self.box.begin_send("next","other","rev",50))
        self.assertEqual(self.resolve("close")["state"],"operator_closed")
        self.assertEqual(self.box.begin_send("next","other","rev",300),"new")
        self.assertIsNone(self.box.begin_send(self.run,"scope","rev",50))
    def test_known_receipt_retained(self):
        receipt=encode_receipt("sid",RenderOutcome("confirmed",("mid",),"text",1))
        self.box.confirm(self.run,receipt)
        with self.box.tx() as db:db.execute("UPDATE outbox SET confirmed_at=90")
        self.assertEqual(self.resolve("retain-confirmed")["state"],"confirmed_unmirrored")
        with self.box.tx() as db:self.assertEqual(db.execute("SELECT receipt,confirmed_at FROM outbox").fetchone(),(receipt,90))
    def test_refuse_sending_armed_pending_and_unexpired(self):
        with self.assertRaises(PermissionError):self.resolve("close")
        self.box.uncertain(self.run)
        with self.assertRaises(PermissionError):resolve(self.root,self.run,"close",reason="test",now=150)
        (self.root/"inference-enabled").touch()
        with self.assertRaises(PermissionError):self.resolve("close")
        (self.root/"inference-enabled").unlink()
        store=Store(self.root/"inference.db")
        reserve_intent(store,self.run,{})
        with self.assertRaises(PermissionError):self.resolve("close")
    def test_legacy_audit_preserved(self):
        self.box.uncertain(self.run)
        with self.box.tx() as db:
            db.execute("CREATE TABLE operator_reconciliations(run TEXT PRIMARY KEY,method TEXT)")
            db.execute("INSERT INTO operator_reconciliations VALUES ('old','manual')")
        self.resolve("close")
        with self.box.tx() as db:self.assertEqual(db.execute("SELECT * FROM operator_reconciliations").fetchall(),[("old","manual")])
