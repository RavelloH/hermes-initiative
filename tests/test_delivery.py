import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from hermes_initiative.core import Activity, Policy
from hermes_initiative.outbox import Outbox
from hermes_initiative.delivery import Receipt, deliver_text, recover_mirrors

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out=Outbox(Path(temp.name)/"test.db")
        self.now=datetime(2026,12,4,tzinfo=timezone.utc)
        self.activity=Activity("v1")
        self.sent=[]
        self.mirrored=[]
    def send(self,scope,body):
        self.sent.append((scope,body))
        return Receipt(scope,"receipt-1",True)
    def mirror(self,scope,run,body,receipt):
        self.mirrored.append((scope,run,body,receipt))
        return True
    def run_delivery(self,**overrides):
        args=dict(run="r",scope="s",snapshot=self.activity,body="Hello there.",deadline=int(self.now.timestamp())+60,
                  policy=Policy(),clock=lambda:self.now,read_activity=lambda:self.activity,
                  send=self.send,mirror=self.mirror)
        args.update(overrides)
        return deliver_text(self.out,**args)
    def test_raw_body_exactly(self):
        self.assertEqual(self.run_delivery(),"mirrored")
        self.assertEqual(self.sent,[("s","Hello there.")])
        self.assertEqual(self.mirrored,[("s","r","Hello there.","receipt-1")])
        self.assertEqual(self.run_delivery(),"not_claimed")
        self.assertEqual(len(self.sent),1)
    def test_user_activity_invalidates(self):
        self.assertEqual(self.run_delivery(read_activity=lambda:Activity("v2")),"stale")
        self.assertEqual(self.sent,[])
        self.assertEqual(self.run_delivery(),"not_claimed")
    def test_silent(self):
        self.assertEqual(self.run_delivery(body="[SILENT]"),"silent")
        self.assertFalse(self.sent)
    def test_unverified_never_mirrors(self):
        self.assertEqual(self.run_delivery(send=lambda scope,body:Receipt(scope,"",True)),"unknown")
        self.assertFalse(self.mirrored)
        self.assertEqual(self.run_delivery(),"not_claimed")
        self.assertFalse(self.sent)
    def test_wrong_scope_receipt(self):
        self.assertEqual(self.run_delivery(send=lambda scope,body:Receipt("other","x",True)),"unknown")
        self.assertFalse(self.mirrored)
    def test_send_timeout_not_retried(self):
        def send(scope,body):
            self.sent.append((scope,body))
            raise TimeoutError()
        self.assertEqual(self.run_delivery(send=send),"unknown")
        self.assertEqual(self.run_delivery(),"not_claimed")
        self.assertEqual(len(self.sent),1)
    def test_mirror_recovery_and_lane_lock(self):
        self.assertEqual(self.run_delivery(mirror=lambda *a:False),"pending_mirror")
        self.assertEqual(self.run_delivery(run="r2"),"not_claimed")
        self.assertEqual(self.sent,[("s","Hello there.")])
        self.assertEqual(recover_mirrors(self.out,"s",self.mirror),1)
        self.assertEqual(recover_mirrors(self.out,"s",self.mirror),0)
        self.assertEqual(self.run_delivery(run="r2"),"mirrored")
        self.assertEqual(len(self.sent),2)
    def test_profile_lock_blocks_other_routes(self):
        self.assertEqual(self.run_delivery(mirror=lambda *a:False),"pending_mirror")
        self.assertEqual(self.run_delivery(run="r2",scope="other"),"not_claimed")
        self.assertEqual(recover_mirrors(self.out,"s",self.mirror),1)
        self.assertEqual(self.run_delivery(run="r2",scope="other"),"mirrored")
    def test_expiry(self):
        self.assertEqual(self.run_delivery(deadline=int(self.now.timestamp())-1),"stale")
        self.assertFalse(self.sent)

    def test_activity_read_failure_is_terminal(self):
        def broken():
            raise OSError('session store unavailable')
        self.assertEqual(self.run_delivery(read_activity=broken),'activity_unavailable')
        self.assertEqual(self.run_delivery(),'not_claimed')
        self.assertFalse(self.sent)
