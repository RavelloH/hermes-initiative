"""Durable occurrence-to-native identity bridge, local-only development mode.

Never retry registration or submission after their intent was persisted.
Recovery observes only the exact bound job; multiple attempts are ambiguous.
Use a separate database from shadow and do not enable live delivery.
"""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import sqlite3
from .native_ledger import reconcile

@dataclass(frozen=True)
class Link:
    run: str
    name: str
    phase: str
    job_id: str | None
    execution_id: str | None

class Links:
    def __init__(self,path):
        self.path=str(path)
        with closing(sqlite3.connect(self.path,timeout=10)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS native_links(
              run TEXT PRIMARY KEY,name TEXT UNIQUE NOT NULL,scope TEXT NOT NULL,
              job TEXT NOT NULL,due INTEGER NOT NULL,revision TEXT NOT NULL,
              phase TEXT NOT NULL,job_id TEXT UNIQUE,execution_id TEXT UNIQUE)""")
    def reserve(self,scope,job,due,revision):
        if not all(isinstance(x,str) and x for x in (scope,job,revision)) or type(due) is not int:
            raise ValueError("invalid identity")
        run=hashlib.sha256(json.dumps([scope,job,due],ensure_ascii=False).encode()).hexdigest()
        name="initiative-"+run
        with closing(sqlite3.connect(self.path,timeout=10)) as db,db:
            db.execute("INSERT OR IGNORE INTO native_links VALUES (?,?,?,?,?,?,'reserved',NULL,NULL)",(run,name,scope,job,due,revision))
            row=db.execute("SELECT scope,job,due,revision FROM native_links WHERE run=?",(run,)).fetchone()
            if row!=(scope,job,due,revision):
                raise ValueError("occurrence identity conflict")
        return self.get(run)
    def get(self,run):
        with closing(sqlite3.connect(self.path,timeout=10)) as db:
            row=db.execute("SELECT run,name,phase,job_id,execution_id FROM native_links WHERE run=?",(run,)).fetchone()
        if row is None: raise KeyError(run)
        return Link(*row)
    def _step(self,run,before,after,field=None,value=None):
        with closing(sqlite3.connect(self.path,timeout=10)) as db,db:
            if field not in (None,"job_id","execution_id"):raise ValueError("invalid field")
            if field is None:
                return bool(db.execute("UPDATE native_links SET phase=? WHERE run=? AND phase=?",(after,run,before)).rowcount)
            if not isinstance(value,str) or not value:raise ValueError("invalid native ID")
            return bool(db.execute(f"UPDATE native_links SET phase=?,{field}=? WHERE run=? AND phase=? AND {field} IS NULL",(after,value,run,before)).rowcount)
    def begin_registration(self,run):
        return self._step(run,"reserved","registering")
    def bind_job(self,run,job_id):
        return self._step(run,"registering","registered","job_id",job_id)
    def begin_submission(self,run):
        return self._step(run,"registered","submitting")
    def observe(self,run,*,list_attempts=None,read_execution=None):
        link=self.get(run)
        if link.phase not in ("submitting","observed") or not link.job_id:
            return "unverified"
        if list_attempts is None:
            from cron.executions import list_executions
            list_attempts=lambda jid:list_executions(job_id=jid,limit=2)
        try:
            rows=list_attempts(link.job_id)
        except Exception:
            return "unavailable"
        if len(rows)!=1 or rows[0].get("job_id")!=link.job_id or not rows[0].get("id"):
            return "ambiguous" if rows else "unverified"
        eid=rows[0]["id"]
        if link.execution_id is None:
            self._step(run,"submitting","observed","execution_id",eid)
            link=self.get(run)
        if link.execution_id!=eid:
            return "identity_mismatch"
        return reconcile(link.job_id,eid,read=read_execution).state
