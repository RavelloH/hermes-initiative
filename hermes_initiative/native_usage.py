"""Read model counters only from the exact native Cron execution's session.

Do not guess missing usage or count the main session. Multi-segment lineage
is intentionally unsupported until counter aggregation semantics are verified.
"""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class Usage:
    session_id: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    api_call_count: int

def select_usage(rows,job_id,execution_id):
    matches=[r for r in rows if r.cron_job_id==job_id and r.cron_execution_id==execution_id]
    if len(matches)!=1:return None
    entry=matches[0].entry
    s=entry.session
    if s.source!="cron" or s.ended_at is None or len(entry.lineage_ids)>1:
        return None
    counters=tuple(getattr(s,k) for k in ("input_tokens","output_tokens","cache_read_tokens","cache_write_tokens","api_call_count"))
    if any(type(n) is not int or n<0 for n in counters) or counters[-1]==0:
        return None
    return Usage(str(s.session_id),*counters)

def read_usage(home,job_id,execution_id):
    from persistence_assembly import open_persistence_reader
    from persistence.conversation.sessions import SessionWindow
    try:
        with open_persistence_reader(Path(home).resolve()) as db:
            rows=db.sessions.list_cron_job_runs(job_id,SessionWindow(limit=50))
            result=select_usage(rows,job_id,execution_id)
            if result is None:return None
            identity=db.sessions.cron_run_identity(result.session_id)
            if identity is None or (identity.cron_job_id,identity.cron_execution_id)!=(job_id,execution_id):
                return None
            return result
    except Exception:
        return None
