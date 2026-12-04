import unittest
from types import SimpleNamespace
from hermes_initiative.native_history import visible_text

class VisibleTextTests(unittest.TestCase):
    def setUp(self):
        try:
            from persistence.core.conventions import RowVisibility
        except ImportError:
            self.skipTest("Hermes persistence is not installed")
        self.visibility=RowVisibility
    def row(self,**kw):
        fields=dict(role="assistant",content="hello",visibility=self.visibility.ACTIVE,
                    tool_calls=None,tool_name=None,tool_call_id=None,compressed_summary=False,
                    display_kind=None,display_metadata=None,platform_message_id=None,finish_reason="stop")
        fields.update(kw)
        return SimpleNamespace(**fields)
    def test_final_without_id(self):
        self.assertTrue(visible_text(self.row()))
        self.assertFalse(visible_text(self.row(finish_reason=None)))
    def test_tool_and_failed_excluded(self):
        for overrides in ({"tool_calls":[{}]},{"role":"tool"},{"display_kind":"failed_turn"},
                          {"compressed_summary":True},{"content":[{"type":"text","text":"x"}]},
                          {"content":" "},{"finish_reason":"length"}):
            self.assertFalse(visible_text(self.row(**overrides)))
    def test_user_requires_id(self):
        self.assertFalse(visible_text(self.row(role="user")))
        self.assertTrue(visible_text(self.row(role="user",platform_message_id="u1")))
    def test_receipt_confirmed_assistant(self):
        self.assertTrue(visible_text(self.row(finish_reason=None,platform_message_id="a1")))

    def test_real_gateway_metadata(self):
        from hermes_initiative.native_history import user_contact
        meta={"gateway_input_owner":"fixture","reply_expected":True,"submission_id":"fixture"}
        self.assertTrue(visible_text(self.row(role="user",platform_message_id="u1",display_metadata=meta)))
        self.assertTrue(visible_text(self.row(display_metadata={"reasoning_tokens":42})))
        self.assertTrue(visible_text(self.row(display_metadata=meta)))
        image=self.row(role="user",platform_message_id="u2",content=[{"type":"image_url","image_url":{"url":"fixture"}}],display_metadata={**meta,"typed_ask":True})
        self.assertTrue(user_contact(image))
        self.assertFalse(visible_text(image))
    def test_non_chat_metadata_fails_closed(self):
        from hermes_initiative.native_history import user_contact
        for key in ("notification_category","display_text","interrupted","model_only","compaction_inflight_task_restatement","withheld_prompt","unread_excerpt","error_surface","error","_queued_prompt","content_refused","unknown_internal_key"):
            row=self.row(role="user",platform_message_id="u1",display_metadata={"gateway_input_owner":"fixture",key:True})
            self.assertFalse(visible_text(row),key)
            self.assertFalse(user_contact(row),key)
        for meta in ("malformed",[],True):
            self.assertFalse(visible_text(self.row(display_metadata=meta)))
