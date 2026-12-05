"""Observe receipts from Hermes' native response renderer.

Photon's inherited image batch discards per-image IDs. Route its attachment
pipeline through this per-call facade, without mutating the shared adapter.
The durable Initiative outbox owns no-replay recovery for proactive sends.
"""
from dataclasses import dataclass
from .decision import silent_response

@dataclass(frozen=True)
class RenderOutcome:
    status: str
    ids: tuple[str,...]=()
    text: str=""
    expected: int=0

def classify(results,expected,text=""):
    ids=[]
    complete=expected>0 and bool(results)
    for result in results:
        raw=getattr(result,"raw_response",None)
        good=(getattr(result,"success",False) is True and not getattr(result,"link_fallback",False)
              and not (isinstance(raw,dict) and (raw.get("partial_overflow") or raw.get("failure_notice_sent"))))
        if not good:
            complete=False
            continue
        parts=(*getattr(result,"continuation_message_ids",()),getattr(result,"message_id",None))
        if any(not isinstance(i,str) or not i.strip() or i in ids for i in parts) or len(set(parts))!=len(parts):
            complete=False
            continue
        ids.extend(parts)
    if complete and len(ids)>=expected:
        return RenderOutcome("confirmed",tuple(ids),text,expected)
    return RenderOutcome("partial_or_unknown" if ids else "unknown",tuple(ids),text,expected)

class Observer:
    """Per-call facade; never monkey-patch the shared adapter or gateway."""
    def __init__(self,adapter,*,no_replay=False):
        self.adapter=adapter
        self.no_replay=no_replay
        self.photon=getattr(getattr(adapter,"platform",None),"value",None)=="photon"
        self.results=[]
        self.text_results=[]
        self.media_results=[]
        self.expected=0
        self.media_expected=0
        self.text=""
    def __getattr__(self,name):
        return getattr(self.adapter,name)
    async def _extract_response_content(self,*a,**kw):
        x=await self.adapter._extract_response_content(*a,**kw)
        self.text=x.text_content
        self.media_expected=len(x.images)+len(x.media_files)+len(x.local_files)
        self.expected=int(bool(x.text_content))+self.media_expected
        return x
    def _record(self,result,callback,group):
        self.results.append(result)
        group.append(result)
        callback(result)
    def outcome(self):
        all_results=classify(self.results,self.expected,self.text)
        if all_results.status!='confirmed':return all_results
        for expected,group in ((int(bool(self.text)),self.text_results),(self.media_expected,self.media_results)):
            if (expected and classify(group,expected).status!='confirmed') or (not expected and group):
                return RenderOutcome('partial_or_unknown',all_results.ids,self.text,self.expected)
        # Photon sends one result per actual attachment. Continuation IDs
        # belonging to a single result cannot stand in for another image.
        if self.photon and (len(self.media_results)!=self.media_expected or
                any(classify([r],1).status!="confirmed" for r in self.media_results)):
            return RenderOutcome('partial_or_unknown',all_results.ids,self.text,self.expected)
        return all_results
    async def _send_final_text(self,event,key,text,metadata,is_ephemeral,ttl,record_delivery):
        if self.no_replay:
            from gateway.platforms.base import BasePlatformAdapter
            if type(self.adapter)._send_final_text is not BasePlatformAdapter._send_final_text or type(self.adapter).send_final_ledgered is not BasePlatformAdapter.send_final_ledgered:
                raise RuntimeError("unsupported native final delivery override")
            return await BasePlatformAdapter._send_final_text(self,event,key,text,metadata,is_ephemeral,ttl,
                                                lambda r:self._record(r,record_delivery,self.text_results))
        return await self.adapter._send_final_text(event,key,text,metadata,is_ephemeral,ttl,
                                                   lambda r:self._record(r,record_delivery,self.text_results))
    async def send_final_ledgered(self,*args,**kwargs):
        from gateway.platforms.base import BasePlatformAdapter
        return await BasePlatformAdapter.send_final_ledgered(self,*args,**kwargs)
    def _final_delivery_adapter(self,source):
        if self.adapter._final_delivery_adapter(source) is not self.adapter:
            raise RuntimeError("native transport changed")
        return self
    async def _record_delivery_obligation(self,*args,**kwargs):
        # Initiative's durable outbox owns recovery for this call only.
        return None
    async def _send_with_retry(self,chat_id,content,reply_to=None,metadata=None,**kwargs):
        # No gateway retry/fallback for an uncertain proactive send.
        return await self.adapter.send(chat_id=chat_id,content=content,reply_to=reply_to,metadata=metadata)
    async def _send_image_batch(self,event,images,metadata,human_delay,record_delivery):
        """Photon only: observe each actual send, not a lossy batch summary."""
        import asyncio
        from urllib.request import url2pathname
        from gateway.platforms.base import SendResult
        for url,alt in images:
            if human_delay>0:await asyncio.sleep(human_delay)
            try:
                # Fence replacement of the live transport before each image.
                self._final_delivery_adapter(event.source)
                if url.startswith("file://"):
                    sender,kwargs=self.adapter.send_image_file,{"image_path":url2pathname(url[7:])}
                elif self.adapter._is_animation_url(url):
                    sender,kwargs=self.adapter.send_animation,{"animation_url":url}
                else:
                    sender,kwargs=self.adapter.send_image,{"image_url":url}
                result=await sender(chat_id=event.source.chat_id,**kwargs,caption=alt or None,metadata=metadata)
            except Exception:
                result=SendResult(success=False,error="Photon image send outcome uncertain")
            # No aggregate success, no fallback/retry of an uncertain send.
            record_delivery(result)

    async def _deliver_media_attachments(self,*args,**kwargs):
        from gateway.platforms.base import BasePlatformAdapter
        return await BasePlatformAdapter._deliver_media_attachments(self,*args,**kwargs)

    async def _deliver_attachments(self,event,extracted,metadata,*,anything_sent,record_delivery):
        record=lambda r:self._record(r,record_delivery,self.media_results)
        if self.photon:
            from gateway.platforms.base import BasePlatformAdapter
            # Both URL images and native MEDIA/local files must dispatch via
            # the facade. Refuse incompatible overrides rather than bypassing
            # a platform-specific delivery contract.
            if (type(self.adapter)._deliver_attachments is not BasePlatformAdapter._deliver_attachments or
                    type(self.adapter)._deliver_media_attachments is not BasePlatformAdapter._deliver_media_attachments or
                    type(self.adapter)._send_image_batch is not BasePlatformAdapter._send_image_batch):
                raise RuntimeError("unsupported Photon attachment delivery override")
            return await BasePlatformAdapter._deliver_attachments(self,event,extracted,metadata,anything_sent=anything_sent,
                                                                   record_delivery=record)
        return await self.adapter._deliver_attachments(event,extracted,metadata,anything_sent=anything_sent,record_delivery=record)

async def render(adapter,binding,body,*,source=None,no_replay=False):
    """Use exact DM source and native response handling; no fake inbound admission."""
    from gateway.config import Platform
    from gateway.session import SessionSource
    from gateway.platforms.event import MessageEvent
    from gateway.session_ingress import deliver_response
    if silent_response(body):
        return RenderOutcome("silent")
    if binding.source!=getattr(getattr(adapter,"platform",None),"value",None):
        raise PermissionError("adapter mismatch")
    # The caller must resolve the correct profile owner and current lane first.
    if source is None:
        source=SessionSource(platform=Platform(binding.source),chat_id=binding.chat_id,
                             chat_type="dm",user_id=binding.user_id,thread_id=binding.thread_id)
    if (getattr(source.platform,"value",None),str(source.chat_id),str(source.user_id),source.thread_id)!=(binding.source,binding.chat_id,binding.user_id,binding.thread_id) or source.chat_type not in ("dm","private","direct"):
        raise PermissionError("source mismatch")
    event=MessageEvent(text="",source=source,internal=True)
    observer=Observer(adapter,no_replay=no_replay)
    try:
        native_ok=await deliver_response(observer,event,binding.session_key,body)
    except Exception:
        result=observer.outcome()
        return RenderOutcome("partial_or_unknown" if result.ids else "unknown",result.ids,result.text,result.expected)
    result=observer.outcome()
    if not native_ok and result.status=="confirmed":
        return RenderOutcome("partial_or_unknown",result.ids,result.text,result.expected)
    return result
