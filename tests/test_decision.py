import unittest
from datetime import datetime,timezone,timedelta
from hermes_initiative.decision import silent_response,CONTACT_INSTRUCTIONS
from hermes_initiative.native_candidate import select_result
from hermes_initiative.core import Activity,Policy,delivery_decision

class DecisionTests(unittest.TestCase):
    def test_control_tokens(self):
        for text in ("[SILENT]"," [silent] ","NO_REPLY","NO REPLY","静默","[沉默]","`[SILENT]`","[SILENT] Nothing relevant.","Nothing new.\n[SILENT]","[\u200bSILENT]",""):
            with self.subTest(text=text):
                self.assertTrue(silent_response(text))
                saved={"result":{"completed":True,"failed":False,"final_response":text,"cron_result":[True,"diagnostic",text,None]}}
                self.assertEqual(select_result(saved).status,"silent")
    def test_real_response(self):
        for text in ("Hey, how did your exam go?","I hope your afternoon is going well.","We discussed [SILENT] earlier; how is the project?","Silent mode works well."):
            self.assertFalse(silent_response(text),text)
    def test_final_guard(self):
        now=datetime(2026,12,4,12,tzinfo=timezone.utc)
        snap=Activity("rev")
        p=Policy(weights=(1,.6,.25,0))
        for act in (Activity("new"),Activity("rev",busy=True),Activity("rev",last_chat=now-timedelta(minutes=2)),Activity("rev",unanswered=3),Activity("rev",sent_today=4),Activity("rev",last_sent=now-timedelta(minutes=10)),Activity("rev",waiting=True)):
            self.assertEqual(delivery_decision(snap,act,"Hello",now,p),"stale")
        self.assertEqual(delivery_decision(snap,snap,"Hello",now,p,now.timestamp()-1),"stale")
        self.assertEqual(delivery_decision(snap,snap,"NO_REPLY",now,p),"silent")
        self.assertEqual(delivery_decision(snap,snap,"Hello",now,p),"ready")
    def test_prompt_contract(self):
        self.assertIn("no requirement to send",CONTACT_INSTRUCTIONS)
        self.assertIn("only the normal user-facing response",CONTACT_INSTRUCTIONS)
        self.assertNotIn("When uncertain, choose silence",CONTACT_INSTRUCTIONS)
        self.assertIn("the decision is yours",CONTACT_INSTRUCTIONS)
