"""Conservative pending-run revocation. Never cancel a consumed/in-flight model."""
from pathlib import Path
from contextlib import closing
import sqlite3,re

def revoke_pending(home,namespace,*,get_job=None,pause_job=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+",namespace):raise ValueError("invalid namespace")
    root=Path(home).resolve()/"plugin-data"/namespace
    path=root/"inference.db"
    if root.resolve().parent!=(Path(home).resolve()/"plugin-data").resolve() or path.is_symlink():
        raise ValueError("invalid data path")
    if not path.is_file():return {"revoked":0,"paused":0,"unverified":0}
    if get_job is None or pause_job is None:
        from cron import jobs
        get_job=get_job or jobs.get_job
        pause_job=pause_job or jobs.pause_job
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True,timeout=10,isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            db.execute("CREATE TABLE IF NOT EXISTS execution_permits(run TEXT PRIMARY KEY,consumed_at REAL NOT NULL)")
            # Fence the permit first, then attempt native pause. If native pause
            # fails or a worker already loaded the job, the monitor still denies.
            rows=db.execute("""SELECT l.run,l.name,l.job_id,o.job,o.due
                FROM native_links l JOIN occurrences o ON l.job=o.job AND l.due=o.due
                LEFT JOIN execution_permits p ON p.run=l.run
                WHERE p.run IS NULL AND (o.status='claimed' OR
                (o.status='cancelled' AND o.reason='operator_revoked'))""").fetchall()
            changed=db.execute("""UPDATE occurrences SET status='cancelled',reason='operator_revoked'
                WHERE status='claimed' AND NOT EXISTS (
                    SELECT 1 FROM native_links l JOIN execution_permits p ON p.run=l.run
                    WHERE l.job=occurrences.job AND l.due=occurrences.due)""").rowcount
            # A previously generated but unsent response must not become
            # deliverable again after a stop/start or a reverted preference.
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bridge_intents'").fetchone():
                db.execute("UPDATE bridge_intents SET status='revoked' WHERE status='pending'")
            db.commit()
        except BaseException:
            db.rollback()
            raise
    paused=unverified=0
    for run,name,jid,_,_ in rows:
        if not jid:
            unverified+=1
            continue
        try:
            native=get_job(jid)
            if native is None:continue
            if native.get("id")!=jid or native.get("name")!=name or native.get("monitor_script")!="initiative-guard-"+run+".py" or native.get("deliver")!="local" or native.get("failure_deliver")!="local":
                unverified+=1
                continue
            if not native.get("enabled"):continue
            result=pause_job(jid,reason="Initiative pending permit revoked")
            if result and not result.get("enabled"):paused+=1
            else:unverified+=1
        except Exception:
            unverified+=1
    return {"revoked":changed,"paused":paused,"unverified":unverified}
