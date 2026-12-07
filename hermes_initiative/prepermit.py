"""Replace a failed, never-permitted occurrence without rearming its native job."""
from .core import Activity,Policy
from .management import fingerprint

def replace_failed(store,run,now,rule,raw,*,native):
    """Caller has observed the exact native execution fail and holds runtime lock."""
    base=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
    with store.tx() as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"native_links","cadence_snapshots"}<=tables:return False
        row=db.execute("""SELECT l.job,l.due,l.name,l.job_id,l.execution_id,o.status,o.window_end,s.security_hash
          FROM native_links l JOIN occurrences o ON (l.job,l.due)=(o.job,o.due)
          JOIN cadence_snapshots s ON s.run=l.run WHERE l.run=? AND l.phase='observed'""",(run,)).fetchone()
        if not row:return False
        job,due,name,jid,eid,status,end,security=row
        if (status not in ("claimed","unknown") or not jid or not eid or security!=fingerprint(raw)
            or end is None or not base<=due<base+86400 or now.timestamp()>=end):return False
        if not native or native.get("id")!=jid or native.get("name")!=name or native.get("enabled") is not False or native.get("state")!="completed" or native.get("monitor_script")!="initiative-guard-"+run+".py" or native.get("deliver")!="local" or native.get("failure_deliver")!="local" or native.get("attach_to_session") is not False or native.get("wrap_response") is not False or native.get("schedule",{}).get("kind")!="once" or native.get("repeat",{}).get("times")!=1 or native.get("repeat",{}).get("completed")!=1:return False
        if "execution_permits" in tables and db.execute("SELECT 1 FROM execution_permits WHERE run=?",(run,)).fetchone():return False
        if "bridge_intents" in tables:
            intent=db.execute("SELECT status FROM bridge_intents WHERE run=?",(run,)).fetchone()
            if intent and intent[0] not in ("pending","failed"):return False
        # Preserve the immutable native identity; only a fresh scheduled row
        # is movable. Use a free second as a transactional placeholder.
        occupied={r[0] for r in db.execute("SELECT due FROM occurrences WHERE job=? AND due>=? AND due<?",(job,base,base+86400))}
        placeholder=next((t for t in range(base,base+86400) if t not in occupied),None)
        if placeholder is None:return False
        db.execute("UPDATE occurrences SET status='skipped',reason='native_failed_before_permit',replacement_due=? WHERE job=? AND due=?",(placeholder,job,due))
        db.execute("INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)",(job,placeholder,end))
        res=store._postpone_scheduled(db,job,placeholder,end,now,rule,"native_failed_before_permit",Activity("deferred"),Policy())
        if res["reason"]!="deferred":
            db.execute("DELETE FROM occurrences WHERE job=? AND due=?",(job,placeholder))
            db.execute("UPDATE occurrences SET status='failed',reason='native_terminal',replacement_due=NULL WHERE job=? AND due=?",(job,due))
            return False
        db.execute("UPDATE occurrences SET replacement_due=? WHERE job=? AND due=?",(res["next_due"],job,due))
        if "bridge_intents" in tables:db.execute("UPDATE bridge_intents SET status='failed' WHERE run=? AND status='pending'",(run,))
        return True
