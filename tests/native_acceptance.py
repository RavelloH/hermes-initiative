"""Opt-in Hermes integration acceptance. Run in an offline disposable container.

Uses real native persistence and Cron APIs, not production data or credentials.
Only the external transport receipt is simulated. No model is invoked.
"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

def main():
    with TemporaryDirectory(prefix="initiative-native-acceptance-") as tmp:
        os.environ["HERMES_HOME"]=tmp
        run(Path(tmp).resolve())

def run(h):
    from dataclasses import asdict
    from datetime import datetime,timezone
    import asyncio,json,time
    from unittest.mock import patch
    from persistence_assembly import open_persistence,profile_scope
    from persistence.conversation.sessions import NewSession
    from persistence.conversation.messages import NewMessage
    from persistence.core.identity import SessionId
    from hermes_initiative.native_history import Binding,current_revision,linked_history
    from hermes_initiative.channels import configured,group_activity
    from hermes_initiative.native_delivery import deliver,decode_receipt
    from hermes_initiative.native_response import RenderOutcome
    from hermes_initiative.core import Activity,Policy
    from hermes_initiative.outbox import Outbox
    from hermes_initiative.dispatch import Submission
    from hermes_initiative.native_probe import register_dry_run
    from hermes_initiative.inference_cron import manage,status
    from hermes_initiative.compat import capabilities
    from hermes_cli.config import get_hermes_home
    from cron.jobs import get_job,remove_job

    assert Path(get_hermes_home()).resolve()==h, "refuse non-fixture profile"
    c=capabilities()
    assert c["inference_compatible"] and c["delivery_compatible"],c
    root=h/"plugins/initiative";root.mkdir(parents=True)
    (root/"inference_tick.py").write_bytes((Path(__file__).resolve().parents[1]/"inference_tick.py").read_bytes())
    data=h/"plugin-data/fixture";data.mkdir(parents=True)
    a=Binding("photon","fixture-a","fixture-a","agent:main:photon:dm:fixture-a")
    b=Binding("telegram","fixture-b","fixture-b","agent:main:telegram:dm:fixture-b")
    raw={"enabled":True,"binding":asdict(a),"linked_channels":[asdict(b)],"delivery_mode":"auto","delivery_enabled":False,"enabled_toolsets":[]}
    (h/"config.yaml").write_text(json.dumps({"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":raw}}}}}))
    with open_persistence(profile_scope(home=h),eager=True) as s:
        for idx,x in enumerate((a,b)):
            sid=SessionId("fixture-"+str(idx))
            s.sessions.create(NewSession(sid,x.source,session_key=x.session_key,chat_id=x.chat_id,user_id=x.user_id,chat_type="dm"))
            holder="pid=1:turn=fixture-"+str(idx)
            assert s.coordination.try_acquire_turn_lease(session_id=sid,holder=holder,ttl_seconds=120,patience_s=.1)
            try:s.messages.append(sid,NewMessage("user","fixture inbound "+str(idx),platform_message_id="in-"+str(idx)),turn_lease_holder=holder)
            finally:s.coordination.release_turn_lease(session_id=sid,holder=holder)
    now=datetime.now(timezone.utc)
    channels=configured(raw)
    g=group_activity(h,channels,data,now)
    assert g.target==b
    assert [r.text for r in linked_history(h,channels,b)]==["fixture inbound 0","fixture inbound 1"]
    print("PASS native private history and auto target")

    req=Submission("initiative-e2e-fixture","fixture",int(now.timestamp()),int(now.timestamp()+300),g.activity.revision,b.scope,({"role":"user","text":"fixture inbound"},),"",(),b.source,{},"",())
    native=register_dry_run(req,now=now,monitor_script="fixture-guard.py")
    j=get_job(native["id"])
    assert j["enabled"] is False and j["deliver"]=="local" and j["monitor_script"]=="fixture-guard.py"
    assert remove_job(j["id"])
    print("PASS native paused one-shot registration/removal")
    assert manage("inference-install",root,data)["ok"]
    try:assert status(root,data)["checker"]=="enabled"
    finally:assert manage("inference-remove",root,data)["ok"]
    assert status(root,data)["checker"]=="absent"
    print("PASS native checker install/status/remove")

    box=Outbox(data/"outbox.db")
    sid,rev=current_revision(h,b)
    async def simulated_transport(*a,**kw):
        return RenderOutcome("confirmed",("fixture-receipt",),"fixture proactive text",1)
    with open_persistence(profile_scope(home=h),eager=True) as s:
        holder="pid=1:turn=fixture-delivery"
        assert s.coordination.try_acquire_turn_lease(session_id=sid,holder=holder,ttl_seconds=120,patience_s=.1)
        try:
            args=dict(run="fixture-run",session_id=sid,snapshot=Activity(rev),body="fixture proactive text",deadline=int(time.time()+120),policy=Policy(),clock=lambda:datetime.now(timezone.utc),read_activity=lambda:Activity(rev),adapter=None,lease_holder=holder,no_replay=True)
            with patch("hermes_initiative.native_delivery.render",side_effect=simulated_transport) as render:
                assert asyncio.run(deliver(box,s,h,b,**args))=="mirrored"
                assert asyncio.run(deliver(box,s,h,b,**args)) in ("stale","not_claimed")
                assert render.call_count==1
        finally:s.coordination.release_turn_lease(session_id=sid,holder=holder)
    assert any(r.text=="fixture proactive text" for r in linked_history(h,channels,b))
    with box.tx() as db:
        row=db.execute("SELECT state,receipt FROM outbox WHERE run=?",("fixture-run",)).fetchone()
        assert row[0]=="mirrored" and decode_receipt(row[1])[1].ids==("fixture-receipt",)
    print("PASS native mirror and no-replay (simulated transport)")
    # Activity on the other lane must invalidate a frozen linked revision.
    g=group_activity(h,channels,data,datetime.now(timezone.utc),target=b)
    sid,_=current_revision(h,a)
    with open_persistence(profile_scope(home=h),eager=True) as s:
        holder="pid=1:turn=fixture-new-inbound"
        assert s.coordination.try_acquire_turn_lease(session_id=sid,holder=holder,ttl_seconds=120,patience_s=.1)
        try:s.messages.append(sid,NewMessage("user","fixture new inbound",platform_message_id="new-a"),turn_lease_holder=holder)
        finally:s.coordination.release_turn_lease(session_id=sid,holder=holder)
    newer=group_activity(h,channels,data,datetime.now(timezone.utc),target=b)
    assert newer.revision!=g.revision and newer.activity.revision==g.activity.revision
    assert newer.activity.unanswered==0
    print("PASS cross-channel inbound invalidates group and clears unanswered")
    print("Offline native acceptance complete; no external send or model invocation.")

if __name__=="__main__":
    main()
