"""Two-stage dispatcher boundary. Only a successful claim can request inference.
The submit callback must register a uniquely named native one-shot, not send.
No automatic retry on uncertain registration. Real Hermes adapter is pending.
"""
from dataclasses import dataclass
import hashlib
import json

@dataclass(frozen=True)
class Submission:
    name: str
    job: str
    due: int
    deadline: int
    revision: str
    scope: str
    context: tuple
    prompt: str = ''
    toolsets: tuple = ()
    target_platform: str = ''
    interaction: dict | None = None
    context_hint: str = ''

def dispatch(store,job,now,activity,policy,rng,scope,read_messages,submit,*,grace=3600,run_timeout=None,prompt='',toolsets=(),target_platform='',gate_hook=None,rule=None,clock=None,defer_on_blocked=False):
    # This entrypoint is intended to run in a Hermes no_agent task.
    try:
        gate=store.gate(job,now,activity,policy,rng,grace=grace,run_timeout=run_timeout,defer_rule=rule if defer_on_blocked else None)
    except Exception:
        return {"status":"check_failed","wakeAgent":False}
    if not gate["wakeAgent"]:
        return {"status":gate["reason"],"wakeAgent":False}
    claim=gate["context"]
    from .core import project
    hint=""
    try:
        if gate_hook is not None:
            from .gate_hook import run,context as hook_context
            verdict=run(gate_hook,hook_context(now,activity,target_platform,claim["due"]))
            if verdict.decision=="defer":
                result=store.defer(job,claim["due"],(clock() if clock else now).astimezone(now.tzinfo),rule,rng,
                                   reason=verdict.reason,delay_minutes=gate_hook.defer_delay_minutes,max_defers=gate_hook.max_defers)
                return {**result,"wakeAgent":False}
            store.record_hook(job,claim["due"],verdict.decision,verdict.reason)
            if verdict.decision=="skip":
                return {"status":verdict.reason if verdict.reason.startswith("hook_error:") else "skipped_by_hook","wakeAgent":False}
            hint=verdict.context_hint
        context=tuple(project(read_messages(),scope))
        name="initiative-"+hashlib.sha256(json.dumps([scope,job,claim["due"]],ensure_ascii=True).encode()).hexdigest()[:32]
        def local_time(t):
            return t.astimezone(now.tzinfo).isoformat() if t is not None else None
        interaction={"sent_today":activity.sent_today,"next_contact_number":activity.sent_today+1,
                     "max_daily":policy.cap,"unanswered":activity.unanswered,
                     "last_chat":local_time(activity.last_chat),"last_sent":local_time(activity.last_sent),
                     "local_time":now.isoformat()}
        if activity.last_user_at is not None:interaction["last_user_at"]=local_time(activity.last_user_at)
        request=Submission(name,job,claim["due"],claim["deadline"],claim["revision"],scope,context,prompt,tuple(toolsets),target_platform,interaction,hint)
    except Exception:
        store.finish(job,claim["due"],"failed")
        return {"status":"context_failed","wakeAgent":False}
    try:
        submit(request)
    except Exception:
        # Registration may have succeeded before error. Never blindly resubmit.
        store.finish(job,claim["due"],"unknown")
        return {"status":"submission_unknown","wakeAgent":False}
    return {"status":"submitted","wakeAgent":False,"name":name}
