"""Durable delivery intent, distinct from a local-only inference result."""
from .management import fingerprint

def reserve_intent(store,run,raw):
    with store.tx() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS bridge_intents(
            run TEXT PRIMARY KEY,config_hash TEXT NOT NULL,status TEXT NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO bridge_intents VALUES (?,?,'pending')",(run,fingerprint(raw)))
        row=db.execute("SELECT config_hash,status FROM bridge_intents WHERE run=?",(run,)).fetchone()
        if row!=(fingerprint(raw),"pending"):raise RuntimeError("delivery intent conflict")

def finish_intent(store,run,status):
    with store.tx() as db:
        db.execute("UPDATE bridge_intents SET status=? WHERE run=? AND status='pending'",(status,run))

def pending(store):
    with store.tx() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bridge_intents'").fetchone():return []
        return db.execute("""SELECT i.run,i.config_hash,l.scope,l.revision,o.deadline,o.window_end,o.status
            FROM bridge_intents i JOIN native_links l ON i.run=l.run
            JOIN occurrences o ON o.job=l.job AND o.due=l.due
            WHERE i.status='pending' ORDER BY o.due LIMIT 16""").fetchall()
