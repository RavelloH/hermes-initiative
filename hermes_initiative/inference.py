"""Isolated inference-only orchestration, no delivery callback.

The native runner is injected by the isolated test harness. This is not yet
a live Gateway admission adapter. The database must not be shared with Shadow.
"""
from dataclasses import dataclass
from .decision import silent_response
from time import monotonic
from .core import Activity, project

@dataclass(frozen=True)
class Result:
    status: str
    elapsed_ms: int = 0
    response_bytes: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None

def inference_tick(store,job,plan,policy,rng,scope,*,clock,read_activity,read_snapshot,run,run_timeout=300):
    """Claim an opportunity, validate the bound snapshot, execute exactly once.
    A runner receives bounded history and claim metadata. Never retry unknown
    execution. Only metadata is returned; native local output is separate.
    """
    if type(run_timeout) is not int or not 1<=run_timeout<=3600:
        raise ValueError('invalid inference timeout')
    now=clock()
    if now.tzinfo is None:
        raise ValueError('timezone required')
    # Sweep expired claims on idle ticks too. Never retry an ambiguous run.
    with store.tx() as db:
        stamp=int(now.timestamp())
        db.execute("UPDATE occurrences SET status='skipped',reason='expired' WHERE job=? AND status='scheduled' AND (due<? OR window_end<=?)",(job,stamp-59,stamp))
        db.execute("UPDATE occurrences SET status='unknown',reason='claim_expired' WHERE job=? AND status='claimed' AND deadline<?",(job,stamp))
    if not any(0<=now.timestamp()-due<60 for due in plan):
        return Result("not_due")
    try:
        activity=read_activity()
        gate=store.gate(job,now,activity,policy,rng,grace=59,run_timeout=run_timeout)
    except Exception:
        return Result("activity_unavailable")
    if not gate["wakeAgent"]:
        return Result(gate["reason"])
    claim=gate["context"]
    started=monotonic()
    def finish(status,size=0):
        result=Result(status,round((monotonic()-started)*1000),size)
        # Terminal transition and usage metadata commit atomically in our own DB.
        with store.tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS inference_runs(
                job TEXT NOT NULL,due INTEGER NOT NULL,status TEXT NOT NULL,
                elapsed_ms INTEGER NOT NULL,response_bytes INTEGER NOT NULL,
                input_tokens INTEGER,output_tokens INTEGER,cache_read_tokens INTEGER,
                cache_write_tokens INTEGER,PRIMARY KEY(job,due))""")
            if db.execute("UPDATE occurrences SET status=? WHERE job=? AND due=? AND status='claimed'",(status,job,claim["due"])).rowcount!=1:
                return Result("unknown",result.elapsed_ms)
            db.execute("INSERT INTO inference_runs VALUES (?,?,?,?,?,?,?,?,?)",
                       (job,claim["due"],status,result.elapsed_ms,size,None,None,None,None))
        return result
    try:
        snapshot=read_snapshot()
        latest=read_activity()
        if snapshot.revision!=activity.revision or latest.revision!=activity.revision or policy.blocked(latest,clock()) or clock().timestamp()>claim["deadline"]:
            return finish("stale")
        history=tuple(project(snapshot.messages,scope))
    except Exception:
        return finish("failed")
    # No direct message API is exposed here. The native adapter must be local-only.
    try:
        response=run(claim,history)
        if not isinstance(response,str):
            raise TypeError("invalid native result")
    except Exception:
        return finish("unknown")
    try:
        latest=read_activity()
        if latest.revision!=activity.revision or policy.blocked(latest,clock()) or clock().timestamp()>claim["deadline"]:
            return finish("stale")
    except Exception:
        return finish("stale")
    if silent_response(response):
        return finish("silent")
    return finish("generated",len(response.encode("utf8")))
