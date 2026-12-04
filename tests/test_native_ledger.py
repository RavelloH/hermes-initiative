import unittest
from hermes_initiative.native_ledger import reconcile

class LedgerTests(unittest.TestCase):
    def probe(self,status,delivery=None,**overrides):
        row=dict(id="e",job_id="j",status=status,delivery_outcome=delivery)
        row.update(overrides)
        return reconcile("j","e",read=lambda _:row).state
    def test_local_completion(self):
        self.assertEqual(self.probe("completed","suppressed"),"completed_local")
    def test_no_delivery_assumption(self):
        self.assertEqual(self.probe("completed","delivered"),"delivery_unverified")
        self.assertEqual(self.probe("completed"),"delivery_unverified")
    def test_identity(self):
        self.assertEqual(self.probe("completed","suppressed",job_id="other"),"identity_mismatch")
        self.assertEqual(self.probe("completed","suppressed",id="other"),"identity_mismatch")
    def test_pending(self):
        for state in ("claimed","running"):
            self.assertEqual(self.probe(state),"inflight")
    def test_terminal(self):
        for state in ("failed","cancelled"):
            self.assertEqual(self.probe(state),state)
    def test_unverified(self):
        self.assertEqual(reconcile("j","e",read=lambda _:None).state,"unverified")
        self.assertEqual(self.probe("missed"),"unverified")
        def broken(_):raise OSError("unavailable")
        self.assertEqual(reconcile("j","e",read=broken).state,"unavailable")
