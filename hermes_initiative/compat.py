"""Read-only runtime feature checks; do not guess an older persistence API."""
import importlib,inspect

CHECKS={
 "cron.scheduler":("drain_delivery_queue","create_job_with_scheduler_registration"),
 "cron.jobs":("create_job","rearm_oneshot","get_job","list_jobs","pause_job"),
 "cron.executions":("list_executions","get_execution"),
 "persistence_assembly":("open_persistence_reader","open_persistence","profile_scope"),
 "persistence.conversation.messages":("NewMessage","TranscriptRead","TranscriptView"),
 "persistence.authority.bindings":("cron_request_id",),
 "persistence.authority.vocabulary":("CRON_PRINCIPAL_ID",),
 "gateway.response_filters":("is_autonomous_silence_response",),
}
DELIVERY={
 "gateway.session_ingress":("deliver_response",),
 "gateway.run":("GatewayRunner",),
 "gateway.platforms.base":("BasePlatformAdapter",),
}
def check_modules(spec):
    missing=[]
    for name,attrs in spec.items():
        try:mod=importlib.import_module(name)
        except Exception:
            missing.append(name);continue
        missing.extend(f"{name}.{attr}" for attr in attrs if not hasattr(mod,attr))
    return missing

def capabilities():
    inference=check_modules(CHECKS)
    delivery=check_modules(DELIVERY)
    if not delivery:
        from gateway.run import GatewayRunner
        from gateway.platforms.base import BasePlatformAdapter
        for cls,names in (
            (GatewayRunner,("_plugin_injection_accepting","_plugin_messaging_session_owned","_plugin_injection_authorized","_plugin_origin_admissible","_restored_source","_delivery_adapter_for")),
            (BasePlatformAdapter,("_send_final_text","send_final_ledgered","_record_delivery_obligation","_final_delivery_adapter","_deliver_attachments"))):
            delivery.extend(f"{cls.__name__}.{n}" for n in names if not callable(getattr(cls,n,None)))
        from gateway.session_ingress import deliver_response
        from cron import scheduler
        for fn,params in ((deliver_response,("adapter","event","session_key","response")),(scheduler.drain_delivery_queue,("adapters","loop"))):
            if not set(params)<=set(inspect.signature(fn).parameters):delivery.append(fn.__name__+": signature")
    return {"inference_compatible":not inference,"delivery_compatible":not inference and not delivery,
            "missing_inference":inference,"missing_delivery":delivery,
            "note":"API presence checks, not end-to-end acceptance"}

def require_inference(delivery=False):
    c=capabilities()
    if not c["inference_compatible"] or (delivery and not c["delivery_compatible"]):
        raise ValueError("Incompatible Hermes runtime: "+", ".join(c["missing_inference"]+c["missing_delivery"]))
