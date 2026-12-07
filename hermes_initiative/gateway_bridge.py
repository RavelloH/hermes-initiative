"""Version-sensitive in-process Gateway bridge; explicit experimental opt-in.

Only single-profile direct native messaging is supported. Never inject a turn,
construct a new bot, send to an arbitrary route, or enqueue native replay.
"""
import asyncio,logging,os,time,threading,uuid,sqlite3
from contextlib import contextmanager,closing
from pathlib import Path
from datetime import datetime,timezone
from .runtime import config
from .management import fingerprint,policy
from .shadow import settings
from .native_history import current_revision
from .native_candidate import read_candidate
from .native_links import Links
from .native_results import record_completed
from .native_delivery import deliver,sync,decode_receipt
from .outbox import Outbox
from .core import Store,Activity
from .interaction import activity
from .bridge_intents import pending,finish_intent

log=logging.getLogger(__name__)

async def route(owner,home,binding,sid):
    if not owner._plugin_injection_accepting() or getattr(owner.config,"multiplex_profiles",False):
        return None
    if not owner._plugin_messaging_session_owned(binding.session_key,plugin_home=home,plugin_id="initiative"):
        return None
    entry=await owner.async_session_store.lookup_by_session_key(binding.session_key)
    if entry is None or str(entry.session_id)!=sid or entry.origin is None:return None
    source=owner._restored_source(entry)
    if source is None or (getattr(source.platform,"value",None),str(source.chat_id),str(source.user_id),source.thread_id)!=(binding.source,binding.chat_id,binding.user_id,binding.thread_id) or source.chat_type not in ("dm","private","direct"):
        return None
    if not owner._plugin_injection_authorized(source,plugin_id="initiative",target=f"session={binding.session_key}"):
        return None
    if not owner._plugin_origin_admissible(source,plugin_home=home,plugin_id="initiative"):
        return None
    adapter=owner._delivery_adapter_for(source)
    if adapter is None or getattr(getattr(adapter,"platform",None),"value",None)!=binding.source or owner.adapters.get(source.platform) is not adapter:
        return None
    return source,adapter

@contextmanager
def claim_lock(root):
    with closing(sqlite3.connect(Path(root)/"runtime-lock.db",timeout=1,isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:yield
        finally:db.rollback()

async def process(owner,home,root,*,clock=None):
    from persistence_assembly import open_persistence,profile_scope
    home,root=Path(home).resolve(),Path(root).resolve()
    if root.parent!=(home/"plugin-data").resolve():return "wrong_profile"
    raw=config(home)
    enabled,tz,rule=settings(raw)
    if not enabled or not raw.get("delivery_enabled") or not (root/"inference-enabled").is_file():return "disabled"
    if not (root/"inference.db").is_file():return "no_runs"
    if not owner._plugin_injection_accepting() or getattr(owner.config,"multiplex_profiles",False):return "gateway_unavailable"
    clock=clock or (lambda:datetime.now(timezone.utc))
    from .channels import configured,enabled as group_enabled,group_activity,verify,publish_availability
    channels=configured(raw)
    store=Store(root/"inference.db")
    links=Links(store.path)
    box=Outbox(root/"outbox.db")
    if group_enabled(raw):
        available=[]
        for b in channels.lanes:
            try:
                sid,_=current_revision(home,b)
                if await route(owner,home,b,sid) is not None:available.append(b.scope)
            except Exception:
                # A route whose ownership/admissibility cannot be proven is
                # never advertised as eligible for a new contact.
                continue
        if fingerprint(config(home))==fingerprint(raw):
            publish_availability(store,fingerprint(raw),available,clock().timestamp())
    # Reconcile confirmed receipts first. Never send again during recovery.
    with box.tx() as db:
        mirrors=db.execute("SELECT run,scope,revision,receipt FROM outbox WHERE state='delivered'").fetchall()
    for run,scope,rev,receipt in mirrors:
        binding=channels.by_scope(scope)
        if binding is None:continue
        try:
            sid,_=decode_receipt(receipt)
            if current_revision(home,binding)[0]!=sid:continue
            if await route(owner,home,binding,sid) is None:continue
            with open_persistence(profile_scope(home=home),eager=True) as db:
                holder=f"pid={os.getpid()}:turn=initiative-{uuid.uuid4().hex}"
                if db.coordination.try_acquire_turn_lease(session_id=sid,holder=holder,ttl_seconds=120,patience_s=.1):
                    try:sync(box,db,home,binding,run=run,revision=rev,receipt=receipt,lease_holder=holder)
                    finally:db.coordination.release_turn_lease(session_id=sid,holder=holder)
        except Exception as exc:
            # Preserve unresolved receipt and fail closed for new contacts,
            # but do not prevent recovery of other confirmed deliveries.
            log.warning("Initiative mirror recovery deferred: %s",type(exc).__name__)
    if raw.get("pause_until",0)>clock().timestamp():return "paused"
    from .cadence import autonomous_pause
    for run,hash_,scope,rev,deadline,window,status in pending(store):
        now=clock().astimezone(tz)
        if autonomous_pause(store.path,raw,now.timestamp(),except_run=run)>now.timestamp():
            finish_intent(store,run,"stale");continue
        binding=channels.by_scope(scope)
        if hash_!=fingerprint(raw) or binding is None or deadline is None or window is None or now.timestamp()>=min(deadline,window):
            finish_intent(store,run,"stale");continue
        if status in ("cancelled","failed","skipped"):
            finish_intent(store,run,status);continue
        if links.observe(run)!="completed_local":continue
        record_completed(links,run,home,finalize_occurrence=True)
        candidate=read_candidate(home,links,run)
        if candidate.status!="generated":
            if candidate.status in ("silent","oversize","unverified"):finish_intent(store,run,candidate.status)
            continue
        sid,current=current_revision(home,binding)
        if current!=rev:
            finish_intent(store,run,"stale");continue
        from .cadence import frozen_config
        try: run_config=frozen_config(store,run,raw)
        except (ValueError,PermissionError):
            finish_intent(store,run,"stale");continue
        pair=await route(owner,home,binding,sid)
        if pair is None:continue
        source,adapter=pair
        with open_persistence(profile_scope(home=home),eager=True) as db:
            holder=f"pid={os.getpid()}:turn=initiative-{uuid.uuid4().hex}"
            if not db.coordination.try_acquire_turn_lease(session_id=sid,holder=holder,ttl_seconds=120,patience_s=.1):continue
            try:
                if fingerprint(config(home))!=fingerprint(raw) or not (root/"inference-enabled").is_file() or not owner._plugin_injection_accepting():
                    finish_intent(store,run,"stale");continue
                check=await route(owner,home,binding,sid)
                if check is None or check[1] is not adapter:continue
                def latest():
                    if autonomous_pause(store.path,config(home),clock().timestamp(),except_run=run)>clock().timestamp():raise RuntimeError("autonomous pause")
                    if fingerprint(config(home))!=fingerprint(raw) or not (root/"inference-enabled").is_file() or not owner._plugin_injection_accepting():
                        raise RuntimeError("configuration changed")
                    with store.tx() as local:
                        if local.execute("SELECT status FROM bridge_intents WHERE run=?",(run,)).fetchone()!=("pending",):
                            raise RuntimeError("delivery revoked")
                    if group_enabled(raw):
                        group=group_activity(home,channels,root,clock().astimezone(tz),target=binding)
                        with store.tx() as local:
                            if not verify(local,run,group):raise RuntimeError("linked activity changed")
                        return group.activity
                    return activity(home,binding,root,clock().astimezone(tz))
                result=await asyncio.wait_for(deliver(box,db,home,binding,run=run,session_id=sid,
                    snapshot=Activity(rev),body=candidate.body,deadline=min(deadline,window-1),
                    policy=policy(run_config),clock=clock,read_activity=latest,adapter=adapter,
                    lease_holder=holder,source=source,no_replay=True,claim_lock=lambda:claim_lock(root)),timeout=60)
                finish_intent(store,run,result)
            except (asyncio.TimeoutError,asyncio.CancelledError):
                box.uncertain(run)
                finish_intent(store,run,"unknown")
                raise
            finally:
                db.coordination.release_turn_lease(session_id=sid,holder=holder)
        # A housekeeping invocation may initiate at most one new contact.
        break
    return "checked"

def install(ctx):
    """Wrap housekeeping only; ordinary native drain always runs unchanged."""
    from cron import scheduler
    from hermes_cli.config import get_hermes_home
    root=Path(ctx.state.data_dir).resolve()
    home=root.parent.parent
    original=scheduler.drain_delivery_queue
    lock=threading.Lock()
    closed=False
    queued=False
    task=None
    async def work(owner):
        nonlocal queued
        try:await process(owner,home,root)
        except asyncio.CancelledError:raise
        except Exception as exc:log.warning("Initiative bridge stopped this tick: %s",type(exc).__name__)
        finally:
            with lock:queued=False
    def wrapped(adapters,loop):
        nonlocal queued
        result=original(adapters,loop)
        try:
            if closed or loop is None or not loop.is_running() or Path(get_hermes_home()).resolve()!=home:return result
            if not (root/"inference-enabled").is_file() or not config(home).get("delivery_enabled"):return result
            host=ctx._manager._gateway_message_injector
            if not host:return result
            owner,inject=host
            if getattr(inject,"__self__",None) is not owner or getattr(owner,"_gateway_loop",None) is not loop:return result
            with lock:
                if closed or queued:return result
                queued=True
            def launch():
                nonlocal task,queued
                with lock:
                    if closed:queued=False;return
                    try:task=ctx.spawn_task(work(owner),name="initiative-gateway-bridge")
                    except Exception:queued=False
            try:loop.call_soon_threadsafe(launch)
            except RuntimeError:
                with lock:queued=False
        except Exception as exc:log.warning("Initiative bridge unavailable: %s",type(exc).__name__)
        return result
    scheduler.drain_delivery_queue=wrapped
    def unload():
        nonlocal closed
        with lock:
            closed=True
            if scheduler.drain_delivery_queue is wrapped:scheduler.drain_delivery_queue=original
            if task is not None and not task.done():task.get_loop().call_soon_threadsafe(task.cancel)
    ctx.on_unload(unload)
