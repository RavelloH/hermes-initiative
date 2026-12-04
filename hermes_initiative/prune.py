"""Explicit operator cleanup of confirmed old, completed local-only runs.

Retains Initiative counters and identity ledger. Native remove_job deletes its
output files; never call for running, ambiguous, enabled or unrelated jobs.
"""
from contextlib import closing
from pathlib import Path
import re,sqlite3,time
from .native_links import Links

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
            if observe(run,jid,eid)!="completed_local":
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
