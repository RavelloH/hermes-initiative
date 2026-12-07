"""Read-only daily opportunity and delivery diagnostics; no model or history text."""
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import sqlite3

def daily(path,job,now):
    path=Path(path)
    if not path.is_file():return None
    start=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
    end=start+86400
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"plans","occurrences"}<=tables:return None
        if not db.execute("SELECT 1 FROM plans WHERE job=? AND day=?",(job,now.date().isoformat())).fetchone():return None
        columns={r[1] for r in db.execute("PRAGMA table_info(occurrences)")}
        replacement="replacement_due" if "replacement_due" in columns else "NULL"
        postpone="postpone_count" if "postpone_count" in columns else "0"
        rows=db.execute(f"SELECT due,status,reason,{replacement},{postpone} FROM occurrences WHERE job=? AND due>=? AND due<? ORDER BY due",(job,start,end)).fetchall()
        # Old hook deferrals predate replacement_due. Their exact historical
        # chain is not reconstructible, but success has no terminal suffix.
        active=[r for r in rows if r[3] is None and not (r[1]=="skipped" and (r[2] or "").startswith("deferred_by_hook:") and not (r[2] or "").endswith((":defer_no_window",":defer_max_defers")))]
        permits=set()
        if {"native_links","execution_permits"}<=tables:
            permits={r[0] for r in db.execute("SELECT l.due FROM native_links l JOIN execution_permits p ON l.run=p.run WHERE l.job=? AND l.due>=? AND l.due<?",(job,start,end))}
        decisions={}
        if {"native_links","bridge_intents"}<=tables:
            decisions=dict(db.execute("SELECT l.due,i.status FROM native_links l JOIN bridge_intents i ON l.run=i.run WHERE l.job=? AND l.due>=? AND l.due<?",(job,start,end)))
        pending=[r[0] for r in active if r[1]=="scheduled"]
        completed=sum(r[1] in ("completed_local","silent","generated","delivered") for r in active)
        # Permit is an upper bound on model starts, not proof a model ran.
        started=sum(r[0] in permits for r in active)
        explicitly_skipped=sum(r[1]=="skipped" and ((r[2] or "").startswith(("skipped_by_hook:","hook_error:")) or r[2] in ("cap","unanswered","adaptive")) for r in active)
        terminal=sum(r[1] not in ("scheduled","claimed") for r in active)
        recent=[{"due":datetime.fromtimestamp(r[0],now.tzinfo).isoformat(),"state":r[1],"reason":(r[2].split(":",1)[0] if r[2] else None),"delivery":decisions.get(r[0])} for r in rows[-12:]]
        return {"day":now.date().isoformat(),"planned":len(active),"pending":len(pending),"claimed":sum(r[1]=="claimed" for r in active),
                "completed_decisions":completed,"permits_consumed":started,"policy_skips":explicitly_skipped,
                "terminal_without_completed_decision":terminal-completed,"postponements":sum(r[4] for r in rows),
                "next_due":datetime.fromtimestamp(min(pending),now.tzinfo).isoformat() if pending else None,
                "recent":recent}

def contacts(path,channels,now,eligible=None):
    """Cached, read-only route activity and confirmed contact counts."""
    from .channels import choose
    from .interaction import contact_counts
    path=Path(path)
    if not path.is_file():return None
    bindings={b.scope:b for b in channels.lanes}
    marks=",".join("?" for _ in bindings)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "outbox" not in tables:return None
        users=dict(db.execute(f"SELECT scope,last_user_at FROM interaction_state WHERE scope IN ({marks})",tuple(bindings))) if "interaction_state" in tables else {}
        columns={r[1] for r in db.execute("PRAGMA table_info(outbox)")}
        sent=[r[0] for r in db.execute(f"SELECT confirmed_at FROM outbox WHERE scope IN ({marks}) AND state IN ('delivered','mirrored','operator_confirmed','confirmed_unmirrored') AND confirmed_at IS NOT NULL",tuple(bindings))] if "confirmed_at" in columns else []
        unresolved=db.execute("SELECT count(*) FROM outbox WHERE state IN ('sending','unknown','delivered')").fetchone()[0]
    last_sent,total,unanswered=contact_counts(sent,max(users.values(),default=0),now)
    try:selected=choose(channels,users,eligible)
    except RuntimeError:selected=None
    def fmt(stamp):
        return datetime.fromtimestamp(stamp,now.tzinfo).isoformat() if stamp else None
    return {"source":"persisted_observations","sent_today":total,
            "unanswered":unanswered if users else None,"last_user_at":fmt(max(users.values(),default=0)),
            "last_sent_at":last_sent.astimezone(now.tzinfo).isoformat() if last_sent else None,
            "unresolved_deliveries":unresolved,"candidate_platform":selected.source if selected else None,
            "channels":[{"platform":b.source,"primary":b==channels.primary,"last_user_at":fmt(users.get(b.scope)),
                         "gateway_eligible":b.scope in eligible if eligible is not None else None} for b in channels.lanes]}
