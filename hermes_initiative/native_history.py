"""Read only the bound private conversation’s display transcript."""
from dataclasses import dataclass
from pathlib import Path
from .core import Message, project

@dataclass(frozen=True)
class Binding:
    source: str
    chat_id: str
    user_id: str
    session_key: str
    thread_id: str | None = None

    @property
    def scope(self):
        import json
        return json.dumps([self.source,self.chat_id,self.user_id,self.thread_id,self.session_key],ensure_ascii=False)

@dataclass(frozen=True)
class Snapshot:
    session_id: str
    revision: str
    messages: tuple

def _resolve_exact(store,binding):
    # Empty thread is explicit; None in Hermes routing is a wildcard.
    sid=store.routing.session_for_origin(platform=binding.source,chat_id=binding.chat_id,
                                         thread_id=binding.thread_id or "",user_id=binding.user_id)
    record=store.sessions.get(sid) if sid else None
    if record is None or (record.source,record.chat_id,record.user_id,record.session_key,record.thread_id)!=(binding.source,binding.chat_id,binding.user_id,binding.session_key,binding.thread_id):
        raise PermissionError("no exact active bound session")
    if record.ended_at is not None or record.chat_type not in ("dm","private","direct"):
        raise PermissionError("inactive or non-private session")
    return str(sid)

def current_revision(home,binding):
    import hashlib, json
    from persistence_assembly import open_persistence_reader
    with open_persistence_reader(Path(home).resolve()) as store:
        sid=_resolve_exact(store,binding)
        rev=store.messages.conversation_revision(sid,include_lineage=True).as_tuple()
        # Re-resolve after reading; never follow an old route silently.
        if _resolve_exact(store,binding)!=sid:
            raise RuntimeError("route changed during revision read")
    return sid,hashlib.sha256(json.dumps([str(Path(home).resolve()),binding.scope,sid,rev],ensure_ascii=False).encode()).hexdigest()

def read_current_snapshot(home,binding,*,scan_limit=200):
    sid,rev=current_revision(home,binding)
    messages=tuple(read_bound_transcript(home,sid,binding,scan_limit=scan_limit))
    if current_revision(home,binding)!=(sid,rev):
        raise RuntimeError("conversation changed during snapshot")
    return Snapshot(sid,rev,messages)

# Explicitly recognize metadata emitted by ordinary Gateway chat rows.
# Unknown metadata fails closed until its provenance is understood.
CHAT_METADATA=frozenset(("gateway_input_owner","reply_expected","submission_id",
                         "title_preview","reactions","typed_ask","reasoning_tokens"))

def has_non_chat_metadata(meta):
    if meta is None:return False
    if not isinstance(meta,dict):return True
    return not set(meta)<=CHAT_METADATA

def conversational_row(row):
    from persistence.core.conventions import RowVisibility
    return (row.visibility in (RowVisibility.ACTIVE,RowVisibility.COMPACTION_ARCHIVED)
            and row.role in ("user","assistant")
            and not (row.tool_calls or row.tool_name or row.tool_call_id or row.compressed_summary
                     or row.display_kind or has_non_chat_metadata(row.display_metadata)))

def user_contact(row):
    # A real inbound attachment also counts as a reply, but its payload
    # must never be projected into the detached Agent's text context.
    return conversational_row(row) and row.role=="user" and bool(row.platform_message_id)

def visible_text(row):
    if not conversational_row(row) or not isinstance(row.content,str) or not row.content.strip():return False
    # Hermes normally persists assistant finals without a platform ID.
    # A native stop final in the display view is evidence of a completed model
    # response, not proof of external delivery. Drafts/tool turns are excluded.
    if row.role=="assistant":
        return bool(row.platform_message_id) or row.finish_reason=="stop"
    return bool(row.platform_message_id)

def read_bound_transcript(home, session_id, binding, *, scan_limit=200):
    from persistence_assembly import open_persistence_reader
    from persistence.conversation.messages import TranscriptRead, TranscriptView
    from persistence.core.identity import SessionId
    from persistence.core.conventions import RowVisibility
    if not 1 <= scan_limit <= 500 or not all((binding.source,binding.chat_id,binding.user_id,binding.session_key)):
        raise ValueError("invalid binding or scan limit")
    home=Path(home).resolve()
    sid=SessionId(session_id)
    with open_persistence_reader(home) as store:
        record=store.sessions.get(sid)
        if record is None or (record.source,record.chat_id,record.user_id,record.session_key,record.thread_id)!=(binding.source,binding.chat_id,binding.user_id,binding.session_key,binding.thread_id):
            raise PermissionError("session does not match bound lane")
        if record.chat_type not in ("dm","private","direct"):
            raise PermissionError("only private sessions supported")
        rows=store.messages.read_transcript(sid,TranscriptRead(view=TranscriptView.DISPLAY,limit=scan_limit,latest=True))
        result=[]
        for row in rows:
            if not visible_text(row):continue
            result.append(Message(row.role,row.content,binding.scope,True))
        return result
