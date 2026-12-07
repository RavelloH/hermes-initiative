"""Local-only automatic native one-shot bridge (development preview).

No live delivery. A pending armed native job can still fire independently of
the plugin: do not expose this adapter in production until disable/expiry
fencing has been verified. Native scheduler owns execution, not CLI run-now.
"""
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from .dispatch import Submission
from .native_probe import register_dry_run

@dataclass(frozen=True)
class Armed:
    run: str
    job_id: str
    scheduled_at: str

def arm_once(links,request,*,clock,register=register_dry_run,activate=None,guard=None):
    """Persist intent before each external step; never rearm on ambiguity."""
    now=clock()
    if now.tzinfo is None or now.timestamp()+10>=request.deadline:
        raise ValueError("insufficient execution window")
    link=links.reserve(request.scope,request.job,request.due,request.revision)
    if not links.begin_registration(link.run):
        return None
    request=Submission(link.name,request.job,request.due,request.deadline,
                       request.revision,request.scope,request.context,request.prompt,request.toolsets,request.target_platform,request.interaction,request.context_hint,request.recent_contacts)
    # Only a paused, exact local-only job may be adopted.
    monitor=guard(link.run) if guard else None
    native=register(request,now=now,monitor_script=monitor) if monitor else register(request,now=now)
    if monitor and native.get('monitor_script')!=monitor:
        raise RuntimeError('native monitor missing')
    jid=native.get("id")
    if not jid or native.get("name")!=link.name or native.get("state")!="paused" or native.get("enabled") or native.get("deliver")!="local" or native.get("failure_deliver")!="local" or native.get("attach_to_session") is not False or native.get("wrap_response") is not False or native.get("enabled_toolsets")!=list(request.toolsets):
        raise RuntimeError("unsafe native job")
    if not links.bind_job(link.run,jid):
        raise RuntimeError("native job binding conflict")
    now=clock()
    when=now+timedelta(seconds=10)
    if when.timestamp()>=request.deadline:
        return None
    if not links.begin_submission(link.run):
        return None
    if activate is None:
        from cron.jobs import rearm_oneshot
        from cron.scheduler_provider import resolve_cron_scheduler
        def activate(job_id,at):
            job=rearm_oneshot(job_id,at)
            if job is None:raise RuntimeError("native job missing")
            resolve_cron_scheduler().register_job(job)
            return job
    # An exception may have armed the job. Never automatically repeat.
    job=activate(jid,when.isoformat())
    if job.get("id")!=jid or not job.get("enabled"):
        raise RuntimeError("activation not confirmed")
    return Armed(link.run,jid,when.isoformat())
