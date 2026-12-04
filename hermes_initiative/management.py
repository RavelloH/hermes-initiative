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

EDITABLE={"enabled","utc_offset_minutes","start","end","low","high","gap","prompt","cooldown_minutes","delivery_enabled","max_daily","min_gap_minutes","unanswered_weights"}

def policy(raw):
    minutes=raw.get("cooldown_minutes",15)
    if type(minutes) is not int or not 0<=minutes<=1440:raise ValueError("cooldown_minutes must be 0..1440")
    cap=raw.get("max_daily",4)
    gap=raw.get("min_gap_minutes",90)
    weights=raw.get("unanswered_weights",[1,.6,.25,0])
    if type(cap) is not int or not 1<=cap<=24 or type(gap) is not int or not 0<=gap<=1440 or not isinstance(weights,list) or not 2<=len(weights)<=12 or any(type(w) not in (int,float) or not 0<=w<=1 for w in weights) or weights[-1]!=0:
        raise ValueError("invalid contact frequency policy")
    return Policy(cooldown=timedelta(minutes=minutes),min_gap=timedelta(minutes=gap),cap=cap,weights=tuple(weights))

def fingerprint(raw):
    return hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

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
        if raw.get("binding") is not None and parse_binding(raw["binding"])!=b:
            raise PermissionError("Initiative is bound to another private conversation")
        if action=="get-config":
            return {"ok":True,"config":{k:v for k,v in raw.items() if k in EDITABLE},"bound":bool(raw.get("binding"))}
        if action not in ("configure","start","stop"):raise ValueError("unknown action")
        if changes is None:changes={}
        if not isinstance(changes,dict) or set(changes)-EDITABLE:
            raise ValueError("Only Initiative scheduling and prompt settings are editable")
        if action!="configure" and changes:raise ValueError("Use configure for policy edits")
        proposed={**raw,**changes,"binding":asdict(b)}
        if action=="start":proposed["enabled"]=True
        if action=="stop":proposed["enabled"]=False
        settings(proposed)
        policy(proposed)
        if proposed.get("enabled"):
            from .compat import require_inference
            require_inference(bool(proposed.get("delivery_enabled")))
        # The upstream writer atomically updates only our own settings subtree.
        with closing(sqlite3.connect(data/'runtime-lock.db',timeout=10,isolation_level=None)) as runtime_lock:
            runtime_lock.execute('BEGIN IMMEDIATE')
            if config(home)!=raw:raise RuntimeError('Configuration changed; reload before editing')
            ctx.set_config('inference',proposed)
            if config(home)!=proposed:raise RuntimeError('Configuration write not verified')
            if proposed!=raw:
                from .revocation import revoke_pending
                revoke_pending(home,data.name)
        if proposed.get("enabled") is True:
            result=manage("inference-install",root,data)
        else:
            result=manage("inference-remove",root,data)
        return {**result,"config":{k:v for k,v in proposed.items() if k in EDITABLE},
                "delivery":"experimental opt-in configured" if proposed.get("delivery_enabled") and proposed.get("enabled") else "local inference only"}
