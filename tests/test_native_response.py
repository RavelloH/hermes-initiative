import unittest
from types import SimpleNamespace as NS
from hermes_initiative.native_response import classify

def receipt(mid="1",**kwargs):
    values=dict(success=True,message_id=mid,continuation_message_ids=(),raw_response=None,link_fallback=False)
    values.update(kwargs)
    return NS(**values)

class ReceiptTests(unittest.TestCase):
    def test_full(self):
        self.assertEqual(classify([receipt("1"),receipt("2")],2).status,"confirmed")
    def test_split_order(self):
        self.assertEqual(classify([receipt("3",continuation_message_ids=("1","2"))],1).ids,("1","2","3"))
    def test_partial(self):
        self.assertEqual(classify([receipt(),receipt("2",success=False)],2).status,"partial_or_unknown")
    def test_missing_ids(self):
        self.assertEqual(classify([receipt(None)],1).status,"unknown")
    def test_batch_count(self):
        self.assertEqual(classify([receipt()],2).status,"partial_or_unknown")
    def test_fallback(self):
        self.assertEqual(classify([receipt(link_fallback=True)],1).status,"unknown")
    def test_overflow(self):
        self.assertEqual(classify([receipt(raw_response={"partial_overflow":True})],1).status,"unknown")
    def test_duplicate(self):
        self.assertEqual(classify([receipt(),receipt()],2).status,"partial_or_unknown")
    def test_empty(self):
        self.assertEqual(classify([],0).status,"unknown")

    def test_split_text_does_not_mask_missing_media(self):
        from hermes_initiative.native_response import Observer
        o=Observer(None)
        o.text="test"
        o.media_expected=1
        o.expected=2
        r=receipt("3",continuation_message_ids=("1","2"))
        o.results=[r]
        o.text_results=[r]
        self.assertEqual(o.outcome().status,"partial_or_unknown")
    def test_receipt_roundtrip(self):
        from hermes_initiative.native_delivery import encode_receipt,decode_receipt
        from hermes_initiative.native_response import RenderOutcome
        outcome=RenderOutcome("confirmed",("1","2"),"hello",2)
        self.assertEqual(decode_receipt(encode_receipt("session",outcome)),("session",outcome))
    def test_invalid_receipts(self):
        from hermes_initiative.native_delivery import encode_receipt,decode_receipt
        from hermes_initiative.native_response import RenderOutcome
        with self.assertRaises(ValueError):encode_receipt("s",RenderOutcome("unknown"))
        for outcome in (RenderOutcome("confirmed",("1","1"),"hello",2),RenderOutcome("confirmed",("1",),"hello",2)):
            with self.assertRaises(ValueError):decode_receipt(encode_receipt("s",outcome))
