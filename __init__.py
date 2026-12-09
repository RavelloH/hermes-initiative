"""Hermes Initiative — native shadow and local inference preview."""
import json
import shlex
from pathlib import Path
from .hermes_initiative.shadow import Shadow, setup_cli

def register(ctx):
    # The host provides the profile-scoped data directory. No writes on load.
    from .hermes_initiative.gateway_bridge import install
    install(ctx)
    from .hermes_initiative.budget_hook import install as install_budget
    install_budget(ctx)
    def service():
        return Shadow(ctx.state.data_dir,lambda:ctx.get_config("shadow",{}))
    def cli(args):
        try:
            if args.action=='doctor':
                from .hermes_initiative.compat import capabilities
                result={'ok':True,**capabilities()}
            elif args.action.startswith('inference-'):
                from .hermes_initiative.inference_cron import manage
                result=manage(args.action,Path(__file__).parent,ctx.state.data_dir,recovery_args=args if args.action=='inference-recover' else None)
            elif args.action in ('shadow-install','shadow-remove'):
                from .hermes_initiative.shadow_cron import manage
                result=manage(args.action,Path(__file__).parent,ctx.state.data_dir,service().execute('status')['enabled'])
            else:
                result=service().execute(args.action)
        except Exception as exc:
            result={"ok":False,"error":type(exc).__name__,"detail":str(exc)[:300]}
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if not result.get("ok",False):
            raise SystemExit(1)
    def query(action):
        if action=="inference-status":
            from .hermes_initiative.inference_cron import status
            return status(Path(__file__).parent,ctx.state.data_dir)
        return service().execute(action)
    def slash(raw_args="",*,source=None,session_id=None,session_key=None,platform=None):
        try:
            words=shlex.split(raw_args)
            action=words[0] if words else "status"
            if action in ("link","join","confirm","cancel-link","channels","unlink","primary"):
                from .hermes_initiative.pairing import apply,source_binding
                if len(words)!=(2 if action in ("join","confirm","unlink","primary") else 1):
                    return "Usage: /initiative "+action+(" <code-or-channel-id>" if action in ("join","confirm","unlink","primary") else "")
                home=Path(ctx.state.data_dir).resolve().parent.parent
                b=source_binding(home,source,session_id,session_key,platform)
                return json.dumps(apply(ctx,Path(__file__).parent,ctx.state.data_dir,b,action,words[1] if len(words)==2 else None),ensure_ascii=False,indent=2)
            if len(words)>1 or action not in ("status","preview","inference-status"):
                return "Usage: /initiative [status|preview|inference-status]"
            if action=="inference-status":
                from .hermes_initiative.pairing import source_binding
                from .hermes_initiative.channels import configured
                from .hermes_initiative.runtime import config
                home=Path(ctx.state.data_dir).resolve().parent.parent
                raw=config(home)
                if raw.get("binding") is not None:
                    b=source_binding(home,source,session_id,session_key,platform)
                    if b not in configured(raw).lanes:raise PermissionError("authorized private chat required")
            return json.dumps(query(action),ensure_ascii=False,indent=2)
        except (ValueError,PermissionError) as exc:
            return "Initiative: "+str(exc)
        except Exception:
            return "Initiative unavailable; check configuration before retrying."
    def manage(args,**kwargs):
        try:
            action=args.get("action","status")
            if action in ("get-config","configure","start","stop","rebind","unbind"):
                from .hermes_initiative.management import apply
                return json.dumps(apply(ctx,Path(__file__).parent,ctx.state.data_dir,action,args.get("changes")),ensure_ascii=False)
            if action not in ("status","preview","inference-status"):
                return json.dumps({"ok":False,"error":"read_only"})
            if action=="inference-status":
                from .hermes_initiative.management import binding_for_turn
                from .hermes_initiative.channels import configured
                from .hermes_initiative.runtime import config
                home=Path(ctx.state.data_dir).resolve().parent.parent
                raw=config(home)
                if raw.get("binding") is not None and binding_for_turn(ctx,home) not in configured(raw).lanes:
                    raise PermissionError("authorized private chat required")
            return json.dumps(query(action),ensure_ascii=False)
        except (ValueError,PermissionError) as exc:
            return json.dumps({"ok":False,"error":type(exc).__name__,"detail":str(exc)[:300]},ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok":False,"error":"unavailable","detail":"Check inference-status before retrying; configuration may have been saved.","cause":type(exc).__name__})
    ctx.register_cli_command("initiative","Manage Initiative shadow and local inference",setup_cli,cli)
    ctx.register_command("initiative",slash,description="Show Initiative status or preview",args_hint="[status|preview|inference-status|link|join|confirm|channels|unlink|primary|cancel-link]")
    def adjust_cadence(args,**kwargs):
        try:
            from .hermes_initiative.cadence import apply
            return json.dumps(apply(ctx,ctx.state.data_dir,args.get("action","get"),args.get("changes")),ensure_ascii=False)
        except (ValueError,PermissionError) as exc:
            return json.dumps({"ok":False,"error":type(exc).__name__,"detail":str(exc)[:300]})
        except Exception as exc:
            return json.dumps({"ok":False,"error":type(exc).__name__})
    from .hermes_initiative.cadence import LIMITS
    ctx.register_tool(name="initiative_adjust_cadence",toolset="initiative_cadence",schema={
        "name":"initiative_adjust_cadence","description":"Only for the current authorized Initiative Cron execution. Read or adjust future contact pacing within user-authorized bounds; call get for the effective limits before adjusting. If explicitly granted, pause future opportunities using action pause and changes.minutes. At most one pacing adjustment and one explicitly granted pause per run. Cannot grant tools, change prompt, routing, enable delivery, or alter the current run. Today's sampled times are retained.",
        "parameters":{"type":"object","properties":{"action":{"type":"string","enum":["get","adjust","pause"]},"changes":{"type":"object","properties":{**{k:{"type":"integer","minimum":lo,"maximum":hi} for k,(lo,hi) in LIMITS.items()},"minutes":{"type":"integer","minimum":1,"maximum":1440}},"additionalProperties":False}},"required":["action"],"additionalProperties":False}},
        handler=adjust_cadence,description="Bounded autonomous pacing for owned Initiative Cron only",default_platforms=("cron",))
    ctx.register_tool(name="initiative_manage",toolset="initiative",schema={
        "name":"initiative_manage","description":"Manage proactive contact for the user. When the user asks to change frequency, hours, tone, topics or enable/disable, translate the request into settings and use configure/start/stop; do not ask them to edit YAML. Use get-config first to preserve preferences. Only ordinary private chats may change settings. For linking another channel, tell the user to run /initiative link in their primary chat, /initiative join CODE in the new private chat, then /initiative confirm CODE in the primary chat. These direct commands are required; never relay codes or modify routes through model tools. /initiative channels lists linked route IDs; /initiative primary ID changes owner, /initiative unlink ID removes a secondary. unbind stops and clears the current binding only when no secondaries remain. Auto delivery selects the latest verified inbound contact among authorized private routes; it never grants routes. Set delivery_mode to auto or fixed only on user request. toolset_mode selects explicit allowlist (default) or user-authorized denylist based on the main agent toolsets; disabled_toolsets adds exclusions. Never widen permissions without owner authorization. cadence_autonomy enables the separate bounded Cron pacing tool. cadence_limits contains owner-authorized integer ranges; only change these when the user explicitly requests a permission change, never on behalf of the Cron Agent. Start enables inference and may consume model quota. Delivery is experimental and disabled by default; set delivery_enabled only if the user explicitly asks to enable actual proactive messages. Report configuration separately from verified delivery. Only act on user-authorized preferences.",
        "parameters":{"type":"object","properties":{"action":{"type":"string","enum":["status","preview","inference-status","get-config","configure","start","stop","rebind","unbind"]},"changes":{"type":"object","description":"Partial update for configure; minutes after midnight for start/end; UTC offset in minutes; low/high are daily opportunities, gap and cooldown in minutes. prompt is the user-approved behavior instruction. Use enabled only on explicit user request.","properties":{"enabled":{"type":"boolean"},"utc_offset_minutes":{"type":"integer"},"start":{"type":"integer"},"end":{"type":"integer"},"low":{"type":"integer"},"high":{"type":"integer"},"gap":{"type":"integer"},"cooldown_minutes":{"type":"integer"},"prompt":{"type":"string"},"delivery_enabled":{"type":"boolean"},"max_daily":{"type":"integer"},"min_gap_minutes":{"type":"integer"},"unanswered_weights":{"type":["array","null"],"items":{"type":"number"}},"defer_on_blocked":{"type":"boolean"},"delivery_mode":{"type":"string","enum":["auto","fixed"]},"context_scope":{"type":"string","enum":["channel","linked_channels"]},"autonomous_pause_max_minutes":{"type":"integer","minimum":0,"maximum":1440,"description":"Explicit owner grant for autonomous temporary pauses; zero disables."},"pause_until":{"type":"integer","minimum":0,"description":"Owner-requested temporary pause until UTC Unix timestamp, 0 clears. No change to enabled or cadence."},"cadence_autonomy":{"type":"boolean","description":"Explicit user opt-in to bounded Cron pacing adjustments; no authority over security settings."},"cadence_limits":{"type":"object","description":"User-authorized partial updates of autonomous pacing ranges [minimum, maximum]. Never change these without explicit user authorization.","properties":{k:{"type":"array","items":{"type":"integer","minimum":lo,"maximum":hi},"minItems":2,"maxItems":2} for k,(lo,hi) in LIMITS.items()},"additionalProperties":False},"run_timeout_seconds":{"type":"integer","minimum":60,"maximum":3600},"soft_timeout_seconds":{"type":"integer","minimum":30,"maximum":3599},"toolset_mode":{"type":"string","enum":["allowlist","denylist"]},"disabled_toolsets":{"type":"array","items":{"type":"string"}},"enabled_toolsets":{"type":"array","items":{"type":"string"},"description":"Explicitly approved toolsets or enabled MCP services. Never grant tools without user authorization."}},"additionalProperties":False}},"required":["action"],"additionalProperties":False}},
        handler=manage,description="User-directed Initiative configuration and status")
