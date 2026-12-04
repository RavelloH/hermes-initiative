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

def dispatch(store,job,now,activity,policy,rng,scope,read_messages,submit,*,grace=3600,run_timeout=None,prompt='',toolsets=(),target_platform=''):
    # This entrypoint is intended to run in a Hermes no_agent task.
    try:
        gate=store.gate(job,now,activity,policy,rng,grace=grace,run_timeout=run_timeout)
    except Exception:
        return {"status":"check_failed","wakeAgent":False}
    if not gate["wakeAgent"]:
        return {"status":gate["reason"],"wakeAgent":False}
    claim=gate["context"]
    from .core import project
    try:
        context=tuple(project(read_messages(),scope))
        name="initiative-"+hashlib.sha256(json.dumps([scope,job,claim["due"]],ensure_ascii=True).encode()).hexdigest()[:32]
        request=Submission(name,job,claim["due"],claim["deadline"],claim["revision"],scope,context,prompt,tuple(toolsets),target_platform)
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
