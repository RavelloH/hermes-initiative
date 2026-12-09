"""Explicit, local-only shadow scheduler. Never calls a model or sends messages."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import random
import sqlite3
from contextlib import closing
from .core import Daily, Store, Activity, Policy

def setup_cli(parser):
    parser.add_argument("action",nargs="?",default="status",choices=["status","preview","tick","shadow-install","shadow-remove","inference-status","inference-install","inference-remove","inference-prune","inference-recover","doctor"])

    parser.add_argument("--run",help="Exact unresolved run ID (operator recovery)")
    parser.add_argument("--resolution",choices=["confirmed","close","retain-confirmed"])
    parser.add_argument("--confirmed-at",type=float,help="Observed delivery UTC Unix seconds for confirmed")
    parser.add_argument("--reason",help="Operator recovery audit reason")

def settings(raw):
    if not isinstance(raw,dict) or set(raw)-{"enabled","utc_offset_minutes","start","end","low","high","gap","binding","prompt","cooldown_minutes","delivery_enabled","max_daily","min_gap_minutes","unanswered_weights","enabled_toolsets","cadence_autonomy","cadence_limits","gate_hook","defer_on_blocked","delivery_mode","linked_channels","context_scope","pause_until","artifact_retention_days","auto_prune","autonomous_pause_max_minutes","run_timeout_seconds","soft_timeout_seconds","toolset_mode","disabled_toolsets"}:
        raise ValueError("invalid shadow settings")
    enabled=raw.get("enabled",False)
    offset=raw.get("utc_offset_minutes",480)
    vals={k:raw.get(k,v) for k,v in {"start":540,"end":1410,"low":2,"high":4,"gap":90}.items()}
    if type(enabled) is not bool or type(offset) is not int or not -720<=offset<=840 or any(type(v) is not int for v in vals.values()):
        raise ValueError("invalid shadow settings")
    if "prompt" in raw and (not isinstance(raw["prompt"],str) or len(raw["prompt"].encode("utf8"))>8192):raise ValueError("invalid prompt (max 8192 bytes)")
    if "cooldown_minutes" in raw and (type(raw["cooldown_minutes"]) is not int or not 0<=raw["cooldown_minutes"]<=1440):raise ValueError("invalid cooldown")
    if type(raw.get("delivery_enabled",False)) is not bool or type(raw.get("cadence_autonomy",False)) is not bool:raise ValueError("invalid opt-in")
    from .cadence import limits,pause_limit
    limits(raw)
    pause_limit(raw)
    from .gate_hook import settings as hook_settings
    hook_settings(raw)
    from .toolsets import selected_toolsets
    selected_toolsets(raw)
    from .budget import timeouts
    timeouts(raw)
    if raw.get("binding") is not None:
        from .channels import configured
        configured(raw)
    elif raw.get("linked_channels"):
        raise ValueError("linked channels require a primary binding")
    if type(raw.get("defer_on_blocked",True)) is not bool:raise ValueError("invalid defer_on_blocked")
    retention=raw.get("artifact_retention_days",7)
    if type(retention) is not int or not 1<=retention<=365 or type(raw.get("auto_prune",True)) is not bool:raise ValueError("invalid artifact retention")
    pause=raw.get("pause_until",0)
    if type(pause) is not int or not 0<=pause<=253402300799:raise ValueError("invalid pause_until: UTC epoch seconds, 0 clears")
    return enabled,timezone(timedelta(minutes=offset)),Daily(**vals)

class Shadow:
    def __init__(self,data_dir,get_settings,clock=None,activity_reader=None):
        self.root=Path(data_dir)
        self.get_settings=get_settings
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.activity_reader=activity_reader
    def execute(self,action):
        raw=self.get_settings()
        enabled,tz,rule=settings(raw)
        now=self.clock().astimezone(tz)
        # Separate database from any future live jobs.
        path=self.root/"shadow.db"
        result={"ok":True,"mode":"shadow","enabled":enabled,"model_calls":0,"platform_sends":0,"activity":"not_evaluated","activity_source":"bound_session" if raw.get("binding") is not None else "synthetic"}
        if action=="status":
            if path.is_file():
                with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                    result["counts"]=dict(db.execute("SELECT status,count(*) FROM occurrences GROUP BY status"))
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shadow_events'").fetchone():
                        result["decisions"]=dict(db.execute("SELECT decision,count(*) FROM shadow_events GROUP BY decision"))
            else:
                result["counts"]={}
            return result
        if action=="preview":
            # Preview is non-persistent and never reveals a stored plan for another profile.
            times=rule.sample(random.SystemRandom())
            result["sample_only"]=True
            result["times"]=[f"{m//60:02d}:{m%60:02d}" for m in times]
            return result
        if action!="tick":
            raise ValueError("unknown action")
        if not enabled:
            return {**result,"status":"disabled"}
        self.root.mkdir(parents=True,exist_ok=True)
        store=Store(path)
        # Config revision prevents using stale daily rules. Never use this DB for live execution.
        import hashlib
        from .native_activity import parse_binding,read_activity
        binding=parse_binding(raw["binding"]) if raw.get("binding") is not None else None
        key="shadow-"+hashlib.sha256(repr((tz,rule,binding)).encode()).hexdigest()[:16]
        plan=store.ensure_day(key,now,rule,random.SystemRandom())
        # Check due time first: no Hermes database reads on idle ticks.
        due=next((x for x in plan if 0<=now.timestamp()-x<60),None)
        def record(decision):
            if due is not None:
                with store.tx() as db:
                    db.execute("CREATE TABLE IF NOT EXISTS shadow_events(job TEXT,due INTEGER,decision TEXT,PRIMARY KEY(job,due))")
                    db.execute("INSERT OR REPLACE INTO shadow_events VALUES (?,?,?)",(key,due,decision))
        if binding and due is not None:
            try:
                reader=self.activity_reader or read_activity
                activity=reader(self.root.parent.parent,binding)
                result["activity"]="evaluated"
            except Exception:
                record("activity_unavailable")
                return {**result,"status":"activity_unavailable","activity":"unavailable"}
        elif binding:
            activity=Activity("shadow-idle",busy=True)
        else:
            activity=Activity("shadow-no-real-activity")
        gate=store.gate(key,now,activity,Policy(),random.SystemRandom(),grace=59)
        if gate["wakeAgent"]:
            store.finish(key,gate["context"]["due"],"silent")
            status="would_run"
        else:
            status=gate["reason"]
        if status!="not_due":
            record(status)
        return {**result,"status":status,"plan":[datetime.fromtimestamp(x,tz).isoformat() for x in plan]}
