"""Offline native acceptance for the budget hook and scheduler tool resolution.

Installs only into a disposable profile. No model call, tool side effect or
external delivery. Ledger timestamps simulate a run past the old five-minute
limit without waiting in real time.
"""
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime,timezone
import time


def main():
    with TemporaryDirectory(prefix="initiative-budget-") as temp:
        home=Path(temp).resolve()
        for key in list(os.environ):
            if key.startswith(("HERMES_","_HERMES_")) or key.endswith(("_API_KEY","_TOKEN")):
                os.environ.pop(key,None)
        os.environ["HERMES_HOME"]=str(home)
        run(home)


def run(home):
    source=Path(__file__).resolve().parents[1]
    root=home/"plugins"/"initiative"
    root.mkdir(parents=True)
    for name in ("plugin.yaml","__init__.py","shadow_tick.py","inference_tick.py"):
        shutil.copy2(source/name,root/name)
    shutil.copytree(source/"hermes_initiative",root/"hermes_initiative",ignore=shutil.ignore_patterns("__pycache__"))
    raw={"enabled":True,"toolset_mode":"denylist","disabled_toolsets":["terminal","other"]}
    cfg={"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":raw}}}},
         "platform_toolsets":{"cli":["web","terminal","file","memory","cronjob","clarify"]},
         "agent":{"disabled_toolsets":["file"]},"mcp_servers":{"recalloom":{"command":"fixture-not-executed"},"other":{"command":"fixture-not-executed"}}}
    (home/"config.yaml").write_text(json.dumps(cfg),encoding="utf-8")
    from hermes_cli.config import get_hermes_home
    from hermes_cli.plugins import get_plugin_manager
    from hermes_cli.plugins_state import PluginState
    from cron.execution_identity import enter_cron_execution,exit_cron_execution
    from cron.jobs import get_job,remove_job
    from cron.scheduler import _resolve_cron_enabled_toolsets
    from tools.calls import _apply_transform_tool_result_hook
    from tools.context import CallIds
    from tools.toolsets import _select_tool_names
    from hermes_initiative.core import Store,Activity,Policy,delivery_decision
    from hermes_initiative.dispatch import Submission
    from hermes_initiative.native_probe import register_dry_run
    from hermes_initiative.native_links import Links
    from hermes_initiative.toolsets import effective_toolsets
    assert Path(get_hermes_home()).resolve()==home
    manager=get_plugin_manager()
    try:
        manager.discover_and_load()
        assert manager.has_hook("transform_tool_result"),[p for p in manager.list_plugins() if p["name"]=="initiative"]
        toolsets=effective_toolsets(raw,cfg)
        assert set(toolsets)=={"web","memory","mcp-recalloom"},toolsets
        assert _resolve_cron_enabled_toolsets({"enabled_toolsets":toolsets},cfg)==toolsets
        excluded=effective_toolsets({**raw,"disabled_toolsets":["terminal","recalloom","other"]},cfg)
        assert set(excluded)=={"web","memory","no_mcp"},excluded
        assert set(_resolve_cron_enabled_toolsets({"enabled_toolsets":excluded},cfg))=={"web","memory"}
        tools=_select_tool_names(excluded,[],True)
        assert "web_search" in tools and "memory" in tools
        assert not {"terminal","cronjob_manage","clarify","initiative_manage","send_message"} & tools
        print("PASS native resolver and actual built-in tool selection; MCP subset and no_mcp")
        data=PluginState("initiative").data_dir
        data.mkdir(parents=True,exist_ok=True)
        store=Store(data/"inference.db")
        links=Links(store.path)
        stamp=int(time.time())
        due=stamp-360
        deadline=due+720
        with store.tx() as db:
            db.execute("INSERT INTO occurrences(job,due,status,deadline,window_end) VALUES (?,?,?,?,?)",("fixture",due,"claimed",deadline,deadline+60))
        link=links.reserve("fixture-scope","fixture",due,"revision")
        assert links.begin_registration(link.run)
        local=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat()
        req=Submission(link.name,"fixture",due,deadline,"revision","fixture-scope",(),toolsets=tuple(toolsets),interaction={"local_time":local(due),"soft_deadline":local(due+540),"deadline":local(deadline),"run_timeout_seconds":720,"soft_timeout_seconds":540})
        native=register_dry_run(req)
        try:
            job=get_job(native["id"])
            assert job["deliver"]==job["failure_deliver"]=="local" and job["enabled"] is False
            assert job["enabled_toolsets"]==toolsets
            assert local(deadline) in job["prompt"] and local(due+540) in job["prompt"]
            assert links.bind_job(link.run,job["id"]) and links.begin_submission(link.run)
            def transform(result):
                return _apply_transform_tool_result_hook("web_search",{},result,1,CallIds())
            assert transform("fixture")=="fixture"
            record={"source":"builtin","started_at":local(due),"scheduled_instant":local(due)}
            token=enter_cron_execution({**job,"name":"ordinary-cron"},"other-execution",record)
            try:assert transform("fixture")=="fixture"
            finally:exit_cron_execution(token)
            token=enter_cron_execution(job,"fixture-execution",record)
            try:
                assert transform("fixture")=="fixture","six-minute run must not warn early"
                with store.tx() as db:
                    db.execute("UPDATE occurrences SET deadline=? WHERE job='fixture'",(stamp+170,))
                payload={"image":"fixture"}
                assert transform(payload) is payload
                assert "Initiative 时间提醒" in transform("fixture")
                assert transform("fixture")=="fixture"
                with store.tx() as db:
                    db.execute("UPDATE occurrences SET deadline=? WHERE job='fixture'",(stamp+80,))
                warning=transform("fixture")
                assert "Initiative 紧急收尾提醒" in warning and "1.5" in warning,warning
                assert transform("fixture")=="fixture"
                assert not json.loads(__import__("tools.registry",fromlist=["registry"]).registry.get_entry("initiative_manage",scope=manager.scope_key).handler({"action":"configure","changes":{"toolset_mode":"allowlist"}}))["ok"]
            finally:exit_cron_execution(token)
            assert transform("fixture")=="fixture"
            now=datetime.now(timezone.utc)
            act=Activity("revision")
            assert delivery_decision(act,act,"fixture",now,Policy(),stamp+120)=="ready"
            assert delivery_decision(act,act,"fixture",now,Policy(),stamp-1)=="stale"
            print("PASS installed hook via native transform call and Cron ContextVar; six-minute run, two tiers, multimodal, scope and management fence")
            print("PASS native local-only registration, time anchors and stale delivery decision")
        finally:
            assert remove_job(native["id"])
    finally:
        manager.unload()
    assert not manager.has_hook("transform_tool_result")
    print("PASS plugin unload removes hook; no external calls or model invocation")


if __name__=="__main__":
    main()
