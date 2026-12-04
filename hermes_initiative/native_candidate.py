"""Read a completed local Cron result by its exact native execution identity.

Read only. The returned body is not authorized for delivery. In particular
the caller must still validate deadline, activity, ownership and policy.
"""
from dataclasses import dataclass
from .decision import silent_response
from pathlib import Path
from .native_ledger import reconcile

@dataclass(frozen=True)
class Candidate:
    status: str
    body: str = ""

def select_result(saved):
    if not isinstance(saved,dict) or not isinstance(saved.get("result"),dict):
        return Candidate("unavailable")
    r=saved["result"]
    value=r.get("cron_result")
    if r.get("failed") is not False or r.get("completed") is not True or not isinstance(value,(list,tuple)) or len(value)!=4 or value[0] is not True or value[3] or not isinstance(value[2],str) or r.get("final_response")!=value[2]:
        return Candidate("unverified")
    body=value[2]
    if silent_response(body):return Candidate("silent")
    if len(body.encode("utf8"))>65536:return Candidate("oversize")
    return Candidate("generated",body)

def read_candidate(home,links,run):
    from persistence_assembly import open_persistence_reader
    from persistence.authority.bindings import cron_request_id
    from persistence.authority.vocabulary import CRON_PRINCIPAL_ID
    try:
        link=links.get(run)
        if not link.job_id or not link.execution_id or link.phase!="observed":
            return Candidate("unverified")
        # Require exact unique execution evidence, not merely the latest job.
        if links.observe(run)!="completed_local":
            return Candidate("unverified")
        req=cron_request_id(link.job_id,link.execution_id)
        with open_persistence_reader(Path(home).resolve()) as db:
            rows=db.admissions.match(request_id=req,principal_id=CRON_PRINCIPAL_ID)
            if len(rows)!=1:return Candidate("unverified")
            row=rows[0]
            if row.request_id!=req or row.principal_id!=CRON_PRINCIPAL_ID or row.status!="terminal" or row.outcome!="completed":
                return Candidate("unverified")
            identity=db.sessions.cron_run_identity(row.target_session_id)
            if identity is None or (identity.cron_job_id,identity.cron_execution_id)!=(link.job_id,link.execution_id):
                return Candidate("unverified")
            result=db.admissions.settled_result(admission_id=row.admission_id)
            if result is None or result.record.admission_id!=row.admission_id or result.record.request_id!=req or result.record.outcome!="completed":
                return Candidate("unverified")
            return select_result(result.result)
    except Exception:
        return Candidate("unavailable")
