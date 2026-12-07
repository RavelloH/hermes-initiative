"""Explicit operator cleanup of confirmed old, completed local-only runs.

Retains Initiative counters and identity ledger. Native remove_job deletes its
output files; never call for running, ambiguous, enabled or unrelated jobs.
"""
from contextlib import closing
from pathlib import Path
import re,sqlite3,time
from .native_links import Links

def terminal_delivery(root,run):
    """Both manual and automatic removal use the same delivery fence."""
    for filename,table,query,allowed in (
        ("inference.db","bridge_intents","SELECT status FROM bridge_intents WHERE run=?",None),
        ("outbox.db","outbox","SELECT state FROM outbox WHERE run=?",{"mirrored","stale","operator_closed","operator_confirmed","confirmed_unmirrored"})):
        path=root/filename
        if path.is_symlink():return False
        if not path.is_file():continue
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():continue
            row=db.execute(query,(run,)).fetchone()
            if row and (row[0]=="pending" if allowed is None else row[0] not in allowed):return False
    return True

def prune(home,namespace,*,now=None,get_job=None,remove_job=None,observe=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+",namespace):raise ValueError("invalid namespace")
    home=Path(home).resolve()
    root=home/"plugin-data"/namespace
    path=root/"inference.db"
    if root.resolve().parent!=(home/"plugin-data").resolve() or path.is_symlink():
        raise ValueError("invalid data path")
    result={"removed":0,"retained":0,"missing":0}
    if not path.is_file():return result
    if (root/'inference-enabled').exists():raise ValueError('remove inference checker before pruning')
    if observe is None:
        links=Links(path)
        observe=lambda run,jid,eid:links.observe(run)
    if get_job is None or remove_job is None:
        from cron import jobs
        get_job=get_job or jobs.get_job
        remove_job=remove_job or jobs.remove_job
    cutoff=(time.time() if now is None else now)-7*86400
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        rows=db.execute("""SELECT l.run,l.name,l.job_id,l.execution_id FROM native_links l
            JOIN occurrences o ON l.job=o.job AND l.due=o.due
            WHERE o.status='completed_local' AND o.due<? AND l.phase='observed'
              AND l.job_id IS NOT NULL AND l.execution_id IS NOT NULL""",(cutoff,)).fetchall()
    for run,name,jid,eid in rows:
        try:
            if not re.fullmatch(r"[0-9a-f]{64}",run) or name!="initiative-"+run:
                result["retained"]+=1
                continue
            if not terminal_delivery(root,run) or observe(run,jid,eid)!="completed_local":
                result["retained"]+=1
                continue
            native=get_job(jid)
            if native is None:
                result["missing"]+=1
                continue
            if (native.get("id")!=jid or native.get("name")!=name or native.get("enabled") is not False
                or native.get("monitor_script")!="initiative-guard-"+run+".py"
                or native.get("deliver")!="local" or native.get("failure_deliver")!="local"
                or native.get("attach_to_session") is not False or native.get("enabled_toolsets")!=[]):
                result["retained"]+=1
                continue
            if remove_job(jid):result["removed"]+=1
            else:result["retained"]+=1
        except Exception:
            result["retained"]+=1
    return result


def automatic_prune(home,namespace,*,now=None,retention_days=7,get_job=None,remove_job=None,observe=None,list_jobs=None):
    """Bounded daily maintenance under the caller's runtime lock.

    Keep all local execution identity, usage and receipt records. Native output
    removal is allowed only after local completion and terminal delivery.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]+",namespace):raise ValueError("invalid namespace")
    if type(retention_days) is not int or not 1<=retention_days<=365:raise ValueError("invalid retention")
    home=Path(home).resolve()
    root=home/"plugin-data"/namespace
    path=root/"inference.db"
    if root.resolve().parent!=(home/"plugin-data").resolve() or path.is_symlink():raise ValueError("invalid path")
    result={"removed":0,"retained":0,"missing":0,"scripts":0}
    if not path.is_file():return result
    from .core import Store
    store=Store(path)
    stamp=time.time() if now is None else now
    with store.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS prune_maintenance(id INTEGER PRIMARY KEY CHECK(id=1),checked_at REAL NOT NULL)")
        last=db.execute("SELECT checked_at FROM prune_maintenance WHERE id=1").fetchone()
        if last and stamp-last[0]<86400:return {**result,"throttled":True}
        db.execute("INSERT OR REPLACE INTO prune_maintenance VALUES (1,?)",(stamp,))
        db.execute("CREATE TABLE IF NOT EXISTS pruned_artifacts(run TEXT PRIMARY KEY,pruned_at REAL NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS prune_attempts(run TEXT PRIMARY KEY,checked_at REAL NOT NULL)")
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"native_links","native_results"}<=tables:return result
        delivery_check="AND NOT EXISTS (SELECT 1 FROM bridge_intents b WHERE b.run=l.run AND b.status='pending')" if "bridge_intents" in tables else ""
        rows=db.execute(f"""SELECT l.run,l.name,l.job_id,l.execution_id FROM native_links l
          JOIN occurrences o ON l.job=o.job AND l.due=o.due
          JOIN native_results n ON n.run=l.run AND n.execution_id=l.execution_id
          LEFT JOIN prune_attempts a ON a.run=l.run
          WHERE o.status='completed_local' AND o.due<? AND l.phase='observed'
            AND l.job_id IS NOT NULL AND l.execution_id IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM pruned_artifacts p WHERE p.run=l.run)
            {delivery_check} ORDER BY COALESCE(a.checked_at,0),o.due LIMIT 16""",(stamp-retention_days*86400,)).fetchall()
    if not rows:return result
    if get_job is None or remove_job is None or list_jobs is None:
        from cron import jobs
        get_job=get_job or jobs.get_job
        remove_job=remove_job or jobs.remove_job
        list_jobs=list_jobs or (lambda:jobs.list_jobs(include_disabled=True))
    if observe is None:
        links=Links(path)
        observe=lambda run,jid,eid:links.observe(run)
    for run,name,jid,eid in rows:
        with store.tx() as db:
            db.execute("INSERT OR REPLACE INTO prune_attempts VALUES (?,?)",(run,stamp))
        try:
            if not re.fullmatch(r"[0-9a-f]{64}",run) or name!="initiative-"+run:raise ValueError("identity")
            if not terminal_delivery(root,run):raise ValueError("unresolved delivery")
            if observe(run,jid,eid)!="completed_local":raise ValueError("native completion unverified")
            native=get_job(jid)
            monitor="initiative-guard-"+run+".py"
            if native is not None:
                if (native.get("id")!=jid or native.get("name")!=name or native.get("enabled") is not False
                    or native.get("monitor_script")!=monitor or native.get("deliver")!="local"
                    or native.get("failure_deliver")!="local" or native.get("attach_to_session") is not False
                    or native.get("wrap_response") is not False):
                    raise ValueError("native job identity or state")
                if not remove_job(jid):raise RuntimeError("native remove not confirmed")
                result["removed"]+=1
            else:
                result["missing"]+=1
            # Only delete exact generated guards after verifying no remaining
            # native job references them. Never follow symlinks or delete dirs.
            if any(j.get("monitor_script")==monitor or j.get("script")==monitor for j in list_jobs()):
                raise RuntimeError("guard still referenced")
            scripts=home/"scripts"
            script=scripts/monitor
            if scripts.exists() and scripts.resolve()!=scripts:raise ValueError("scripts path")
            if script.is_symlink():raise ValueError("guard symlink")
            if script.is_file():
                # Check exact identity embedded by install_monitor; do not
                # unlink unrelated files even if their filename collides.
                body=script.read_text(encoding="utf8")
                if ("from hermes_initiative.execution_guard import permit" not in body
                    or repr(namespace) not in body or repr(run) not in body):
                    raise ValueError("guard identity")
                script.unlink()
                result["scripts"]+=1
            with store.tx() as db:
                db.execute("INSERT OR IGNORE INTO pruned_artifacts VALUES (?,?)",(run,stamp))
        except Exception:
            result["retained"]+=1
    return result
