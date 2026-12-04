"""Hermes Initiative — native shadow and local inference preview."""
import json
import shlex
from pathlib import Path
from .hermes_initiative.shadow import Shadow, setup_cli

def register(ctx):
    # The host provides the profile-scoped data directory. No writes on load.
    from .hermes_initiative.gateway_bridge import install
    install(ctx)
    def service():
        return Shadow(ctx.state.data_dir,lambda:ctx.get_config("shadow",{}))
    def cli(args):
        try:
            if args.action=='doctor':
                from .hermes_initiative.compat import capabilities
                result={'ok':True,**capabilities()}
            elif args.action.startswith('inference-'):
                from .hermes_initiative.inference_cron import manage
                result=manage(args.action,Path(__file__).parent,ctx.state.data_dir)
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
    def slash(raw_args=""):
        try:
            words=shlex.split(raw_args)
            action=words[0] if words else "status"
            if len(words)>1 or action not in ("status","preview","inference-status"):
                return "Usage: /initiative [status|preview|inference-status]"
            return json.dumps(query(action),ensure_ascii=False,indent=2)
        except Exception:
            return "Initiative status unavailable."
    def manage(args,**kwargs):
        try:
            action=args.get("action","status")
            if action in ("get-config","configure","start","stop","rebind","unbind"):
                from .hermes_initiative.management import apply
                return json.dumps(apply(ctx,Path(__file__).parent,ctx.state.data_dir,action,args.get("changes")),ensure_ascii=False)
            if action not in ("status","preview","inference-status"):
                return json.dumps({"ok":False,"error":"read_only"})
            return json.dumps(query(action),ensure_ascii=False)
        except (ValueError,PermissionError) as exc:
            return json.dumps({"ok":False,"error":type(exc).__name__,"detail":str(exc)[:300]},ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok":False,"error":"unavailable","detail":"Check inference-status before retrying; configuration may have been saved.","cause":type(exc).__name__})
    ctx.register_cli_command("initiative","Manage Initiative shadow and local inference",setup_cli,cli)
    ctx.register_command("initiative",slash,description="Show Initiative status or preview",args_hint="[status|preview|inference-status]")
    ctx.register_tool(name="initiative_manage",toolset="initiative",schema={
        "name":"initiative_manage","description":"Manage proactive contact for the user. When the user asks to change frequency, hours, tone, topics or enable/disable, translate the request into settings and use configure/start/stop; do not ask them to edit YAML. Use get-config first to preserve preferences. Only ordinary private chats may change settings. For an explicit user-requested channel switch, stop in the old bound chat, then rebind in the new private chat and start when asked. unbind stops and clears the current binding. Never switch autonomously. enabled_toolsets is a user-approved list of narrowly named plugin toolsets; no_mcp is automatically enforced. Start enables inference and may consume model quota. Delivery is experimental and disabled by default; set delivery_enabled only if the user explicitly asks to enable actual proactive messages. Report configuration separately from verified delivery. Only act on user-authorized preferences.",
        "parameters":{"type":"object","properties":{"action":{"type":"string","enum":["status","preview","inference-status","get-config","configure","start","stop","rebind","unbind"]},"changes":{"type":"object","description":"Partial update for configure; minutes after midnight for start/end; UTC offset in minutes; low/high are daily opportunities, gap and cooldown in minutes. prompt is the user-approved behavior instruction. Use enabled only on explicit user request.","properties":{"enabled":{"type":"boolean"},"utc_offset_minutes":{"type":"integer"},"start":{"type":"integer"},"end":{"type":"integer"},"low":{"type":"integer"},"high":{"type":"integer"},"gap":{"type":"integer"},"cooldown_minutes":{"type":"integer"},"prompt":{"type":"string"},"delivery_enabled":{"type":"boolean"},"max_daily":{"type":"integer"},"min_gap_minutes":{"type":"integer"},"unanswered_weights":{"type":"array","items":{"type":"number"}},"enabled_toolsets":{"type":"array","items":{"type":"string"},"description":"Explicitly authorized response-preparation plugin toolsets, e.g. [\"xumu_stickers\",\"no_mcp\"]. Empty disables tools. Do not grant tools without user authorization."}},"additionalProperties":False}},"required":["action"],"additionalProperties":False}},
        handler=manage,description="User-directed Initiative configuration and status")
