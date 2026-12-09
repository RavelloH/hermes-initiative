"""Fail-closed native monitor gate. No model, no delivery, no raw Hermes DB writes."""
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
import sqlite3
import re
from .native_activity import read_activity
from .core import Policy

def permit(home,namespace,run,*,clock=None,activity_reader=read_activity,job_reader=None,expected_config=None):
    """Consume exactly one execution permit for a bound, current occurrence.

    Denial is an error exit in the monitor script, not a wakeAgent JSON result.
    A crash after consuming the permit cannot cause a second inference.
    """
    home=Path(home).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_-]+",namespace) or not re.fullmatch(r"[0-9a-f]{64}",run):
        return "identity"
    from ruamel.yaml import YAML
    cfg=YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {}
    plugins=cfg.get("plugins",{})
    if "initiative" not in plugins.get("enabled",[]) or "initiative" in plugins.get("disabled",[]):
        return "disabled"
    raw=plugins.get("entries",{}).get("initiative",{}).get("settings",{}).get("inference",{})
    if not isinstance(raw,dict) or raw.get("enabled") is not True:
        return "disabled"
    from .management import policy,fingerprint
    if expected_config is not None and fingerprint(raw)!=expected_config:return "configuration_changed"
    from .channels import configured,enabled as group_enabled,group_activity,verify
    channels=configured(raw)
    binding=channels.primary
    root=home/"plugin-data"/namespace
    path=root/"inference.db"
    if root.resolve().parent!=(home/"plugin-data").resolve() or not path.is_file() or path.is_symlink():
        return "missing"
    clock=clock or (lambda:datetime.now(timezone.utc))
    from .cadence import autonomous_pause
    if max(raw.get("pause_until",0),autonomous_pause(path,raw,clock().timestamp(),except_run=run))>clock().timestamp():return "paused"
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True,timeout=5)) as db:
        row=db.execute("""SELECT l.scope,l.revision,l.phase,l.job_id,o.status,o.due,o.deadline,o.window_end,l.job,l.name
          FROM native_links l JOIN occurrences o ON l.job=o.job AND l.due=o.due WHERE l.run=?""",(run,)).fetchone()
        if row is None:return "missing"
        scope,revision,phase,jid,status,due,deadline,window_end,job,name=row
        if job.startswith("inference-"):
            if not (root/"inference-enabled").is_file():return "not_installed"
            from .shadow import settings
            from .runtime import job_key
            _,tz,rule=settings(raw)
            from .profile_schedule import read_key
            if read_key(path,clock().astimezone(tz),job_key(tz,rule,binding))!=job:return "configuration_changed"
        from .toolsets import effective_toolsets
        try:
            expected_toolsets=effective_toolsets(raw,cfg)
        except Exception:
            return "configuration_changed"
        if job_reader is not None:
            native=job_reader(jid) if jid else None
            if not native or native.get("id")!=jid or native.get("name")!=name or native.get("monitor_script")!="initiative-guard-"+run+".py" or native.get("deliver")!="local" or native.get("failure_deliver")!="local" or native.get("attach_to_session") is not False or native.get("wrap_response") is not False or native.get("enabled_toolsets")!=expected_toolsets:
                return "native_identity"
        binding=channels.by_scope(scope)
        if binding is None or phase not in ("submitting","observed") or not jid or status!="claimed":
            return "identity"
        # Startup admission only: the running job retains its full execution deadline.
        def in_window():
            stamp=clock().timestamp()
            return deadline is not None and window_end is not None and due<=stamp<=min(deadline,due+240) and stamp<window_end
        if not in_window():return "expired"
        if group_enabled(raw):
            from .shadow import settings
            _,tz,_=settings(raw)
            group=group_activity(home,channels,root,clock().astimezone(tz),target=binding)
            if not verify(db,run,group):return "stale"
            activity=group.activity
        elif raw.get("delivery_enabled") and activity_reader is read_activity:
            from .interaction import activity as contact_activity
            from .shadow import settings
            _,tz,_=settings(raw)
            activity=contact_activity(home,binding,root,clock().astimezone(tz))
        else:activity=activity_reader(home,binding)
        if activity.revision!=revision:return "stale"
        if policy(raw).blocked(activity,clock()):return "busy_or_cooldown"
        if not in_window():return "expired"
        # Serialize the final permit with stop, route changes and delivery claims.
        # Expensive history reads above deliberately do not hold this lock.
        from .runtime import config
        with closing(sqlite3.connect(root/"runtime-lock.db",timeout=5,isolation_level=None)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            try:
                live=config(home)
                if live!=raw:return "configuration_changed"
                if job.startswith("inference-") and not (root/"inference-enabled").is_file():return "not_installed"
                if max(live.get("pause_until",0),autonomous_pause(path,live,clock().timestamp(),except_run=run))>clock().timestamp():return "paused"
                if not in_window():return "expired"
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS execution_permits(run TEXT PRIMARY KEY,consumed_at REAL NOT NULL)")
                    changed=db.execute("""INSERT OR IGNORE INTO execution_permits
                      SELECT l.run,? FROM native_links l JOIN occurrences o ON l.job=o.job AND l.due=o.due
                      WHERE l.run=? AND l.phase IN ('submitting','observed') AND o.status='claimed'
                      AND l.job_id=? AND l.scope=? AND l.revision=?""",(clock().timestamp(),run,jid,scope,revision)).rowcount
                return "allowed" if changed==1 else "consumed"
            finally:lock.rollback()


def install_monitor(home,namespace,run,*,expected_config=None):
    home=Path(home).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_-]+",namespace) or not re.fullmatch(r"[0-9a-f]{64}",run):
        raise ValueError("invalid identity")
    scripts=home/"scripts"
    scripts.mkdir(exist_ok=True)
    if scripts.resolve()!=scripts:raise ValueError("invalid scripts directory")
    name="initiative-guard-"+run+".py"
    content="""import os, sys
from pathlib import Path
home=Path(__file__).resolve().parent.parent
os.environ["HERMES_HOME"]=str(home)
root=home/"plugins"/"initiative"
if not (root/"plugin.yaml").is_file():
    raise SystemExit(2)
sys.path.insert(0,str(root))
try:
    from hermes_initiative.execution_guard import permit
    from cron.jobs import get_job
    verdict=permit(home,%r,%r,job_reader=get_job,expected_config=%r)
except Exception as exc:
    verdict="unavailable:"+type(exc).__name__
if verdict!="allowed":
    print("Initiative execution denied: "+verdict,file=sys.stderr)
    raise SystemExit(2)
print("Initiative execution authorized")
"""%(namespace,run,expected_config)
    with (scripts/name).open("x",encoding="utf8") as fp:fp.write(content)
    return name
