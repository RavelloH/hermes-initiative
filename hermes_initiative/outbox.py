"""Durable dry-run delivery state machine. No network calls here."""
from contextlib import contextmanager
import sqlite3,time
from .decision import silent_response

class Outbox:
    def __init__(self,path):
        self.path=str(path)
        with self.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS outbox(
                run TEXT PRIMARY KEY, scope TEXT NOT NULL, revision TEXT NOT NULL,
                body TEXT NOT NULL, deadline INTEGER NOT NULL, state TEXT NOT NULL,
                receipt TEXT)""")
            if "confirmed_at" not in {r[1] for r in db.execute("PRAGMA table_info(outbox)")}:db.execute("ALTER TABLE outbox ADD COLUMN confirmed_at REAL")
    @contextmanager
    def tx(self):
        db=sqlite3.connect(self.path,timeout=10,isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def prepare(self,run,scope,revision,body,deadline):
        if not all((run,scope,revision)) or silent_response(body):
            raise ValueError("invalid delivery")
        with self.tx() as db:
            inserted=db.execute("INSERT OR IGNORE INTO outbox(run,scope,revision,body,deadline,state,receipt) VALUES (?,?,?,?,?,'prepared',NULL)",(run,scope,revision,body,deadline)).rowcount
            row=db.execute("SELECT scope,revision,body,deadline FROM outbox WHERE run=?",(run,)).fetchone()
            if row!=(scope,revision,body,deadline): raise ValueError("run identity conflict")
            return bool(inserted)

    def discard(self,run,scope):
        with self.tx() as db:
            db.execute("UPDATE outbox SET state='stale' WHERE run=? AND scope=? AND state='prepared'",(run,scope))

    def begin_send(self,run,scope,revision,now):
        with self.tx() as db:
            row=db.execute("SELECT scope,revision,body,deadline,state FROM outbox WHERE run=?",(run,)).fetchone()
            if not row or row[4]!="prepared": return None
            if row[0]!=scope or row[1]!=revision or now>row[3]:
                db.execute("UPDATE outbox SET state='stale' WHERE run=?",(run,))
                return None
            # Serialize sending per lane, including across different jobs. A confirmed
            # delivery awaiting mirror must be reconciled before another contact.
            if db.execute("SELECT 1 FROM outbox WHERE scope=? AND run<>? AND state IN ('sending','delivered') LIMIT 1",(scope,run)).fetchone():
                return None
            # State is committed before adapter may perform external side effect.
            db.execute("UPDATE outbox SET state='sending' WHERE run=?",(run,))
            return row[2]

    def confirm(self,run,receipt):
        if not receipt: raise ValueError("receipt required")
        with self.tx() as db:
            row=db.execute("SELECT state,receipt FROM outbox WHERE run=?",(run,)).fetchone()
            if row and row[0] in ("delivered","mirrored") and row[1]==receipt: return
            if not row or row[0] not in ("sending","unknown"): raise ValueError("invalid confirmation")
            db.execute("UPDATE outbox SET state='delivered',receipt=?,confirmed_at=? WHERE run=?",(receipt,time.time(),run))

    def uncertain(self,run):
        with self.tx() as db:
            db.execute("UPDATE outbox SET state='unknown' WHERE run=? AND state='sending'",(run,))

    def pending_mirror(self,scope):
        with self.tx() as db:
            return db.execute("SELECT run,body,receipt FROM outbox WHERE scope=? AND state='delivered' ORDER BY rowid",(scope,)).fetchall()

    def mark_mirrored(self,run,receipt):
        # External mirror adapter must itself deduplicate by run/receipt.
        with self.tx() as db:
            if not db.execute("UPDATE outbox SET state='mirrored' WHERE run=? AND receipt=? AND state IN ('delivered','mirrored')",(run,receipt)).rowcount:
                raise ValueError("not confirmed")
