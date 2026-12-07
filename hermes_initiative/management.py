"""User-facing management using Hermes' native scoped settings writer."""
from dataclasses import asdict
from pathlib import Path
from contextlib import closing
import sqlite3
from .runtime import config
from .shadow import settings
from .native_history import Binding,_resolve_exact
from .native_activity import parse_binding
from .inference_cron import manage
from .core import Policy
from datetime import timedelta
import hashlib,json

EDITABLE={"enabled","utc_offset_minutes","start","end","low","high","gap","prompt","cooldown_minutes","delivery_enabled","max_daily","min_gap_minutes","unanswered_weights","enabled_toolsets","cadence_autonomy","cadence_limits","defer_on_blocked","delivery_mode","context_scope","pause_until","autonomous_pause_max_minutes"}

def policy(raw):
    if type(raw.get("defer_on_blocked",True)) is not bool:raise ValueError("defer_on_blocked must be boolean")
    minutes=raw.get("cooldown_minutes",15)
    if type(minutes) is not int or not 0<=minutes<=1440:raise ValueError("cooldown_minutes must be 0..1440")
    cap=raw.get("max_daily",4)
    gap=raw.get("min_gap_minutes",90)
    weights=raw.get("unanswered_weights")
    if type(cap) is not int or not 1<=cap<=24 or type(gap) is not int or not 0<=gap<=1440 or (weights is not None and (not isinstance(weights,list) or not 2<=len(weights)<=12 or any(type(w) not in (int,float) or not 0<=w<=1 for w in weights) or weights[-1]!=0)):
        raise ValueError("invalid contact frequency policy")
    return Policy(cooldown=timedelta(minutes=minutes),min_gap=timedelta(minutes=gap),cap=cap,weights=tuple(weights) if weights is not None else None)

def fingerprint(raw):
    """Fail closed on every non-pacing change, including unknown new fields."""
    from .cadence import FIELDS
    return hashlib.sha256(b"initiative-security-v2\x00"+json.dumps({k:v for k,v in raw.items() if k not in FIELDS},sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def binding_for_turn(ctx,home):
    from gateway.session_context import bound_session_env,bound_session_key
    from persistence_assembly import open_persistence_reader
    if ctx.current_cron_execution() is not None or ctx.in_delegated_child(include_subprocesses=True) or ctx.fork_origin() or ctx.turn_origin():
        raise PermissionError("Only an ordinary private chat can configure Initiative")
    env=lambda k:bound_session_env("HERMES_SESSION_"+k)
    if env("CHAT_TYPE") not in ("dm","private","direct") or env("PLATFORM") in ("","local","cron"):
        raise PermissionError("Private messaging session required")
    sid=env("ID")
    b=Binding(env("PLATFORM"),env("CHAT_ID"),env("USER_ID"),bound_session_key(),env("THREAD_ID") or None)
    if not all((sid,b.source,b.chat_id,b.user_id,b.session_key)):
        raise PermissionError("No bound private conversation")
    with open_persistence_reader(Path(home).resolve()) as db:
        if _resolve_exact(db,b)!=sid:raise PermissionError("Session identity mismatch")
    return b

def apply(ctx,root,data,action,changes=None,*,resolve=binding_for_turn):
    data=Path(data).resolve()
    home=data.parent.parent
    from hermes_cli.config import get_hermes_home
    if home!=Path(get_hermes_home()).resolve() or Path(root).resolve()!=home/"plugins"/"initiative":
        raise PermissionError("Profile identity mismatch")
    b=resolve(ctx,home)
    data.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(data/"config-lock.db",timeout=5,isolation_level=None)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        raw=config(home)
        previous=parse_binding(raw["binding"]) if raw.get("binding") is not None else None
        if previous is not None and previous!=b:
            if action!="rebind" or raw.get("enabled",False) is not False:
                raise PermissionError("Initiative is bound to another private conversation; stop it there first")
        if action=="rebind" and raw.get("enabled") is True:
            raise PermissionError("Stop Initiative before rebinding")
        from .cadence import limits
        if action=="get-config":
            return {"ok":True,"config":{k:v for k,v in raw.items() if k in EDITABLE},"effective_cadence_limits":limits(raw),"bound":bool(raw.get("binding")),"bound_platform":previous.source if previous else None}
        if action not in ("configure","start","stop","rebind","unbind"):raise ValueError("unknown action")
        if changes is None:changes={}
        if not isinstance(changes,dict) or set(changes)-EDITABLE:
            raise ValueError("Only Initiative scheduling and prompt settings are editable")
        if action!="configure" and changes:raise ValueError("Use configure for policy edits")
        proposed={**raw,**changes,"binding":asdict(b)}
        if previous is None and "delivery_mode" not in raw and "delivery_mode" not in changes:
            proposed["delivery_mode"]="auto"
        # Only the existing primary owner can manage settings. Additional
        # identities are explicitly operator-linked, not inferred from chat.
        if action in ("rebind","unbind") and raw.get("linked_channels"):
            raise PermissionError("Operator must remove linked channels before rebinding or unbinding")
        if "cadence_limits" in changes:
            # Native settings writer merges mappings. Resolve a partial
            # owner update explicitly, preserving other authorized ranges.
            limits({"cadence_limits":changes["cadence_limits"]})
            proposed["cadence_limits"]={**raw.get("cadence_limits",{}),**changes["cadence_limits"]}
        if action=="start":proposed["enabled"]=True
        if action in ("stop","rebind","unbind"):proposed["enabled"]=False
        if action=="unbind":proposed["binding"]=None
        # Never silently widen MCP tools, even if no_mcp was omitted.
        from .toolsets import checked_toolsets
        if "enabled_toolsets" in proposed and action in ("configure","start"):
            from ruamel.yaml import YAML
            cfg=YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {}
            proposed["enabled_toolsets"]=checked_toolsets(proposed,cfg)
        settings(proposed)
        policy(proposed)
        if proposed.get("enabled"):
            from .toolsets import effective_toolsets
            from ruamel.yaml import YAML
            effective_toolsets(proposed,YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {})
            from .compat import require_inference
            require_inference(bool(proposed.get("delivery_enabled")))
        # The upstream writer atomically updates only our own settings subtree.
        with closing(sqlite3.connect(data/'runtime-lock.db',timeout=10,isolation_level=None)) as runtime_lock:
            runtime_lock.execute('BEGIN IMMEDIATE')
            if config(home)!=raw:raise RuntimeError('Configuration changed; reload before editing')
            if action=='rebind' and previous is not None and previous!=b:
                # Replace the whole route, including any former topic/thread.
                # The old route is already stopped; a failed write leaves it unbound.
                ctx.set_config('inference.binding','unbound')
                if config(home).get('binding') is not None:raise RuntimeError('Old binding not cleared')
                from .revocation import revoke_pending
                revoke_pending(home,data.name)
            # Native config merge preserves old mappings for YAML null.
            # An explicit scalar replaces the route and retains no IDs.
            # Preserve operator-only fields via native partial merge, not by
            # passing them through the model-facing settings writer.
            stored={k:v for k,v in proposed.items() if k in EDITABLE or k=="binding"}
            if stored.get("binding") is None:stored["binding"]="unbound"
            ctx.set_config('inference',stored)
            if config(home)!=proposed:raise RuntimeError('Configuration write not verified')
            if proposed!=raw:
                from .revocation import revoke_pending
                revoke_pending(home,data.name)
        if proposed.get("enabled") is True:
            result=manage("inference-install",root,data)
        else:
            result=manage("inference-remove",root,data)
        return {**result,"config":{k:v for k,v in proposed.items() if k in EDITABLE},"effective_cadence_limits":limits(proposed),
                "bound":bool(proposed.get("binding")),"bound_platform":b.source if proposed.get("binding") else None,
                "delivery":"experimental opt-in configured" if proposed.get("delivery_enabled") and proposed.get("enabled") else "local inference only"}
