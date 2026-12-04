"""Confirmed-contact accounting, scoped to the same private lane."""
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from .native_activity import read_activity
from .native_history import _resolve_exact,current_revision
from .outbox import Outbox

def contact_counts(sent,last_user,now):
    if now.tzinfo is None:raise ValueError("timezone required")
    start=now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    return (datetime.fromtimestamp(max(sent),timezone.utc) if sent else None,
            sum(t>=start for t in sent),sum(t>last_user for t in sent))

def activity(home,binding,root,now):
    base=read_activity(home,binding)
    path=Path(root)/"outbox.db"
    if not path.is_file():return base
    box=Outbox(path)
    with box.tx() as db:
        sent=[r[0] for r in db.execute("SELECT confirmed_at FROM outbox WHERE scope=? AND state IN ('delivered','mirrored') AND confirmed_at IS NOT NULL",(binding.scope,))]
        unresolved=db.execute("SELECT 1 FROM outbox WHERE scope=? AND state IN ('sending','unknown','delivered') LIMIT 1",(binding.scope,)).fetchone()
    if not sent:return replace(base,waiting=bool(unresolved))
    from persistence_assembly import open_persistence_reader
    from persistence.conversation.messages import TranscriptRead,TranscriptView
    from persistence.core.conventions import RowVisibility
    with open_persistence_reader(Path(home).resolve()) as store:
        sid=_resolve_exact(store,binding)
        rows=store.messages.read_transcript(sid,TranscriptRead(view=TranscriptView.DISPLAY,limit=500,latest=True))
        last_user=max((r.timestamp for r in rows if r.role=="user" and r.platform_message_id and not r.display_kind and not r.display_metadata and r.visibility in (RowVisibility.ACTIVE,RowVisibility.COMPACTION_ARCHIVED)),default=0)
    if current_revision(home,binding)!=(sid,base.revision):raise RuntimeError("activity changed")
    last_sent,count,unanswered=contact_counts(sent,last_user,now)
    return replace(base,last_sent=last_sent,sent_today=count,unanswered=unanswered,waiting=bool(unresolved))
