"""Owner-side history mirror prototype, only for fully observed responses.

Caller MUST supply a verified durable receipt and an already-held native
turn lease. Never acquires a gateway owner or writes raw Hermes SQL.
A changed session fails closed; no retry into a newly reset conversation.
"""
import hashlib,json,time
from .native_history import _resolve_exact,current_revision
from .native_response import RenderOutcome

def mirror_confirmed(store,home,binding,*,session_id,revision,run,outcome,lease_holder):
    from persistence.conversation.messages import NewMessage,TranscriptRead,TranscriptView
    from persistence.core.conventions import RowVisibility
    from persistence.core.identity import SessionId
    if not isinstance(outcome,RenderOutcome) or outcome.status!="confirmed" or not outcome.ids:
        return "unconfirmed"
    if not outcome.text.strip():
        return "no_visible_text"
    if not run or not lease_holder:raise ValueError("missing delivery identity or lease")
    if _resolve_exact(store,binding)!=session_id:return "route_changed"
    expiry=store.coordination.turn_lease_expires_at(session_id=session_id,holder=lease_holder)
    if expiry is None or expiry<=time.time():return "lease_unavailable"
    uid="initiative-"+hashlib.sha256(json.dumps([binding.scope,session_id,run,list(outcome.ids)],ensure_ascii=False).encode()).hexdigest()
    mid=outcome.ids[0]
    # Exact proof, not matching text alone. A known old/rewound row or collision
    # is not permission to append. Recovery is bounded; fail closed if absent.
    if store.messages.has_platform_message_id(session_id,mid):
        rows=store.messages.read_transcript(session_id,TranscriptRead(view=TranscriptView.DISPLAY,limit=500,latest=True))
        matches=[r for r in rows if r.platform_message_id==mid]
        if len(matches)==1:
            r=matches[0]
            if r.message_uid==uid and r.role=="assistant" and r.content==outcome.text and r.visibility in (RowVisibility.ACTIVE,RowVisibility.COMPACTION_ARCHIVED):
                return "already_mirrored"
        return "identity_conflict"
    if current_revision(home,binding)!=(session_id,revision):return "history_changed"
    store.messages.append(SessionId(session_id),NewMessage("assistant",outcome.text,platform_message_id=mid,message_uid=uid),
                          turn_lease_holder=lease_holder)
    return "mirrored"
