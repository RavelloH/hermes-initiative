"""Confirmed-contact accounting, scoped to the same private lane."""
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from .native_activity import read_activity
from .native_history import _resolve_exact,current_revision,user_contact
from .outbox import Outbox

def contact_counts(sent,last_user,now):
    if now.tzinfo is None:raise ValueError("timezone required")
    start=now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    return (datetime.fromtimestamp(max(sent),timezone.utc) if sent else None,
            sum(t>=start for t in sent),sum(t>last_user for t in sent))

def latest_user_contact(store,sid,binding,watermark=0,*,cutoff=0):
    """Read exact private-route ancestors, including resets, not forks or other users.
    Persist only proven inbound timestamps; no transcript text leaves this helper.
    """
    from persistence.conversation.messages import TranscriptRead,TranscriptView
    seen=set()
    best=watermark
    while sid is not None:
        if sid in seen:raise RuntimeError("cyclic session ancestry")
        seen.add(sid)
        record=store.sessions.get(sid)
        if record is None:break
        if (record.source,record.chat_id,record.user_id,record.session_key,record.thread_id)!=(binding.source,binding.chat_id,binding.user_id,binding.session_key,binding.thread_id) or record.chat_type not in ("dm","private","direct"):
            break
        if getattr(record.lineage_kind,"value",None) in ("branch","delegate"):break
        if record.ended_at is not None and record.ended_at<=max(best,cutoff):break
        offset=0
        while True:
            rows=store.messages.read_transcript(sid,TranscriptRead(view=TranscriptView.ALL,limit=500,offset=offset,latest=True))
            best=max((best,*(r.timestamp for r in rows if user_contact(r))))
            if len(rows)<500:break
            offset+=len(rows)
        sid=record.parent_session_id
    return best

def observation_cache(db,scope,revision):
    db.execute("""CREATE TABLE IF NOT EXISTS interaction_observations(
        scope TEXT PRIMARY KEY,revision TEXT NOT NULL,last_user_at REAL NOT NULL)""")
    row=db.execute("SELECT last_user_at FROM interaction_observations WHERE scope=? AND revision=?",(scope,revision)).fetchone()
    return row[0] if row is not None else None

def persist_observation(db,scope,revision,stamp):
    db.execute("INSERT INTO interaction_state VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET last_user_at=MAX(last_user_at,excluded.last_user_at)",(scope,stamp))
    value=db.execute("SELECT last_user_at FROM interaction_state WHERE scope=?",(scope,)).fetchone()[0]
    db.execute("""INSERT INTO interaction_observations VALUES (?,?,?)
        ON CONFLICT(scope) DO UPDATE SET revision=excluded.revision,last_user_at=MAX(last_user_at,excluded.last_user_at)""",(scope,revision,value))
    return value

def activity(home,binding,root,now):
    base=read_activity(home,binding)
    path=Path(root)/"outbox.db"
    if not path.is_file():return base
    box=Outbox(path)
    with box.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS interaction_state(scope TEXT PRIMARY KEY,last_user_at REAL NOT NULL)")
        previous=db.execute("SELECT last_user_at FROM interaction_state WHERE scope=?",(binding.scope,)).fetchone()
        watermark=previous[0] if previous else 0
        cached=observation_cache(db,binding.scope,base.revision)
        sent=[r[0] for r in db.execute("SELECT confirmed_at FROM outbox WHERE scope=? AND state IN ('delivered','mirrored','operator_confirmed','confirmed_unmirrored') AND confirmed_at IS NOT NULL",(binding.scope,))]
        unresolved=db.execute("SELECT 1 FROM outbox WHERE state IN ('sending','unknown','delivered') LIMIT 1").fetchone()
    if not sent:return replace(base,waiting=bool(unresolved))
    # Same exact native revision: use the verified timestamp, not another
    # complete transcript scan for every preflight/permit/delivery check.
    if cached is None:
        from persistence_assembly import open_persistence_reader
        with open_persistence_reader(Path(home).resolve()) as store:
            sid=_resolve_exact(store,binding)
            last_user=latest_user_contact(store,sid,binding,watermark)
        if current_revision(home,binding)!=(sid,base.revision):raise RuntimeError("activity changed")
    else:
        last_user=max(cached,watermark)
        if current_revision(home,binding)[1]!=base.revision:raise RuntimeError("activity changed")
    with box.tx() as db:
        last_user=persist_observation(db,binding.scope,base.revision,last_user)
    last_sent,count,unanswered=contact_counts(sent,last_user,now)
    return replace(base,last_sent=last_sent,sent_today=count,unanswered=unanswered,waiting=bool(unresolved),
                   last_user_at=datetime.fromtimestamp(last_user,timezone.utc) if last_user else None)
