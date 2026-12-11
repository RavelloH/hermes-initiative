import json,unittest
from dataclasses import replace
from datetime import datetime,timezone
from unittest.mock import patch
from hermes_initiative.toolsets import selected_toolsets,checked_toolsets
from hermes_initiative.dispatch import Submission
from hermes_initiative.native_probe import register_dry_run

class ToolsetTests(unittest.TestCase):
    def setUp(self):
        p=patch("tools.toolsets._get_plugin_toolset_keys",return_value={"xumu_stickers"})
        p.start()
        self.addCleanup(p.stop)
    def test_explicit_only(self):
        self.assertEqual(selected_toolsets({}),[])
        self.assertEqual(selected_toolsets({"enabled_toolsets":[]}),[])
        self.assertEqual(selected_toolsets({"enabled_toolsets":["no_mcp"]}),["no_mcp"])
        self.assertEqual(selected_toolsets({"enabled_toolsets":["xumu_stickers","xumu_stickers"]}),["xumu_stickers"])
        self.assertEqual(checked_toolsets({"enabled_toolsets":["xumu_stickers"]},{}),["xumu_stickers","no_mcp"])
    def test_broad_or_direct_toolsets_refused(self):
        for invalid in ("all","*","initiative","messaging","cronjob","clarify","initiative_cadence","hermes-cli","cronjob_tools","bad name"):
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

    def test_sticker_platform_hint(self):
        now=datetime(2026,12,4,12,tzinfo=timezone.utc)
        stamp=int(now.timestamp())
        for target in ("telegram","photon"):
            req=Submission("fixture","job",stamp,stamp+300,"rev","private-route",(),toolsets=("stickers","no_mcp"),target_platform=target)
            with patch("cron.jobs.list_jobs",return_value=[]),patch("cron.jobs.create_job",side_effect=lambda **kw:kw):
                result=register_dry_run(req,now=now)
                self.assertIn('sticker_search, explicitly set its platform argument to '+json.dumps(target),result["prompt"])
                self.assertEqual(result["deliver"],"local")
                self.assertNotIn("private-route",result["prompt"])
                self.assertIn("Copy the returned directive verbatim",result["prompt"])
                legacy=register_dry_run(replace(req,toolsets=("xumu_stickers",)),now=now)
                self.assertNotIn("sticker_search, explicitly",legacy["prompt"])

    def test_regular_tools_and_unknown(self):
        names=["terminal","file","web","skills","memory","browser","vision","code_execution","delegation"]
        self.assertEqual(checked_toolsets({"enabled_toolsets":names},{}),names+["no_mcp"])
        for n in ("unknown-fixture","cronjob_tools"):
            with self.assertRaises(ValueError):checked_toolsets({"enabled_toolsets":[n]},{})

    def test_denylist_mcp_exact_resolution(self):
        from hermes_initiative.toolsets import effective_toolsets
        from cron.scheduler import _resolve_cron_enabled_toolsets
        cfg={"platform_toolsets":{"cli":["web","terminal","file","memory","cronjob","clarify","xumu_stickers"]},"agent":{"disabled_toolsets":["file"]},"mcp_servers":{"recalloom":{"command":"fixture"},"other":{"command":"fixture"},"off":{"enabled":False}}}
        raw={"toolset_mode":"denylist","disabled_toolsets":["terminal","other"]}
        names=effective_toolsets(raw,cfg)
        self.assertIn("web",names)
        self.assertIn("memory",names)
        self.assertIn("mcp-recalloom",names)
        for name in ("terminal","file","cronjob","clarify","mcp-other","mcp-off","no_mcp"):
            self.assertNotIn(name,names)
        self.assertEqual(_resolve_cron_enabled_toolsets({"enabled_toolsets":names},cfg),names)
        names=effective_toolsets({**raw,"disabled_toolsets":["terminal","mcp-other","recalloom"]},cfg)
        self.assertIn("no_mcp",names)
        self.assertFalse(any(n.startswith("mcp-") for n in names))
        self.assertEqual(_resolve_cron_enabled_toolsets({"enabled_toolsets":names},cfg),[n for n in names if n!="no_mcp"])

    def test_invalid_mode_and_exclusions(self):
        for raw in ({"toolset_mode":"other"},{"disabled_toolsets":"web"},{"disabled_toolsets":[False]}):
            with self.assertRaises(ValueError):selected_toolsets(raw)

    def test_more_than_sixteen_registered_toolsets(self):
        names=["plugin_fixture_"+str(i) for i in range(24)]
        with patch("tools.toolsets._get_plugin_toolset_keys",return_value=set(names)):
            self.assertEqual(checked_toolsets({"enabled_toolsets":names},{}),names+["no_mcp"])

    def test_bound_platform_and_legacy_alias_exclusions(self):
        from hermes_initiative.toolsets import effective_toolsets
        cfg={"platform_toolsets":{"telegram":["web","memory","terminal","cronjob"],"cli":["file"]},"agent":{"disabled_toolsets":["memory"]}}
        raw={"toolset_mode":"denylist","binding":{"source":"telegram"},"disabled_toolsets":["terminal_tools"]}
        names=effective_toolsets(raw,cfg)
        self.assertIn("web",names)
        for name in ("memory","terminal","cronjob","file"):
            self.assertNotIn(name,names)
        self.assertIn("no_mcp",names)

    def test_nested_prohibited_bundle_even_before_plugin_discovery(self):
        with patch.dict("tools.toolsets.TOOLSETS",{"fixture_bundle":{"tools":["web_search"],"includes":["initiative"]}}):
            with self.assertRaises(ValueError):
                checked_toolsets({"enabled_toolsets":["fixture_bundle"]},{})
