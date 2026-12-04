import unittest
from hermes_initiative.native_candidate import select_result
def saved(body):
    return {"result":{"completed":True,"failed":False,"final_response":body,"cron_result":[True,"diagnostic",body,None]}}
class CandidateTests(unittest.TestCase):
    def test_generated(self):
        self.assertEqual(select_result(saved("hello")).body,"hello")
    def test_silent(self):
        self.assertEqual(select_result(saved("[SILENT]")).status,"silent")
        self.assertEqual(select_result(saved(" ")).status,"silent")
    def test_mismatch(self):
        s=saved("hello");s["result"]["final_response"]="different"
        self.assertEqual(select_result(s).status,"unverified")
    def test_failure(self):
        s=saved("hello");s["result"]["failed"]=True
        self.assertEqual(select_result(s).status,"unverified")
    def test_oversize(self):
        self.assertEqual(select_result(saved("x"*65537)).status,"oversize")
    def test_unavailable(self):
        self.assertEqual(select_result(None).status,"unavailable")
