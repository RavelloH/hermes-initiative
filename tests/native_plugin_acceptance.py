"""Install into a temporary profile and exercise actual plugin manager registration."""
import os,sys,json,shutil,subprocess,argparse,io
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import redirect_stdout

def child(root):
    home=Path(root)/"home"
    plugin=home/"plugins"/"initiative"
    plugin.mkdir(parents=True)
    source=Path(__file__).resolve().parents[1]
    for name in ("plugin.yaml","__init__.py","shadow_tick.py","inference_tick.py"):
        shutil.copy2(source/name,plugin/name)
    shutil.copytree(source/"hermes_initiative",plugin/"hermes_initiative",ignore=shutil.ignore_patterns("__pycache__"))
    for key in list(os.environ):
        if key.startswith(("HERMES_","_HERMES_")) or key.endswith(("_API_KEY","_TOKEN")):
            os.environ.pop(key,None)
    os.environ["HERMES_HOME"]=str(home)
    (home/"config.yaml").write_text("plugins:\n  enabled: [initiative]\n  entries:\n    initiative:\n      settings:\n        shadow:\n          enabled: false\n",encoding="utf8")
    from hermes_cli.plugins import get_plugin_manager
    manager=get_plugin_manager()
    try:
        manager.discover_and_load()
        entry=next(p for p in manager.list_plugins() if p["name"]=="initiative")
        print("plugin",entry)
        assert entry["enabled"],entry
        cli=manager._cli_commands["initiative"]
        parser=argparse.ArgumentParser()
        cli["setup_fn"](parser)
        buf=io.StringIO()
        with redirect_stdout(buf):
            cli["handler_fn"](parser.parse_args(["status"]))
        status=json.loads(buf.getvalue())
        assert status["mode"]=="shadow" and status["enabled"] is False
        with redirect_stdout(io.StringIO()) as tick:
            cli["handler_fn"](parser.parse_args(["tick"]))
        assert json.loads(tick.getvalue())["status"]=="disabled"
        slash=manager._plugin_commands["initiative"]["handler"]
        assert json.loads(slash("preview"))["sample_only"]
        assert "Usage:" in slash("tick")
        assert not list((home/"plugin-data").glob("*/shadow.db"))
        from tools.registry import registry
        tool=registry.get_entry("initiative_manage",scope=manager.scope_key)
        assert tool is not None
        assert json.loads(tool.handler({"action":"status"}))["mode"]=="shadow"
        assert json.loads(tool.handler({"action":"tick"}))["error"]=="read_only"
        print("PASS: installed plugin CLI, slash, read-only tool and disabled tick")
        # Enable only in this disposable profile. Direct config write simulates operator edit.
        from datetime import datetime, timezone
        now=datetime.now(timezone.utc)
        minute=now.hour*60+now.minute
        def configure(enabled=True,disabled=False):
            cfg={"plugins":{"enabled":["initiative"],"disabled":["initiative"] if disabled else [],
                "entries":{"initiative":{"settings":{"shadow":{"enabled":enabled,"utc_offset_minutes":0,
                    "start":minute,"end":minute+1,"low":1,"high":1,"gap":1}}}}}}
            (home/"config.yaml").write_text(json.dumps(cfg),encoding="utf8")
        configure()
        from cron import jobs,scheduler
        def invoke(action):
            with redirect_stdout(io.StringIO()) as buf:
                try:
                    cli["handler_fn"](parser.parse_args([action]))
                except SystemExit as exc:
                    raise AssertionError(f"{action}: {buf.getvalue()}") from exc
            return json.loads(buf.getvalue())
        first=invoke("shadow-install")
        second=invoke("shadow-install")
        assert first["job_id"]==second["job_id"] and second["existing"]
        job=jobs.get_job(first["job_id"])
        assert job["no_agent"] and job["deliver"]==job["failure_deliver"]=="local" and job["wrap_response"] is False
        result=scheduler.run_job(job)
        assert result[0] and result[2]=="[SILENT]",str(result)[:500]
        databases=list((home/"plugin-data").glob("*/shadow.db"))
        assert len(databases)==1,databases
        db=databases[0]
        status=invoke("status")
        assert status["counts"],status
        print("PASS: actual no_agent Cron executes installed shadow script and records plan silently")
        # Disabled plugin leaves residual checker inert, including after uninstall.
        configure(disabled=True)
        before=db.stat().st_mtime_ns
        result=scheduler.run_job(job)
        assert result[0] and result[2]=="[SILENT]",str(result)[:500]
        assert db.stat().st_mtime_ns==before
        print("PASS: disabled plugin prevents residual Cron from mutating shadow state")
        configure()
        assert invoke("shadow-remove")["removed"]
        assert jobs.get_job(first["job_id"]) is None
        print("PASS: explicit removal cleans up native shadow job")
        assert invoke("inference-status")["checker"]=="absent"
        try:
            invoke("inference-install")
        except AssertionError as exc:
            assert "opt-in" in str(exc)
        else:raise AssertionError("implicit enable")
        cfg=json.loads((home/"config.yaml").read_text(encoding="utf8"))
        cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]={"enabled":True,"binding":{"source":"telegram","chat_id":"fixture","user_id":"fixture","session_key":"fixture:lane"},"utc_offset_minutes":0,"start":minute,"end":minute+1,"low":1,"high":1,"gap":1}
        (home/"config.yaml").write_text(json.dumps(cfg),encoding="utf8")
        first=invoke("inference-install")
        assert invoke("inference-install")["job_id"]==first["job_id"]
        assert invoke("inference-status")["armed"]
        assert slash("inference-status").startswith("Initiative:")
        assert not json.loads(tool.handler({"action":"inference-status"}))["ok"]
        checker=jobs.get_job(first["job_id"])
        assert checker["no_agent"] and checker["deliver"]==checker["failure_deliver"]=="local"
        assert "Usage:" in slash("inference-install")
        assert json.loads(tool.handler({"action":"inference-install"}))["error"]=="read_only"
        # No valid conversation exists, so checker cannot submit an agent.
        result=scheduler.run_job(checker)
        assert result[0] and result[2]=="[SILENT]",str(result)[:500]
        assert invoke("inference-remove")["removed"]
        assert not invoke("inference-status")["armed"]
        assert jobs.get_job(first["job_id"]) is None
        # Stale worker retains a copy of removed checker; marker must deny it.
        result=scheduler.run_job(checker)
        assert result[0] and result[2]=="[SILENT]",str(result)[:500]
        assert not any(j["name"].startswith("initiative-") for j in jobs.list_jobs(include_disabled=True))
        print("PASS: opt-in install, native silent checker, remove and stale checker fence")
        assert not json.loads(tool.handler({"action":"configure","changes":{"prompt":"bad"}}))["ok"]
        from gateway.session_context import set_session_vars,clear_session_vars
        from persistence_assembly import open_persistence,profile_scope
        from persistence.conversation.sessions import NewSession
        with open_persistence(profile_scope(home=home),eager=True) as store:
            store.sessions.create(NewSession("fixture-main","telegram",session_key="fixture:lane",chat_id="fixture",chat_type="dm",user_id="fixture"))
        from ruamel.yaml import YAML
        y=YAML(typ="safe",pure=True)
        cfg=y.load((home/"config.yaml").read_text(encoding="utf8"))
        del cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]["binding"]
        gate_script=home/"fixture_gate.py"
        gate_script.write_text('print(\'{"decision":"skip"}\')',encoding="utf8")
        cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]["gate_hook"]={"script":str(gate_script),"on_error":"deny"}
        with (home/"config.yaml").open("w",encoding="utf8") as fp:y.dump(cfg,fp)
        tokens=set_session_vars(platform="telegram",chat_id="fixture",chat_type="dm",user_id="fixture",session_key="fixture:lane",session_id="fixture-main")
        try:
            def call(action,changes=None):
                args={"action":action}
                if changes is not None:args["changes"]=changes
                return json.loads(tool.handler(args))
            r=call("configure",{"enabled":False,"prompt":"CONTACT_PREFERENCE: ask about the day","cooldown_minutes":30})
            if not r["ok"]:
                print("fixture result",r,"fixture YAML",(home/"config.yaml").read_text(encoding="utf8")[:1600],flush=True)
            assert r["ok"],r
            assert call("get-config")["bound"] is True
            assert "gate_hook" not in call("get-config")["config"]
            assert not call("configure",{"gate_hook":{"on_error":"allow"}})["ok"]
            assert "gate_hook" not in r["config"]
            cadence=registry.get_entry("initiative_adjust_cadence",scope=manager.scope_key)
            assert cadence is not None
            assert not json.loads(cadence.handler({"action":"get"}))["ok"]
            saved=y.load((home/"config.yaml").read_text(encoding="utf8"))
            assert saved["plugins"]["entries"]["initiative"]["settings"]["inference"]["binding"]["chat_id"]=="fixture"
            assert saved["plugins"]["entries"]["initiative"]["settings"]["inference"]["gate_hook"]==cfg["plugins"]["entries"]["initiative"]["settings"]["inference"]["gate_hook"]
            assert saved["plugins"]["entries"]["initiative"]["settings"]["shadow"]==cfg["plugins"]["entries"]["initiative"]["settings"]["shadow"]
            assert call("get-config")["config"]["prompt"]=="CONTACT_PREFERENCE: ask about the day"
            assert call("get-config")["config"]["cooldown_minutes"]==30
            assert call("get-config")["effective_cadence_limits"]["high"]==[1,12]
            assert call("configure",{"cadence_limits":{"high":[1,6]}})["ok"]
            assert call("configure",{"cadence_limits":{"max_daily":[1,8]}})["ok"]
            grant=call("get-config")
            assert grant["config"]["cadence_limits"]=={"high":[1,6],"max_daily":[1,8]},grant
            assert grant["effective_cadence_limits"]["cooldown_minutes"]==[0,1440]
            assert not call("configure",{"cadence_limits":{"high":[1,13]}})["ok"]
            assert call("get-config")["config"]["cadence_limits"]==grant["config"]["cadence_limits"]
            assert not json.loads(cadence.handler({"action":"adjust","changes":{"cadence_limits":{"high":[1,12]}}}))["ok"]
            assert not call("configure",{"binding":{"chat_id":"other"}})["ok"]
            assert not call("configure",{"low":1000})["ok"]
            assert call("get-config")["config"]["prompt"]=="CONTACT_PREFERENCE: ask about the day"
            assert call("configure",{"enabled_toolsets":["web"]})["ok"]
            assert call("get-config")["config"]["enabled_toolsets"]==["web","no_mcp"]
            assert not call("configure",{"enabled_toolsets":["all"]})["ok"]
            assert not call("configure",{"enabled_toolsets":["unknown-fixture"]})["ok"]
            assert call("configure",{"run_timeout_seconds":900,"soft_timeout_seconds":600,"toolset_mode":"denylist","disabled_toolsets":["terminal"]})["ok"]
            assert not call("configure",{"soft_timeout_seconds":900})["ok"]
            assert call("get-config")["config"]["run_timeout_seconds"]==900
            assert call("get-config")["config"]["disabled_toolsets"]==["terminal"]
            assert call("configure",{"toolset_mode":"allowlist"})["ok"]
            assert call("start")["ok"]
            assert invoke("inference-status")["armed"]
            assert not call("rebind")["ok"]
            assert call("stop")["ok"]
            assert not invoke("inference-status")["armed"]
            assert call("get-config")["config"]["enabled"] is False
            print("PASS: private main Agent edits native settings, prompt, starts/stops; arbitrary binding rejected")
            with open_persistence(profile_scope(home=home),eager=True) as store:
                store.sessions.create(NewSession("fixture-other","discord",session_key="fixture:other",chat_id="other",chat_type="dm",user_id="other"))
            other=set_session_vars(platform="discord",chat_id="other",chat_type="dm",user_id="other",session_key="fixture:other",session_id="fixture-other")
            try:
                assert not call("configure",{"prompt":"wrong lane"})["ok"]
                assert not call("rebind")["ok"],"another lane must not seize ownership"
                assert not call("unbind")["ok"]
            finally:clear_session_vars(other)
            tokens=set_session_vars(platform="telegram",chat_id="fixture",chat_type="dm",user_id="fixture",session_key="fixture:lane",session_id="fixture-main")
            cleared=call("unbind")
            assert cleared["ok"],cleared
            assert not call("get-config")["bound"]
            clear_session_vars(tokens)
            other=set_session_vars(platform="discord",chat_id="other",chat_type="dm",user_id="other",session_key="fixture:other",session_id="fixture-other")
            try:
                switched=call("rebind")
                assert switched["ok"] and switched["bound_platform"]=="discord" and not switched["config"]["enabled"],switched
                assert switched["config"]["prompt"]=="CONTACT_PREFERENCE: ask about the day"
                assert switched["config"]["enabled_toolsets"]==["web","no_mcp"]
                assert call("start")["ok"]
                assert call("unbind")["ok"]
                assert not invoke("inference-status")["armed"]
                print("PASS: foreign lane denied, owner unbind, explicit rebind from empty state")
            finally:clear_session_vars(other)
        finally:clear_session_vars(tokens)
    finally:
        manager.unload()
    assert "initiative" not in manager._cli_commands
    assert "initiative" not in manager._plugin_commands
    assert registry.get_entry("initiative_manage",scope=manager.scope_key) is None
    assert registry.get_entry("initiative_adjust_cadence",scope=manager.scope_key) is None
    assert not manager.has_hook("transform_tool_result")
    print("PASS: native unload removes both tools, CLI and slash registrations")
if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--child":
        child(sys.argv[2])
    else:
        with TemporaryDirectory(prefix="initiative-plugin-") as root:
            result=subprocess.run([sys.executable,__file__,"--child",root],timeout=60,check=False)
            raise SystemExit(result.returncode)
