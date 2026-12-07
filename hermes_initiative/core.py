from dataclasses import dataclass
from .decision import silent_response
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import random
import sqlite3

@dataclass(frozen=True)
class Daily:
    start: int = 540
    end: int = 1410
    low: int = 2
    high: int = 4
    gap: int = 90

    def __post_init__(self):
        if not (0 <= self.start < self.end <= 1440 and
                1 <= self.low <= self.high and self.gap >= 1 and
                self.end-self.start >= 1+(self.high-1)*self.gap):
            raise ValueError("infeasible daily schedule")

    def sample(self, rng):
        n = rng.randint(self.low, self.high)
        slots = sorted(rng.sample(range(self.start,self.end-(n-1)*(self.gap-1)),n))
        return [x+i*(self.gap-1) for i,x in enumerate(slots)]

@dataclass(frozen=True)
class Message:
    role: str
    text: str
    scope: str
    visible: bool = False
    kind: str = "chat"
    platform: str | None = None
    timestamp: float | None = None
    message_id: str | None = None
    origin_scope: str | None = None

def project(messages, scope, max_messages=40, max_bytes=8192):
    # Strict allowlist; adapter must verify actual visibility and scope.
    if not scope or max_messages<1 or max_bytes<1:
        raise ValueError("invalid bounds")
    result=[]
    remaining=max_bytes
    for m in reversed(messages):
        if m.scope != scope or not m.visible or m.kind not in ("chat","delivered_proactive") or m.role not in ("user","assistant") or not m.text.strip():
            continue
        text=m.text.encode("utf-8")[-remaining:].decode("utf-8",errors="ignore")
        if not text:
            break
        row={"role":m.role,"text":text}
        if m.platform is not None:row["platform"]=m.platform
        if m.timestamp is not None:row["time"]=datetime.fromtimestamp(m.timestamp,timezone.utc).isoformat()
        result.append(row)
        remaining-=len(text.encode("utf-8"))
        if len(result)>=max_messages or remaining<=0:
            break
    return list(reversed(result))

@dataclass(frozen=True)
class Activity:
    revision: str
    last_chat: datetime | None = None
    last_sent: datetime | None = None
    busy: bool = False
    waiting: bool = False
    unanswered: int = 0
    sent_today: int = 0
    last_user_at: datetime | None = None

@dataclass(frozen=True)
class Policy:
    cooldown: timedelta = timedelta(minutes=15)
    min_gap: timedelta = timedelta(minutes=90)
    skip_busy: bool = True
    cap: int = 4
    weights: tuple | None = None

    def __post_init__(self):
        if self.cap < 1 or self.cooldown < timedelta(0) or self.min_gap < timedelta(0) or (self.weights is not None and (len(self.weights)<2 or any(not 0<=w<=1 for w in self.weights) or self.weights[-1]!=0)):
            raise ValueError('invalid policy')

    def blocked(self,a,now):
        if not a.revision or a.unanswered<0 or a.sent_today<0: return 'invalid_activity'
        if a.waiting or (a.busy and self.skip_busy): return "busy"
        if a.sent_today>=self.cap: return "cap"
        if self.weights is not None and a.unanswered>=len(self.weights)-1: return "unanswered"
        if a.last_chat and now-a.last_chat<self.cooldown: return "cooldown"
        if a.last_sent and now-a.last_sent<self.min_gap: return "min_gap"
        return None

class Store:
    def __init__(self,path):
        self.path=str(path)
        with self.tx() as db:
            db.execute("CREATE TABLE IF NOT EXISTS plans(job TEXT, day TEXT, PRIMARY KEY(job,day))")
            db.execute("CREATE TABLE IF NOT EXISTS occurrences(job TEXT,due INTEGER,status TEXT DEFAULT 'scheduled',reason TEXT,PRIMARY KEY(job,due))")
            columns={r[1] for r in db.execute('PRAGMA table_info(occurrences)')}
            if 'window_end' not in columns:
                db.execute('ALTER TABLE occurrences ADD COLUMN window_end INTEGER')
            if 'deadline' not in columns:
                db.execute('ALTER TABLE occurrences ADD COLUMN deadline INTEGER')
            if 'defer_count' not in columns:
                db.execute('ALTER TABLE occurrences ADD COLUMN defer_count INTEGER NOT NULL DEFAULT 0')
            if 'postpone_count' not in columns:
                db.execute('ALTER TABLE occurrences ADD COLUMN postpone_count INTEGER NOT NULL DEFAULT 0')
            if 'replacement_due' not in columns:
                db.execute('ALTER TABLE occurrences ADD COLUMN replacement_due INTEGER')
            if 'hook_reason' not in columns:
                db.execute('ALTER TABLE occurrences ADD COLUMN hook_reason TEXT')
            # Legacy plans have no window metadata; fail closed, never replay.
            db.execute("UPDATE occurrences SET status='skipped',reason='legacy_window_unknown' WHERE window_end IS NULL AND status='scheduled'")

    @contextmanager
    def tx(self):
        db=sqlite3.connect(self.path,timeout=10,isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def ensure_day(self,job,day,rule,rng):
        # Fixed offset only for prototype.
        if not isinstance(day.tzinfo,timezone): raise ValueError('fixed offset timezone required in prototype')
        base=day.replace(hour=0,minute=0,second=0,microsecond=0)
        with self.tx() as db:
            if db.execute("INSERT OR IGNORE INTO plans VALUES (?,?)",(job,base.date().isoformat())).rowcount:
                for minute in rule.sample(rng):
                    db.execute('INSERT INTO occurrences(job,due,window_end) VALUES (?,?,?)',(job,int((base+timedelta(minutes=minute)).timestamp()),int((base+timedelta(minutes=rule.end)).timestamp())))
            return [r[0] for r in db.execute("SELECT due FROM occurrences WHERE job=? AND due>=? AND due<? ORDER BY due",(job,int(base.timestamp()),int((base+timedelta(days=1)).timestamp())))]

    def _postpone_scheduled(self,db,job,due,end,now,rule,reason,a,policy,*,not_before=None):
        # No claim/native job exists yet. Move only the pending occurrence.
        # Keep a minute of retry backoff and all configured sampling gaps.
        import math
        stamp=now.timestamp()
        earliest=max(stamp+60,not_before or 0)
        if reason=="cooldown" and a.last_chat:
            earliest=max(earliest,(a.last_chat+policy.cooldown).timestamp())
        if reason=="min_gap" and a.last_sent:
            earliest=max(earliest,(a.last_sent+policy.min_gap).timestamp())
        base=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
        end=min(end,base+rule.end*60,base+86400)
        rows=db.execute("SELECT due,status FROM occurrences WHERE job=? AND due>=? AND due<? AND due<>?",(job,base,base+86400,due)).fetchall()
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_links'").fetchone():
            if db.execute("SELECT 1 FROM native_links l JOIN occurrences o ON o.job=l.job AND o.due=l.due WHERE o.job=? AND o.status='scheduled' LIMIT 1",(job,)).fetchone():
                raise RuntimeError("scheduled occurrence already has a native identity")
        occupied={t for t,_ in rows}
        anchors=[t for t,status in rows if status!="skipped"]
        candidates=(t for t in range(math.ceil(earliest/60)*60,end,60) if t not in occupied and all(abs(t-x)>=rule.gap*60 for x in anchors))
        next_due=next(candidates,None)
        if not_before is not None and any(status=="scheduled" and t<earliest for t,status in rows):
            next_due=None
        if next_due is None:
            # Try packing the entire still-pending suffix instead of losing a
            # decision merely because an existing random slot blocks its gap.
            pending=[due]+sorted(t for t,status in rows if status=="scheduled")
            fixed=[t for t,status in rows if status not in ("scheduled","skipped")]
            reserved={t for t,status in rows if status!="scheduled"}
            slots=[]
            for t in range(math.ceil(earliest/60)*60,end,60):
                if t in reserved or any(abs(t-x)<rule.gap*60 for x in fixed):continue
                if slots and t-slots[-1]<rule.gap*60:continue
                slots.append(t)
                if len(slots)==len(pending):break
            if slots:
                # Scheduled rows have no native run identity yet. Move through
                # disjoint temporary keys in the same transaction.
                # Preserve the maximum feasible count, even if the full
                # budget no longer fits. Keep the dropped slots as explicit
                # unfulfilled records (not model decisions).
                for i,t in enumerate(pending):
                    db.execute("UPDATE occurrences SET due=? WHERE job=? AND due=? AND status='scheduled'",(-i-1,job,t))
                for i,t in enumerate(slots):
                    db.execute("UPDATE occurrences SET due=?,reason=?,postpone_count=postpone_count+1 WHERE job=? AND due=?",(t,"deferred:"+reason if i==0 else "repacked",job,-i-1))
                occupied_now=reserved|set(slots)
                for i in range(len(slots),len(pending)):
                    old=pending[i]
                    # If repacking used the original timestamp, keep this
                    # terminal bookkeeping record at an unused same-day second.
                    if old in occupied_now:
                        old=next(t for t in range(base,base+86400) if t not in occupied_now)
                    occupied_now.add(old)
                    db.execute("UPDATE occurrences SET due=?,status='skipped',reason=? WHERE job=? AND due=?",(old,"defer_no_window:"+reason,job,-i-1))
                return {"wakeAgent":False,"reason":"deferred","blocked_by":reason,"next_due":slots[0]}
            # No replacement fits the remaining window; don't violate bounds.
            db.execute("UPDATE occurrences SET status='skipped',reason=? WHERE job=? AND due=?",("defer_no_window:"+reason,job,due))
            return {"wakeAgent":False,"reason":"defer_no_window","blocked_by":reason}
        db.execute("UPDATE occurrences SET due=?,reason=?,postpone_count=postpone_count+1 WHERE job=? AND due=? AND status='scheduled'",(next_due,"deferred:"+reason,job,due))
        return {"wakeAgent":False,"reason":"deferred","blocked_by":reason,"next_due":next_due}

    def postpone_due(self,job,now,rule,reason,policy,*,not_before=None,claimed_due=None):
        """Only unstarted opportunities can move. Never move a native identity."""
        stamp=int(now.timestamp())
        with self.tx() as db:
            db.execute("UPDATE occurrences SET status='skipped',reason='expired' WHERE job=? AND status='scheduled' AND window_end<=?",(job,stamp))
            if claimed_due is not None:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_links'").fetchone() and db.execute("SELECT 1 FROM native_links WHERE job=? AND due=?",(job,claimed_due)).fetchone():
                    raise RuntimeError("native intent already exists")
                changed=db.execute("UPDATE occurrences SET status='scheduled',deadline=NULL WHERE job=? AND due=? AND status='claimed'",(job,claimed_due)).rowcount
                if changed!=1:raise RuntimeError("not claimed")
            if claimed_due is not None:
                row=db.execute("SELECT due,window_end FROM occurrences WHERE job=? AND due=? AND status='scheduled'",(job,claimed_due)).fetchone()
            else:
                row=db.execute("SELECT due,window_end FROM occurrences WHERE job=? AND status='scheduled' AND due<=? ORDER BY due LIMIT 1",(job,stamp)).fetchone()
            if not row:return {"status":"not_due","wakeAgent":False}
            result=self._postpone_scheduled(db,job,*row,now,rule,reason,Activity("deferred"),policy,not_before=not_before)
            return {**result,"status":result["reason"]}

    def gate(self,job,now,a,policy,rng,grace=3600,run_timeout=None,*,defer_rule=None):
        if now.tzinfo is None or grace<0 or (run_timeout is not None and (type(run_timeout) is not int or run_timeout<1)): raise ValueError('invalid time or grace')
        stamp=int(now.timestamp())
        with self.tx() as db:
            if defer_rule is None:
                db.execute("UPDATE occurrences SET status='skipped',reason='expired' WHERE job=? AND status='scheduled' AND (due<? OR window_end<=?)",(job,stamp-grace,stamp))
            else:
                db.execute("UPDATE occurrences SET status='skipped',reason='expired' WHERE job=? AND status='scheduled' AND window_end<=?",(job,stamp))
            db.execute("UPDATE occurrences SET status='unknown',reason='claim_expired' WHERE job=? AND status='claimed' AND deadline<?",(job,stamp))
            if db.execute("SELECT 1 FROM occurrences WHERE job=? AND status='claimed' LIMIT 1",(job,)).fetchone(): return {'wakeAgent':False,'reason':'inflight'}
            row=db.execute("SELECT due,window_end FROM occurrences WHERE job=? AND status='scheduled' AND due<=? ORDER BY due LIMIT 1",(job,stamp)).fetchone()
            if not row: return {'wakeAgent':False,'reason':'not_due'}
            due,end=row
            reason=policy.blocked(a,now)
            if defer_rule is not None and (reason in ("busy","cooldown","min_gap") or (reason is None and due<stamp-grace)):
                return self._postpone_scheduled(db,job,due,end,now,defer_rule,reason or "missed_tick",a,policy)
            if reason:
                db.execute("UPDATE occurrences SET status='skipped',reason=? WHERE job=? AND due=?",(reason,job,due))
                return {"wakeAgent":False,"reason":reason}
            if policy.weights is not None and rng.random()>=policy.weights[a.unanswered]:
                db.execute("UPDATE occurrences SET status='skipped',reason='adaptive' WHERE job=? AND due=?",(job,due))
                return {"wakeAgent":False,"reason":"adaptive"}
            # Launch window is independent of inference duration. Live delivery must
            # separately enforce its own activity-window and freshness constraints.
            deadline=min(due+grace,end-1) if run_timeout is None else stamp+run_timeout
            db.execute("UPDATE occurrences SET status='claimed',deadline=? WHERE job=? AND due=?",(deadline,job,due))
            return {'wakeAgent':True,'context':{'job':job,'due':due,'revision':a.revision,'deadline':deadline}}

    def record_hook(self,job,due,decision,reason):
        with self.tx() as db:
            changed=db.execute("UPDATE occurrences SET hook_reason=? WHERE job=? AND due=? AND status='claimed'",
                               (decision+":"+reason,job,due)).rowcount
            if changed!=1:raise ValueError("not claimed")
            if decision=="skip":
                db.execute("UPDATE occurrences SET status='skipped',reason=? WHERE job=? AND due=?",
                           (reason if reason.startswith("hook_error:") else "skipped_by_hook:"+reason,job,due))

    def defer(self,job,due,now,rule,rng,*,reason="",delay_minutes=20,max_defers=2):
        """Consume one claim and atomically replace at most one future slot."""
        if now.tzinfo is None or type(delay_minutes) is not int or delay_minutes<1 or type(max_defers) is not int or max_defers<0:
            raise ValueError("invalid defer parameters")
        stamp=now.timestamp()
        base=int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
        with self.tx() as db:
            row=db.execute("SELECT window_end,defer_count,deadline FROM occurrences WHERE job=? AND due=? AND status='claimed'",(job,due)).fetchone()
            if row is None:raise ValueError("not claimed")
            end,count,deadline=row
            prefix="deferred_by_hook:"+reason
            finish="defer_no_window"
            new_due=None
            if count>=max_defers:
                finish="defer_max_defers"
            elif end is not None and deadline is not None and stamp<deadline and base<=due<base+86400:
                # Round UP to a full minute so the delay is never shortened.
                import math
                start=math.ceil((stamp+delay_minutes*60)/60)*60
                end_bound=min(end,base+86400,base+rule.end*60)
                existing=db.execute("SELECT due,status FROM occurrences WHERE job=? AND due>=? AND due<? AND due<>?",(job,base,base+86400,due)).fetchall()
                occupied={t for t,_ in existing}
                # Keep gap from pending slots and from prior attempted runs,
                # not from harmless skipped opportunities.
                anchors=[t for t,status in existing if status!="skipped"]
                candidates=[t for t in range(start,end_bound,60) if t not in occupied and all(abs(t-a)>=rule.gap*60 for a in anchors)]
                if candidates:
                    new_due=rng.choice(candidates)
                    db.execute("INSERT INTO occurrences(job,due,window_end,defer_count) VALUES (?,?,?,?)",(job,new_due,end,count+1))
                    finish=None
            db.execute("UPDATE occurrences SET status='skipped',reason=?,hook_reason=?,replacement_due=? WHERE job=? AND due=?",
                       (prefix+(":"+finish if finish else ""),"defer:"+reason,new_due,job,due))
            return {"status":finish or "deferred_by_hook","next_due":new_due}

    def finish(self,job,due,status):
        if status not in ("silent","stale","delivered","unknown","failed","generated"):
            raise ValueError("invalid status")
        with self.tx() as db:
            if db.execute("UPDATE occurrences SET status=? WHERE job=? AND due=? AND status='claimed'",(status,job,due)).rowcount!=1:
                raise ValueError("not claimed")

def delivery_decision(snapshot,latest,content,now,policy,deadline=None):
    if deadline is not None and now.timestamp()>deadline: return 'stale'
    if silent_response(content): return "silent"
    if snapshot.revision!=latest.revision or policy.blocked(latest,now): return "stale"
    return "ready"
