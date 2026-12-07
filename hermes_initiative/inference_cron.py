"""Operator-only install/remove and read-only status for local inference."""
from pathlib import Path
from contextlib import closing
import sqlite3,re,sys,json
from .runtime import config
from .shadow import settings
from .native_activity import parse_binding
from .revocation import revoke_pending
from .native_results import totals

NAME="initiative-inference-check"
SCRIPT="initiative-inference.py"
MARKER="inference-enabled"

def _paths(root,data):
    from hermes_cli.config import get_hermes_home
    home=Path(get_hermes_home()).resolve()
    root=Path(root).resolve()
    data=Path(data).resolve()
    if root!=home/"plugins"/"initiative" or data.parent!=(home/"plugin-data").resolve() or not re.fullmatch(r"[A-Za-z0-9_-]+",data.name):
        raise ValueError("standard plugin installation required")
    return home,root,data

def owned(job):
    return (job.get("name")==NAME and job.get("script")==SCRIPT and job.get("no_agent") is True
            and job.get("deliver")==job.get("failure_deliver")=="local" and job.get("wrap_response") is False
            and job.get("attach_to_session") is False)

def status(root,data):
    from cron.jobs import list_jobs
    home,root,data=_paths(root,data)
    raw=config(home)
    enabled,tz,rule=settings(raw)
    matches=[j for j in list_jobs(include_disabled=True) if j.get("name")==NAME]
    result={"ok":True,"mode":"inference","configured":enabled,"armed":(data/MARKER).is_file(),
            "checker":"conflict" if len(matches)>1 or any(not owned(j) for j in matches) else
            ("enabled" if matches and matches[0].get("enabled") else "paused" if matches else "absent")}
    from .toolsets import effective_toolsets
    from ruamel.yaml import YAML
    result["delivery_configured"]=bool(raw.get("delivery_enabled"))
    result["bound_platform"]=(raw.get("binding") or {}).get("source")
    result["delivery_mode"]=raw.get("delivery_mode","fixed")
    result["linked_platforms"]=[x.get("source") for x in raw.get("linked_channels",[])]
    result["cadence_autonomy"]=raw.get("cadence_autonomy",False)
    from datetime import datetime,timezone
    now=datetime.now(timezone.utc).astimezone(tz)
    pause=raw.get("pause_until",0)
    result["pause_until"]=datetime.fromtimestamp(pause,tz).isoformat() if pause>now.timestamp() else None
    try:result["enabled_toolsets"]=effective_toolsets(raw,YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {})
    except ValueError as exc:result["toolset_error"]=str(exc)
    path=data/"inference.db"
    from .cadence import autonomous_pause
    auto_pause=autonomous_pause(path,raw,now.timestamp())
    result["autonomous_pause_until"]=datetime.fromtimestamp(auto_pause,tz).isoformat() if auto_pause else None
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            result["counts"]=dict(db.execute("SELECT status,count(*) FROM occurrences GROUP BY status"))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prune_summary'").fetchone():
                row=db.execute("SELECT checked_at,result FROM prune_summary WHERE id=1").fetchone()
                if row:result["artifact_maintenance"]={"checked_at":datetime.fromtimestamp(row[0],tz).isoformat(),**json.loads(row[1])}
        result["usage"]=totals(path)
        if raw.get("binding") is not None:
            from .runtime import job_key
            from .diagnostics import daily
            from .profile_schedule import read_key
            try:result["today"]=daily(path,read_key(path,now,job_key(tz,rule,parse_binding(raw["binding"]))),now)
            except RuntimeError:result["today_error"]="ambiguous_legacy_plan"
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bridge_intents'").fetchone():
                result["delivery_decisions"]=dict(db.execute("SELECT status,count(*) FROM bridge_intents GROUP BY status"))
    box=data/"outbox.db"
    if box.is_file():
        with closing(sqlite3.connect(box.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            result["outbox"]=dict(db.execute("SELECT state,count(*) FROM outbox GROUP BY state"))
    from .recovery import unresolved
    result["unresolved_runs"]=unresolved(box)
    if raw.get("binding") is not None:
        from .channels import configured,enabled as group_enabled
        from .diagnostics import contacts
        from .management import fingerprint
        eligible=None
        if raw.get("delivery_enabled") and group_enabled(raw):
            eligible=set()
            if path.is_file():
                with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='channel_availability'").fetchone():
                        stamp=now.timestamp()
                        eligible={r[0] for r in db.execute("SELECT scope FROM channel_availability WHERE security_hash=? AND checked_at BETWEEN ? AND ?",(fingerprint(raw),stamp-120,stamp))}
        result["interaction"]=contacts(box,configured(raw),now,eligible)
    return result

def manage(action,root,data,*,recovery_args=None):
    from cron.jobs import list_jobs,remove_job
    from cron.scheduler import create_job_with_scheduler_registration
    home,root,data=_paths(root,data)
    if action=="inference-status":return status(root,data)
    if action not in ("inference-install","inference-remove","inference-prune","inference-recover"):raise ValueError("unknown action")
    if action=="inference-install":
        raw=config(home)
        from .compat import require_inference
        require_inference(bool(raw.get("delivery_enabled")))
        enabled,_,_=settings(raw)
        if not enabled:raise ValueError("explicit inference.enabled opt-in required")
        parse_binding(raw.get("binding"))
        from .toolsets import effective_toolsets
        from ruamel.yaml import YAML
        effective_toolsets(raw,YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {})
    data.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(data/"runtime-lock.db",timeout=10,isolation_level=None)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        marker=data/MARKER
        matches=[j for j in list_jobs(include_disabled=True) if j.get("name")==NAME]
        if action=="inference-recover":
            if marker.exists() or matches:raise PermissionError("remove inference checker before recovery")
            from .recovery import resolve
            if recovery_args is None:raise ValueError("operator recovery arguments required")
            return resolve(data,recovery_args.run,recovery_args.resolution,reason=recovery_args.reason,confirmed_at=recovery_args.confirmed_at)
        if action=="inference-prune":
            if marker.exists() or matches:raise ValueError("remove inference checker before pruning")
            from .prune import prune
            return {"ok":True,"mode":"inference",**prune(home,data.name)}
        if action=="inference-remove":
            # Fence first, even if conflicting checker metadata prevents removal.
            marker.unlink(missing_ok=True)
            result=revoke_pending(home,data.name)
            if len(matches)>1 or any(not owned(j) for j in matches):
                return {"ok":False,"error":"conflicting checker",**result}
            removed=bool(matches and remove_job(matches[0]["id"]))
            return {"ok":True,"mode":"inference","removed":removed,**result}
        if len(matches)>1 or any(not owned(j) for j in matches):raise ValueError("conflicting checker")
        scripts=home/"scripts"
        scripts.mkdir(exist_ok=True)
        if scripts.resolve()!=scripts:raise ValueError("unexpected scripts directory")
        target=scripts/SCRIPT
        content=(root/"inference_tick.py").read_bytes().replace(b"__INITIATIVE_DATA_NAMESPACE__",data.name.encode("ascii"))
        if target.exists():
            if target.is_symlink() or target.read_bytes()!=content:raise ValueError("conflicting checker script")
        else:
            with target.open("xb") as fp:fp.write(content)
        if matches:
            job=matches[0]
            if not job.get("enabled"):raise ValueError("checker paused; remove before reinstall")
        else:
            job=create_job_with_scheduler_registration(prompt=None,schedule="* * * * *",name=NAME,script=SCRIPT,no_agent=True,
                           deliver="local",failure_deliver="local",attach_to_session=False,catch_up=False,
                           wrap_response=False,interpreter=sys.executable)
        # Activate only after checker registration succeeds. No implicit enable on load.
        if marker.is_symlink():raise ValueError("invalid marker")
        marker.touch(exist_ok=True)
        return {"ok":True,"mode":"inference","job_id":job["id"],"existing":bool(matches)}
