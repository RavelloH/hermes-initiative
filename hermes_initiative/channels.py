"""Explicit owner-authorized private lanes, never inferred from a platform name."""
from dataclasses import dataclass,replace
from pathlib import Path
from datetime import datetime,timezone
import hashlib,json
from .native_activity import parse_binding,read_activity
from .native_history import Binding,_resolve_exact,current_revision
from .interaction import latest_user_contact,contact_counts,observation_cache,persist_observation
from .outbox import Outbox

@dataclass(frozen=True)
class Channels:
    primary: Binding
    lanes: tuple
    mode: str
    context_scope: str

    def by_scope(self,scope):
        return next((b for b in self.lanes if b.scope==scope),None)

def configured(raw):
    primary=parse_binding(raw.get("binding"))
    mode=raw.get("delivery_mode","fixed") # legacy installations retain their target
    scope=raw.get("context_scope","linked_channels")
    if mode not in ("fixed","auto") or scope not in ("channel","linked_channels"):
        raise ValueError("invalid channel mode or context scope")
    extra=raw.get("linked_channels",[])
    if not isinstance(extra,list) or len(extra)>15:raise ValueError("invalid linked_channels")
    lanes=(primary,*(parse_binding(item) for item in extra))
    if any(b.source in ("local","cli","cron","tool","web") for b in lanes):
        raise ValueError("only established private messaging routes may be linked")
    if len({b.scope for b in lanes})!=len(lanes) or len({b.session_key for b in lanes})!=len(lanes):
        raise ValueError("duplicate linked route")
    return Channels(primary,lanes,mode,scope)

def enabled(raw):
    return any(k in raw for k in ("delivery_mode","linked_channels","context_scope"))

def choose(channels,users,eligible=None):
    allowed=set(b.scope for b in channels.lanes) if eligible is None else set(eligible)
    if channels.mode=="fixed":
        if channels.primary.scope not in allowed:raise RuntimeError("fixed route unavailable")
        return channels.primary
    # A route must have a real inbound event; assistant activity never ranks it.
    candidates=[b for b in channels.lanes if b.scope in allowed and users.get(b.scope,0)>0]
    if not candidates:raise RuntimeError("no verified inbound contact")
    return max(candidates,key=lambda b:(users[b.scope],b==channels.primary,b.scope))

@dataclass(frozen=True)
class Group:
    target: Binding
    activity: object
    revision: str

def group_activity(home,channels,root,now,*,target=None,eligible=None):
    from persistence_assembly import open_persistence_reader
    box=Outbox(Path(root)/"outbox.db")
    scopes=tuple(b.scope for b in channels.lanes)
    placeholders=",".join("?" for _ in scopes)
    with box.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS interaction_state(scope TEXT PRIMARY KEY,last_user_at REAL NOT NULL)")
        previous=dict(db.execute(f"SELECT scope,last_user_at FROM interaction_state WHERE scope IN ({placeholders})",scopes))
        sent=[r[0] for r in db.execute(f"SELECT confirmed_at FROM outbox WHERE scope IN ({placeholders}) AND state IN ('delivered','mirrored','operator_confirmed','confirmed_unmirrored') AND confirmed_at IS NOT NULL",scopes)]
        waiting=bool(db.execute("SELECT 1 FROM outbox WHERE state IN ('sending','unknown','delivered') LIMIT 1").fetchone())
    activities={b.scope:read_activity(home,b) for b in channels.lanes}
    users={}
    with box.tx() as db:
        cached={b.scope:observation_cache(db,b.scope,activities[b.scope].revision) for b in channels.lanes}
    missing=[b for b in channels.lanes if cached[b.scope] is None]
    for b in channels.lanes:
        if cached[b.scope] is not None:users[b.scope]=max(cached[b.scope],previous.get(b.scope,0))
    if missing:
        with open_persistence_reader(Path(home).resolve()) as db:
            for b in missing:
                sid=_resolve_exact(db,b)
                users[b.scope]=latest_user_contact(db,sid,b,previous.get(b.scope,0))
    for b in channels.lanes:
        if current_revision(home,b)[1]!=activities[b.scope].revision:
            raise RuntimeError("linked conversation changed")
    with box.tx() as db:
        for scope,stamp in users.items():
            persist_observation(db,scope,activities[scope].revision,stamp)
        users=dict(db.execute(f"SELECT scope,last_user_at FROM interaction_state WHERE scope IN ({placeholders})",scopes))
    selected=target or choose(channels,users,eligible)
    if selected not in channels.lanes:raise PermissionError("unauthorized target")
    last_sent,total,unanswered=contact_counts(sent,max(users.values(),default=0),now)
    chats=[a.last_chat for a in activities.values() if a.last_chat is not None]
    activity=replace(activities[selected.scope],last_chat=max(chats,default=None),last_sent=last_sent,
                     sent_today=total,unanswered=unanswered,busy=any(a.busy for a in activities.values()),waiting=waiting,
                     last_user_at=datetime.fromtimestamp(max(users.values()),timezone.utc) if any(users.values()) else None)
    revision=hashlib.sha256(json.dumps(sorted((k,v.revision,users[k]) for k,v in activities.items())).encode()).hexdigest()
    return Group(selected,activity,revision)

def freeze(store,run,group):
    with store.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS run_channel_snapshots(run TEXT PRIMARY KEY,scope TEXT NOT NULL,revision TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO run_channel_snapshots VALUES (?,?,?)",(run,group.target.scope,group.revision))
        if db.execute("SELECT scope,revision FROM run_channel_snapshots WHERE run=?",(run,)).fetchone()!=(group.target.scope,group.revision):
            raise RuntimeError("channel snapshot conflict")

def verify(db,run,group):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='run_channel_snapshots'").fetchone():return False
    return db.execute("SELECT scope,revision FROM run_channel_snapshots WHERE run=?",(run,)).fetchone()==(group.target.scope,group.revision)


# Only the in-process Gateway publishes these short-lived route proofs.
# A proof is a selection hint, never a substitute for live send authorization.
def publish_availability(store,config_hash,scopes,stamp):
    with store.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS channel_availability(scope TEXT PRIMARY KEY,security_hash TEXT NOT NULL,checked_at REAL NOT NULL)")
        db.execute("DELETE FROM channel_availability")
        db.executemany("INSERT INTO channel_availability VALUES (?,?,?)",[(scope,config_hash,stamp) for scope in scopes])

def available_scopes(store,config_hash,stamp,*,ttl=120):
    with store.tx() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='channel_availability'").fetchone():return set()
        return {r[0] for r in db.execute("SELECT scope FROM channel_availability WHERE security_hash=? AND checked_at BETWEEN ? AND ?",(config_hash,stamp-ttl,stamp))}
