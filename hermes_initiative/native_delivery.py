"""Owner-side delivery experiment; not registered or reachable from live runtime.

Requires externally established exact profile/lane ownership and a native turn
lease. Reuses normal Hermes rendering but does not yet fence native ledger retries.
"""
import json,time
from contextlib import nullcontext
from .decision import silent_response
from .native_response import RenderOutcome,render
from .native_mirror import mirror_confirmed
from .native_history import current_revision
from .core import delivery_decision

def encode_receipt(session_id,outcome):
    if not isinstance(outcome,RenderOutcome) or outcome.status!="confirmed" or not outcome.ids:
        raise ValueError("unconfirmed")
    return json.dumps({"v":1,"session_id":session_id,"ids":list(outcome.ids),"text":outcome.text,"expected":outcome.expected},ensure_ascii=False,sort_keys=True)

def decode_receipt(receipt):
    data=json.loads(receipt)
    if not isinstance(data,dict) or set(data)!={"v","session_id","ids","text","expected"} or data["v"]!=1:
        raise ValueError("invalid receipt")
    ids=data["ids"]
    expected=data["expected"]
    if not isinstance(data["session_id"],str) or not data["session_id"] or not isinstance(data["text"],str) or not isinstance(ids,list) or any(not isinstance(i,str) or not i.strip() for i in ids) or len(set(ids))!=len(ids) or type(expected) is not int or not 0<expected<=len(ids):
        raise ValueError("invalid receipt")
    return data["session_id"],RenderOutcome("confirmed",tuple(ids),data["text"],expected)

def sync(outbox,store,home,binding,*,run,revision,receipt,lease_holder):
    with outbox.tx() as db:
        row=db.execute('SELECT scope,revision,state,receipt FROM outbox WHERE run=?',(run,)).fetchone()
    if row is None or row[0]!=binding.scope or row[1]!=revision or row[2] not in ('delivered','mirrored') or row[3]!=receipt:
        return 'unverified_receipt'
    sid,outcome=decode_receipt(receipt)
    result=mirror_confirmed(store,home,binding,session_id=sid,revision=revision,run=run,outcome=outcome,lease_holder=lease_holder)
    if result in ("mirrored","already_mirrored","no_visible_text"):
        outbox.mark_mirrored(run,receipt)
        return result
    return "pending_mirror"

async def deliver(outbox,store,home,binding,*,run,session_id,snapshot,body,deadline,policy,clock,read_activity,adapter,lease_holder,source=None,no_replay=False,claim_lock=None):
    if silent_response(body):return "silent"
    outbox.prepare(run,binding.scope,snapshot.revision,body,deadline)
    try:
        # Serialize the last config/intent check and irreversible send claim
        # with operator stop and preference edits; never hold during network IO.
        with claim_lock() if claim_lock else nullcontext():
            latest=read_activity()
            now=clock()
            expiry=store.coordination.turn_lease_expires_at(session_id=session_id,holder=lease_holder)
            if expiry is None or expiry<=time.time() or current_revision(home,binding)!=(session_id,snapshot.revision) or delivery_decision(snapshot,latest,body,now,policy,deadline)!="ready":
                outbox.discard(run,binding.scope)
                return "stale"
            payload=outbox.begin_send(run,binding.scope,latest.revision,int(now.timestamp()))
    except Exception:
        outbox.discard(run,binding.scope)
        return "activity_unavailable"
    if payload is None:return "not_claimed"
    try:
        outcome=await render(adapter,binding,payload,source=source,no_replay=no_replay)
        if outcome.status!="confirmed":
            outbox.uncertain(run)
            return outcome.status
        receipt=encode_receipt(session_id,outcome)
        outbox.confirm(run,receipt)
    except Exception:
        outbox.uncertain(run)
        return "unknown"
    try:
        return sync(outbox,store,home,binding,run=run,revision=snapshot.revision,receipt=receipt,lease_holder=lease_holder)
    except Exception:
        return "pending_mirror"
