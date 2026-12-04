"""Persist only verified native usage and outcome, never chat content."""
from contextlib import closing
import sqlite3
from .native_usage import read_usage

def record_completed(links,run,home,*,usage_reader=read_usage,finalize_occurrence=False):
    if links.observe(run)!="completed_local":
        return False
    link=links.get(run)
    usage=usage_reader(home,link.job_id,link.execution_id)
    counters=(None,)*5 if usage is None else (usage.input_tokens,usage.output_tokens,
                  usage.cache_read_tokens,usage.cache_write_tokens,usage.api_call_count)
    with closing(sqlite3.connect(links.path,timeout=10)) as db,db:
        db.execute("""CREATE TABLE IF NOT EXISTS native_results(
            run TEXT PRIMARY KEY,execution_id TEXT UNIQUE NOT NULL,session_id TEXT,
            input_tokens INTEGER,output_tokens INTEGER,cache_read_tokens INTEGER,
            cache_write_tokens INTEGER,api_calls INTEGER)""")
        db.execute("""INSERT INTO native_results VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(run) DO UPDATE SET session_id=excluded.session_id,
            input_tokens=excluded.input_tokens,output_tokens=excluded.output_tokens,
            cache_read_tokens=excluded.cache_read_tokens,cache_write_tokens=excluded.cache_write_tokens,
            api_calls=excluded.api_calls WHERE native_results.execution_id=excluded.execution_id
            AND native_results.session_id IS NULL AND excluded.session_id IS NOT NULL""",
            (run,link.execution_id,None if usage is None else usage.session_id,*counters))
        if finalize_occurrence:
            row=db.execute("""SELECT l.job,l.due,o.status
                FROM native_links l JOIN occurrences o ON o.job=l.job AND o.due=l.due
                WHERE l.run=? AND l.execution_id=?""",(run,link.execution_id)).fetchone()
            if row is None or row[2] not in ("claimed","unknown","completed_local"):
                raise ValueError("missing or incompatible occurrence")
            db.execute("UPDATE occurrences SET status='completed_local',reason='native_confirmed' WHERE job=? AND due=? AND status IN ('claimed','unknown')",row[:2])
    return True

def totals(path):
    with closing(sqlite3.connect(path,timeout=10)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_results'").fetchone():
            return {"completed":0,"usage_known":0,"input_tokens":None,"output_tokens":None,
                    "cache_read_tokens":None,"cache_write_tokens":None,"api_calls":None}
        row=db.execute("SELECT count(*),count(session_id),sum(input_tokens),sum(output_tokens),sum(cache_read_tokens),sum(cache_write_tokens),sum(api_calls) FROM native_results").fetchone()
    return dict(zip(("completed","usage_known","input_tokens","output_tokens","cache_read_tokens","cache_write_tokens","api_calls"),row))
