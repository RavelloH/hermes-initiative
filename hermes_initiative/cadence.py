"""Bounded pacing changes by an exact, authorized Initiative Cron execution.

Pacing is not a permission grant. Existing occurrences and their delivery
policy are frozen; changed schedule sampling applies on the following day.
"""
import json
from pathlib import Path
from contextlib import closing
import sqlite3,time

FIELDS=frozenset(("start","end","low","high","gap","max_daily","min_gap_minutes","cooldown_minutes"))
DEFAULTS=dict(start=540,end=1410,low=2,high=4,gap=90,max_daily=4,min_gap_minutes=90,cooldown_minutes=15)
# Absolute ceilings for autonomous grants. The owner can narrow these per
# field; existing scheduling defaults remain unchanged.
LIMITS=dict(start=(0,1439),end=(1,1440),low=(1,12),high=(1,12),
            gap=(5,1440),max_daily=(1,12),min_gap_minutes=(5,1440),cooldown_minutes=(0,1440))

def limits(raw):
    custom=raw.get("cadence_limits",{})
    if not isinstance(custom,dict) or set(custom)-FIELDS:
        raise ValueError("invalid cadence_limits fields")
    result=dict(LIMITS)
    for k,bounds in custom.items():
        lo,hi=LIMITS[k]
        if not isinstance(bounds,(list,tuple)) or len(bounds)!=2 or any(type(v) is not int for v in bounds) or not lo<=bounds[0]<=bounds[1]<=hi:
            raise ValueError(f"cadence_limits.{k} must be an ordered integer pair within [{lo}, {hi}]")
        result[k]=tuple(bounds)
    return result

def values(raw):
    return {k:raw.get(k,v) for k,v in DEFAULTS.items()}

def validate_changes(raw,changes):
    from .shadow import settings
    from .management import policy
    if not isinstance(changes,dict) or not changes or set(changes)-FIELDS:
        raise ValueError("Only pacing fields can be changed")
    allowed=limits(raw)
    for k,v in changes.items():
        lo,hi=allowed[k]
        if type(v) is not int or not lo<=v<=hi:
            raise ValueError(f"{k} must be between {lo} and {hi}")
    proposed={**raw,**changes}
    settings(proposed)
    policy(proposed)
    return proposed

def freeze(store,run,raw):
    from .management import fingerprint
    payload=json.dumps(values(raw),sort_keys=True,separators=(",",":"))
    with store.tx() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS cadence_snapshots(
            run TEXT PRIMARY KEY, security_hash TEXT NOT NULL, pacing TEXT NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO cadence_snapshots VALUES (?,?,?)",(run,fingerprint(raw),payload))
        if db.execute("SELECT security_hash,pacing FROM cadence_snapshots WHERE run=?",(run,)).fetchone()!=(fingerprint(raw),payload):
            raise RuntimeError("cadence snapshot conflict")

def frozen_config(store,run,raw):
    from .management import fingerprint
    with store.tx() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cadence_snapshots'").fetchone():
            return raw
        row=db.execute("SELECT security_hash,pacing FROM cadence_snapshots WHERE run=?",(run,)).fetchone()
    if row is None:return raw # legacy intent hash will independently fail closed
    if row[0]!=fingerprint(raw):raise PermissionError("security configuration changed")
    pacing=json.loads(row[1])
    if set(pacing)!=FIELDS or any(type(v) is not int for v in pacing.values()):raise ValueError("invalid cadence snapshot")
    return {**raw,**pacing}

def authorized_run(ctx,home,data,raw,*,clock=time.time):
    from .management import fingerprint
    from .runtime import job_key
    from .shadow import settings
    from cron.executions import get_execution,list_executions
    from hermes_cli.config import get_hermes_home
    from hermes_cli.profiles import current_profile_name
    e=ctx.current_cron_execution()
    if e is None or ctx.in_delegated_child(include_subprocesses=True) or ctx.fork_origin():
        raise PermissionError("Initiative Cron execution required")
    if e.source=="direct" or not e.scheduled_instant or e.profile!=(current_profile_name("default") or "default"):
        raise PermissionError("Scheduled same-profile execution required")
    if Path(get_hermes_home()).resolve()!=home or data.parent!=(home/"plugin-data").resolve():
        raise PermissionError("Profile identity mismatch")
    if raw.get("enabled") is not True or raw.get("cadence_autonomy") is not True or not (data/"inference-enabled").is_file():
        raise PermissionError("Cadence autonomy disabled")
    from .channels import configured
    channels=configured(raw)
    binding=channels.primary
    _,tz,rule=settings(raw)
    path=data/"inference.db"
    if not path.is_file() or path.is_symlink():raise PermissionError("Missing execution ledger")
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        row=db.execute("""SELECT l.run,l.name,l.scope,l.job,l.phase,l.execution_id,o.status,o.deadline,
            s.security_hash
            FROM native_links l JOIN occurrences o ON l.job=o.job AND l.due=o.due
            JOIN execution_permits p ON p.run=l.run JOIN cadence_snapshots s ON s.run=l.run
            WHERE l.job_id=?""",(e.job_id,)).fetchone()
        if not row:raise PermissionError("No owned consumed permit")
        run,name,scope,job,phase,eid,status,deadline,security=row
        from datetime import datetime
        from .profile_schedule import read_key
        key=read_key(path,datetime.fromtimestamp(clock(),tz),job_key(tz,rule,binding))
        if name!=e.job_name or channels.by_scope(scope) is None or job!=key or phase not in ("submitting","observed") or eid not in (None,e.execution_id) or status!="claimed" or deadline is None or clock()>=deadline or security!=fingerprint(raw):
            raise PermissionError("Execution no longer authorized")
    attempts=list_executions(job_id=e.job_id,limit=2)
    native=get_execution(e.execution_id)
    if len(attempts)!=1 or attempts[0].get("id")!=e.execution_id or not native or native.get("id")!=e.execution_id or native.get("job_id")!=e.job_id or native.get("status")!="running":
        raise PermissionError("Native execution identity not verified")
    return run

def pause_limit(raw):
    value=raw.get("autonomous_pause_max_minutes",0)
    if type(value) is not int or not 0<=value<=1440:raise ValueError("invalid autonomous_pause_max_minutes")
    return value

def autonomous_pause(path,raw,now,*,except_run=None):
    if not raw.get("cadence_autonomy") or not pause_limit(raw):return 0
    if not Path(path).is_file():return 0
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='autonomous_pauses'").fetchone():return 0
        from .management import fingerprint
        row=db.execute("SELECT MAX(until_at) FROM autonomous_pauses WHERE until_at>? AND security_hash=? AND run<>?",(now,fingerprint(raw),except_run or "")).fetchone()
        return row[0] or 0

def apply(ctx,data,action,changes=None,*,authorize=authorized_run,clock=time.time):
    from .runtime import config
    from .management import fingerprint
    data=Path(data).resolve()
    home=data.parent.parent
    if not data.is_dir():raise PermissionError("No installed runtime")
    with closing(sqlite3.connect(data/"config-lock.db",timeout=5,isolation_level=None)) as lock,closing(sqlite3.connect(data/"runtime-lock.db",timeout=5,isolation_level=None)) as runtime:
        lock.execute("BEGIN IMMEDIATE")
        runtime.execute("BEGIN IMMEDIATE")
        raw=config(home)
        run=authorize(ctx,home,data,raw)
        if action=="get":
            if changes:raise ValueError("get does not accept changes")
            return {"ok":True,"cadence":values(raw),"limits":limits(raw),"schedule_effective":"next local day","autonomous_pause_max_minutes":pause_limit(raw)}
        if action=="pause":
            maximum=pause_limit(raw)
            if not isinstance(changes,dict) or set(changes)!={"minutes"} or type(changes["minutes"]) is not int or not 1<=changes["minutes"]<=maximum:
                raise ValueError("pause requires an explicitly authorized positive number of minutes")
            now=clock();until=now+changes["minutes"]*60
            with closing(sqlite3.connect(data/"inference.db",timeout=5,isolation_level=None)) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS autonomous_pauses(run TEXT PRIMARY KEY,security_hash TEXT NOT NULL,until_at REAL NOT NULL)")
                if not db.execute("INSERT OR IGNORE INTO autonomous_pauses VALUES (?,?,?)",(run,fingerprint(raw),until)).rowcount:
                    db.rollback()
                    raise PermissionError("Pause already requested for this run")
                db.commit()
            return {"ok":True,"pause_until":until,"current_run":"unchanged","owner_pause_unchanged":True}
        if action!="adjust":raise ValueError("unknown action")
        proposed=validate_changes(raw,changes)
        # At most one successful adjustment per exact run; no repeated escalation.
        with closing(sqlite3.connect(data/"inference.db",timeout=5,isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS cadence_adjustments(run TEXT PRIMARY KEY, changed_at REAL)")
            if not db.execute("INSERT OR IGNORE INTO cadence_adjustments VALUES (?,?)",(run,time.time())).rowcount:
                db.rollback()
                raise PermissionError("Cadence adjustment already used this run")
            db.commit()
        # Use native scoped settings API; never write routes, prompts or tool lists.
        ctx.set_config("inference",changes)
        saved=config(home)
        if saved!=proposed or fingerprint(saved)!=fingerprint(raw):
            raise RuntimeError("Cadence write not verified")
        return {"ok":True,"cadence":values(saved),"limits":limits(saved),"schedule_effective":"next local day","current_run":"unchanged"}
