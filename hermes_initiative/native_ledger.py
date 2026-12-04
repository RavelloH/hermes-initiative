"""Read-only reconciliation boundary for native Cron execution records.

Do not submit or replay a job from this module. A completed suppressed run
is evidence of local completion, not proof that the model emitted a message.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class NativeOutcome:
    state: str
    execution_id: str
    delivery_outcome: str | None = None

def reconcile(job_id,execution_id,*,read=None):
    if not isinstance(job_id,str) or not job_id or not isinstance(execution_id,str) or not execution_id:
        raise ValueError("native identifiers required")
    if read is None:
        from cron.executions import get_execution
        read=get_execution
    try:
        row=read(execution_id)
    except Exception:
        return NativeOutcome("unavailable",execution_id)
    if row is None:
        return NativeOutcome("unverified",execution_id)
    if row.get("id")!=execution_id or row.get("job_id")!=job_id:
        return NativeOutcome("identity_mismatch",execution_id)
    status=row.get("status")
    delivery=row.get("delivery_outcome")
    if status in ("claimed","running"):
        return NativeOutcome("inflight",execution_id)
    if status=="completed" and delivery=="suppressed":
        return NativeOutcome("completed_local",execution_id,delivery)
    if status in ("failed","cancelled"):
        return NativeOutcome(status,execution_id,delivery)
    if status=="completed":
        return NativeOutcome("delivery_unverified",execution_id,delivery)
    return NativeOutcome("unverified",execution_id,delivery)
