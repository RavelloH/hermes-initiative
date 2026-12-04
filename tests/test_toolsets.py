import json,unittest
from dataclasses import replace
from datetime import datetime,timezone
from unittest.mock import patch
from hermes_initiative.toolsets import selected_toolsets,checked_toolsets
from hermes_initiative.dispatch import Submission
from hermes_initiative.native_probe import register_dry_run

class ToolsetTests(unittest.TestCase):
    def test_explicit_only(self):
        self.assertEqual(selected_toolsets({}),[])
        self.assertEqual(selected_toolsets({"enabled_toolsets":[]}),[])
        self.assertEqual(selected_toolsets({"enabled_toolsets":["no_mcp"]}),["no_mcp"])
        self.assertEqual(selected_toolsets({"enabled_toolsets":["xumu_stickers","xumu_stickers"]}),["xumu_stickers"])
        self.assertEqual(checked_toolsets({"enabled_toolsets":["xumu_stickers"]},{}),["xumu_stickers","no_mcp"])
    def test_broad_or_direct_toolsets_refused(self):
        for invalid in ("all","*","initiative","terminal","messaging","cronjob","web","browser","initiative_cadence","hermes-cli","memory","bad name"):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                selected_toolsets({"enabled_toolsets":[invalid]})
        for invalid in (None,"xumu_stickers",{"xumu_stickers":True},[1]):
            with self.assertRaises(ValueError):selected_toolsets({"enabled_toolsets":invalid})
    def test_explicit_mcp_and_search(self):
        from cron.scheduler import _resolve_cron_enabled_toolsets
        cfg={"mcp_servers":{"recalloom":{"command":"fixture"},"other":{"command":"never"},"off":{"enabled":False,"command":"never"}}}
        for alias in ("recalloom","mcp-recalloom"):
            effective=checked_toolsets({"enabled_toolsets":["search",alias,"no_mcp"]},cfg)
            self.assertEqual(effective,["search","mcp-recalloom"])
            self.assertEqual(_resolve_cron_enabled_toolsets({"enabled_toolsets":effective},cfg),effective)
        self.assertEqual(checked_toolsets({"enabled_toolsets":["search"]},cfg),["search","no_mcp"])
        for bad in ("off","mcp-off","mcp-missing","mcp-terminal"):
            with self.assertRaises(ValueError):checked_toolsets({"enabled_toolsets":[bad]},cfg)
    def test_search_bundle_widened_refused(self):
        with patch.dict("tools.toolsets.TOOLSETS",{"search":{"tools":["web_search","web_extract"],"includes":[]}}):
            with self.assertRaises(ValueError):checked_toolsets({"enabled_toolsets":["search"]},{})
    def test_cadence_toolset_opt_in(self):
        from hermes_initiative.toolsets import effective_toolsets
        self.assertEqual(effective_toolsets({"cadence_autonomy":True},{}),["initiative_cadence","no_mcp"])
        self.assertEqual(effective_toolsets({},{}),[])
        cfg={"mcp_servers":{"recalloom":{"command":"fixture"}}}
        self.assertEqual(effective_toolsets({"cadence_autonomy":True,"enabled_toolsets":["recalloom"]},cfg),["initiative_cadence","mcp-recalloom"])
    def test_native_resolver_no_mcp(self):
        try:from cron.scheduler import _resolve_cron_enabled_toolsets
        except ImportError:self.skipTest("Hermes not installed")
        cfg={"mcp_servers":{"external":{"command":"fixture"}}}
        effective=checked_toolsets({"enabled_toolsets":["xumu_stickers"]},cfg)
        self.assertEqual(_resolve_cron_enabled_toolsets({"enabled_toolsets":effective},cfg),["xumu_stickers"])
    def test_native_request_and_prompt(self):
        now=datetime(2026,12,4,12,tzinfo=timezone.utc)
        stamp=int(now.timestamp())
        req=Submission("fixture","job",stamp,stamp+300,"rev","private-route",(),toolsets=("xumu_stickers","no_mcp"),target_platform="telegram")
        try:import cron.jobs
        except ImportError:self.skipTest("Hermes not installed")
        with patch("cron.jobs.list_jobs",return_value=[]),patch("cron.jobs.create_job",side_effect=lambda **kw:kw):
            result=register_dry_run(req,now=now)
        self.assertEqual(result["enabled_toolsets"],["xumu_stickers","no_mcp"])
        self.assertIn('eventual delivery platform is "telegram"',result["prompt"])
        self.assertNotIn("private-route",result["prompt"])
        self.assertEqual(result["deliver"],"local")
        self.assertFalse(result["attach_to_session"])
        self.assertIn("never send directly",result["prompt"])
