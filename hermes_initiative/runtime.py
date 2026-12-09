"""Guarded local-only runtime. Never sends messages. Not installed by default."""
from pathlib import Path
from datetime import datetime,timezone
import random,hashlib,json
from .shadow import settings
from .core import Store,Policy
from .native_activity import read_activity
from .native_history import linked_history,current_revision
from .native_links import Links
from .native_results import record_completed,totals
from .auto_native import arm_once
from .execution_guard import install_monitor

def config(home):
    from ruamel.yaml import YAML
    p=YAML(typ="safe",pure=True).load((Path(home)/"config.yaml").read_text(encoding="utf-8-sig")) or {}
    plugins=p.get("plugins",{})
    if "initiative" not in plugins.get("enabled",[]) or "initiative" in plugins.get("disabled",[]):
        return {}
    raw=plugins.get("entries",{}).get("initiative",{}).get("settings",{}).get("inference",{})
    if isinstance(raw,dict) and raw.get("binding")=="unbound":return {**raw,"binding":None}
    return raw

def job_key(tz,rule,binding):
    return "inference-"+hashlib.sha256(repr((tz,binding)).encode()).hexdigest()[:24]

def tick(home,namespace,*,clock=None,rng=None,require_installed=False):
    from contextlib import closing
    import sqlite3,re
    home=Path(home).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_-]+",namespace):raise ValueError("invalid namespace")
    root=home/"plugin-data"/namespace
    if root.resolve().parent!=(home/"plugin-data").resolve():raise ValueError("invalid data directory")
    if not root.exists() and config(home).get("enabled") is not True:
        return {"status":"disabled","revoked":0,"paused":0,"unverified":0}
    root.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(root/"runtime-lock.db",timeout=1,isolation_level=None)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            return {"status":"dispatcher_unavailable"}
        try:
            if require_installed and not (root/'inference-enabled').is_file():
                return {'status':'not_installed'}
            return _tick(home,namespace,clock=clock,rng=rng)
        finally:
            lock.rollback()

def _tick(home,namespace,*,clock=None,rng=None):
    raw=config(home)
    enabled,tz,rule=settings(raw)
    if not enabled:
        from .revocation import revoke_pending
        return {"status":"disabled",**revoke_pending(home,namespace)}
    from .channels import configured,enabled as group_enabled,group_activity,freeze as freeze_channels,available_scopes
    channels=configured(raw)
    binding=channels.primary
    defer_on_blocked=raw.get("defer_on_blocked",True)
    if type(defer_on_blocked) is not bool:raise ValueError("defer_on_blocked must be boolean")
    from .management import policy,fingerprint
    clock=clock or (lambda:datetime.now(timezone.utc))
    rng=rng or random.SystemRandom()
    now=clock().astimezone(tz)
    root=home/"plugin-data"/namespace
    if root.resolve().parent!=(home/"plugin-data").resolve():raise ValueError("invalid data directory")
    root.mkdir(parents=True,exist_ok=True)
    store=Store(root/"inference.db")
    links=Links(store.path)
    from .profile_schedule import ensure_key
    try:key=ensure_key(store,now)
    except RuntimeError:return {"status":"ambiguous_legacy_plan"}
    # Never resume old attempts after a restart; only reconcile native evidence.
    with store.tx() as db:
        stamp=int(now.timestamp())
        db.execute("UPDATE occurrences SET status='unknown',reason='claim_expired' WHERE status='claimed' AND deadline<?",(stamp,))
        if defer_on_blocked:
            db.execute("UPDATE occurrences SET status='skipped',reason='expired' WHERE status='scheduled' AND window_end<=?",(stamp,))
        else:
            db.execute("UPDATE occurrences SET status='skipped',reason='expired' WHERE status='scheduled' AND (due<? OR window_end<=?)",(stamp-59,stamp))
        runs=db.execute("""SELECT l.run FROM native_links l JOIN occurrences o ON l.job=o.job AND l.due=o.due
             WHERE l.phase IN ('submitting','observed') AND o.status IN ('claimed','unknown') ORDER BY o.due DESC LIMIT 32""").fetchall()
    for (run,) in runs:
        state=links.observe(run)
        if state=="completed_local":
            record_completed(links,run,home,finalize_occurrence=True)
        elif state in ("failed","cancelled"):
            if state=="failed" and defer_on_blocked:
                from .prepermit import replace_failed
                from cron.jobs import get_job
                try:
                    if replace_failed(store,run,now,rule,raw,native=get_job(links.get(run).job_id)):continue
                except Exception:pass # retain original terminal state if evidence is unavailable
            with store.tx() as db:
                db.execute("""UPDATE occurrences SET status=?,reason='native_terminal' WHERE status IN ('claimed','unknown')
                    AND (job,due)=(SELECT job,due FROM native_links WHERE run=?)""",(state,run))
    # Existing daily plan is adopted in place; no native run identity moves.
    store.ensure_day(key,now,rule,rng)
    # Maintenance is local and bounded; it cannot block scheduling if native
    # APIs are temporarily unavailable. Caller already holds runtime lock.
    if raw.get("auto_prune",True):
        from .prune import automatic_prune
        try:
            maintenance=automatic_prune(home,namespace,now=now.timestamp(),retention_days=raw.get("artifact_retention_days",7))
            if not maintenance.get("throttled"):
                with store.tx() as db:
                    db.execute("CREATE TABLE IF NOT EXISTS prune_summary(id INTEGER PRIMARY KEY CHECK(id=1),checked_at REAL NOT NULL,result TEXT NOT NULL)")
                    db.execute("INSERT OR REPLACE INTO prune_summary VALUES (1,?,?)",(now.timestamp(),json.dumps(maintenance)))
        except Exception as exc:
            with store.tx() as db:
                db.execute("CREATE TABLE IF NOT EXISTS prune_summary(id INTEGER PRIMARY KEY CHECK(id=1),checked_at REAL NOT NULL,result TEXT NOT NULL)")
                db.execute("INSERT OR REPLACE INTO prune_summary VALUES (1,?,?)",(now.timestamp(),json.dumps({"error":type(exc).__name__})))
    with store.tx() as db:
        if not db.execute("SELECT 1 FROM occurrences WHERE job=? AND status='scheduled' AND due BETWEEN ? AND ? LIMIT 1",(key,0 if defer_on_blocked else stamp-59,stamp)).fetchone():
            return {"status":"not_due"}
    def blocked(reason,not_before=None):
        if defer_on_blocked:
            return store.postpone_due(key,clock().astimezone(tz),rule,reason,policy(raw),not_before=not_before)
        return {"status":reason}
    from .cadence import autonomous_pause
    pause=max(raw.get("pause_until",0),autonomous_pause(store.path,raw,clock().timestamp()))
    if pause>clock().timestamp():
        return blocked("paused",pause)
    from .compat import require_inference
    try:require_inference(bool(raw.get("delivery_enabled")))
    except Exception:return blocked("runtime_unavailable")
    from .toolsets import effective_toolsets
    from ruamel.yaml import YAML
    toolsets=effective_toolsets(raw,YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {})
    # Prevent another job configuration from overlapping an in-flight claim.
    with store.tx() as db:
        inflight=bool(db.execute("SELECT 1 FROM occurrences WHERE status='claimed' LIMIT 1").fetchone())
        unresolved=False
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_permits'").fetchone():
            unresolved=bool(db.execute("""SELECT 1 FROM occurrences o JOIN native_links l ON l.job=o.job AND l.due=o.due
                  JOIN execution_permits p ON p.run=l.run WHERE o.status='unknown' LIMIT 1""").fetchone())
    if inflight:return blocked("inflight")
    if unresolved:return blocked("unresolved_inflight")
    def read_live_activity():
        if raw.get("delivery_enabled"):
            from .interaction import activity as contact_activity
            return contact_activity(home,binding,root,clock().astimezone(tz))
        return read_activity(home,binding)
    group=None
    try:
        if group_enabled(raw):
            eligible=None
            if raw.get("delivery_enabled"):
                eligible=available_scopes(store,fingerprint(raw),clock().timestamp())
                if not eligible:return blocked("channel_unavailable")
            group=group_activity(home,channels,root,clock().astimezone(tz),eligible=eligible)
            binding=group.target
            activity=group.activity
        else:activity=read_live_activity()
    except Exception:return blocked("activity_unavailable")
    from .dispatch import dispatch,BeforeSubmission
    def read_messages():
        messages=linked_history(home,channels,binding)
        if current_revision(home,binding)[1]!=activity.revision:raise RuntimeError("stale snapshot")
        return messages
    def submit(request):
        # Check live configuration and activity again before arming.
        try:
            if config(home)!=raw:raise RuntimeError("stale configuration")
            if group is not None:
                latest=group_activity(home,channels,root,clock().astimezone(tz),target=binding)
                if latest.revision!=group.revision or policy(raw).blocked(latest.activity,clock()):raise RuntimeError("stale linked activity")
            else:
                latest=read_live_activity()
                if latest.revision!=activity.revision or policy(raw).blocked(latest,clock()):raise RuntimeError("stale activity")
        except Exception as exc:
            raise BeforeSubmission("activity or configuration changed before registration") from exc
        def guard(run):
            from .cadence import freeze
            freeze(store,run,raw)
            if group is not None:freeze_channels(store,run,group)
            if raw.get("delivery_enabled"):
                from .bridge_intents import reserve_intent
                reserve_intent(store,run,raw)
            return install_monitor(home,namespace,run,expected_config=fingerprint(raw))
        a=arm_once(links,request,clock=clock,guard=guard)
        if a is None:raise RuntimeError("not armed")
    from .gate_hook import settings as hook_settings
    from .recent_contacts import read_recent
    def read_contacts():
        return read_recent(root/"outbox.db",channels.lanes if channels.context_scope=="linked_channels" else (binding,),activity.last_user_at)
    from .budget import timeouts
    hard,soft=timeouts(raw)
    return dispatch(store,key,now,activity,policy(raw),rng,binding.scope,read_messages,submit,grace=59,run_timeout=hard,soft_timeout=soft,prompt=raw.get("prompt",""),toolsets=toolsets,target_platform=binding.source,gate_hook=hook_settings(raw),rule=rule,clock=clock,defer_on_blocked=defer_on_blocked,read_contacts=read_contacts)
