"""Read-only activity probe. No transcript body or model context is loaded."""
from datetime import datetime, timezone
from pathlib import Path
from .core import Activity
from .native_history import Binding, _resolve_exact, current_revision

def parse_binding(raw):
    if not isinstance(raw,dict) or set(raw)-{"source","chat_id","user_id","session_key","thread_id"}:
        raise ValueError("invalid activity binding")
    for key in ("source","chat_id","user_id","session_key"):
        if not isinstance(raw.get(key),str) or not raw[key].strip():
            raise ValueError("incomplete activity binding")
    if raw.get("thread_id") is not None and (not isinstance(raw["thread_id"],str) or not raw["thread_id"].strip()):
        raise ValueError("invalid thread")
    return Binding(**raw)

def read_activity(home,binding):
    from persistence_assembly import open_persistence_reader
    sid,rev=current_revision(home,binding)
    with open_persistence_reader(Path(home).resolve(),patience_s=1) as store:
        if _resolve_exact(store,binding)!=sid:
            raise RuntimeError("session changed")
        recent=store.sessions.last_active(sid)
        if recent is None:
            raise RuntimeError("unknown session recency")
        # Authority ledger includes queued/started/unknown admissions and live workers.
        # A missing or unsupported ledger is an error, not an idle result.
        from persistence.core.errors import AuthorityRefusal
        try:
            target=store.bindings.receipt(sid).current_target
        except (AuthorityRefusal,KeyError,TypeError):
            target=store.lineage.tip(sid)
        busy=store.admissions.ledger_busy(sid,target)
    if current_revision(home,binding)!=(sid,rev):
        raise RuntimeError("session changed during activity read")
    return Activity(rev,last_chat=datetime.fromtimestamp(recent,timezone.utc),busy=bool(busy))
