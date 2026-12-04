"""Controlled text delivery boundary. Adapters are injected, never discovered.

No direct network calls. Real Gateway integration must provide an exact bound
lane, trusted receipts, and an idempotent mirror adapter.
"""
from dataclasses import dataclass
from .decision import silent_response
from .core import delivery_decision

@dataclass(frozen=True)
class Receipt:
    scope: str
    message_id: str
    confirmed: bool

def deliver_text(outbox, *, run, scope, snapshot, body, deadline, policy,
                 clock, read_activity, send, mirror):
    """No Cron framing, no new thread, no main-agent invocation here.

    send(scope, body) must return a positive receipt for that exact lane.
    mirror(scope, run, body, receipt) must be idempotent and acknowledge success.
    The check/send gap is not atomic with user ingress.
    """
    if silent_response(body):
        return "silent"
    outbox.prepare(run,scope,snapshot.revision,body,deadline)
    try:
        latest=read_activity()
        now=clock()
        decision=delivery_decision(snapshot,latest,body,now,policy,deadline)
    except Exception:
        # An unavailable or invalid activity snapshot must not authorize delivery.
        outbox.discard(run,scope)
        return "activity_unavailable"
    if decision!="ready":
        outbox.discard(run,scope)
        return "stale"
    payload=outbox.begin_send(run,scope,latest.revision,int(now.timestamp()))
    if payload is None:
        return "not_claimed"
    try:
        result=send(scope,payload)
        if not isinstance(result,Receipt) or result.scope!=scope or not result.confirmed or not result.message_id:
            outbox.uncertain(run)
            return "unknown"
        outbox.confirm(run,result.message_id)
    except Exception:
        outbox.uncertain(run)
        return "unknown"
    try:
        if mirror(scope,run,payload,result.message_id) is not True:
            return "pending_mirror"
        outbox.mark_mirrored(run,result.message_id)
    except Exception:
        return "pending_mirror"
    return "mirrored"

def recover_mirrors(outbox,scope,mirror):
    """Recovery only retries history synchronization, never the external send."""
    completed=0
    for run,body,receipt in outbox.pending_mirror(scope):
        try:
            if mirror(scope,run,body,receipt) is True:
                outbox.mark_mirrored(run,receipt)
                completed+=1
        except Exception:
            continue
    return completed
