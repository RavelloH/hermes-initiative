"""Regression tests through Hermes' actual attachment dispatch path."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from hermes_initiative.native_response import Observer,render
from hermes_initiative.native_history import Binding

try:
    from gateway.config import Platform,PlatformConfig
    from gateway.platforms.base import BasePlatformAdapter,SendResult,_ExtractedResponse
    from gateway.platforms.event import MessageEvent
    from gateway.session import SessionSource
except ImportError:
    BasePlatformAdapter=None

if BasePlatformAdapter is not None:
    class Transport(BasePlatformAdapter):
        def __init__(self,platform,receipts):
            super().__init__(PlatformConfig(enabled=True),Platform(platform))
            self.receipts=list(receipts)
            self.calls=[]
        async def connect(self,**kwargs):return True
        async def disconnect(self):pass
        async def get_chat_info(self,chat_id):return {}
        async def send(self,chat_id,content,reply_to=None,metadata=None):
            self.calls.append(("text",content))
            return SendResult(True,message_id="t3",continuation_message_ids=("t1","t2"))
        async def send_image_file(self,chat_id,image_path,caption=None,metadata=None,**kwargs):
            return self._take("file",image_path,caption,metadata)
        async def send_image(self,chat_id,image_url,caption=None,metadata=None,**kwargs):
            return self._take("url",image_url,caption,metadata)
        async def send_animation(self,chat_id,animation_url,caption=None,metadata=None,**kwargs):
            return self._take("gif",animation_url,caption,metadata)
        async def send_multiple_images(self,chat_id,images,metadata=None,human_delay=0):
            return self._take("batch",tuple(images),None,metadata)
        def _take(self,kind,path,caption,metadata):
            self.calls.append((kind,path,caption,metadata))
            r=self.receipts.pop(0)
            if isinstance(r,Exception):raise r
            return r

@unittest.skipIf(BasePlatformAdapter is None,"Hermes native APIs unavailable")
class PhotonResponseTests(unittest.IsolatedAsyncioTestCase):
    async def dispatch(self,receipts,*,platform="photon",remote=(),local=(),bare=(),text=""):
        adapter=Transport(platform,receipts)
        b=Binding(platform,"fixture-chat","fixture-user","fixture:lane")
        extracted=_ExtractedResponse(text_content=text,images=list(remote),
            media_files=[(p,False) for p in local],local_files=list(bare),
            force_document_attachments=False,pre_extract="fixture")
        adapter._extract_response_content=AsyncMock(return_value=extracted)
        result=await render(adapter,b,"fixture",no_replay=True)
        return result,adapter.calls
    async def test_single_local_image(self):
        result,calls=await self.dispatch([SendResult(True,message_id="img1")],local=("/tmp/photo 1.png",))
        self.assertEqual(result.status,"confirmed")
        self.assertEqual(result.ids,("img1",))
        self.assertEqual(result.expected,1)
        self.assertEqual(calls[0][0],"file")
        self.assertEqual(calls[0][1].replace("\\","/"),"/tmp/photo 1.png")
        self.assertIsNone(calls[0][2])
        self.assertEqual(len(calls),1)
    async def test_multiple_urls_and_local_images(self):
        result,calls=await self.dispatch([SendResult(True,message_id=f"img{i}") for i in range(4)],
            remote=(("https://example.invalid/a.png","a"),("https://example.invalid/b.gif","b")),
            local=("/tmp/c.png",),bare=("/tmp/d.png",),text="hello")
        self.assertEqual(result.status,"confirmed")
        self.assertEqual(result.ids,("t1","t2","t3","img0","img1","img2","img3"))
        self.assertEqual(result.expected,5)
        self.assertEqual([c[0] for c in calls],["text","url","gif","file","file"])
        self.assertEqual(calls[1][2],"a")
        self.assertEqual(calls[2][2],"b")
    async def test_missing_id_even_with_split_text(self):
        for bad in (None,"","  "):
            with self.subTest(bad=bad):
                result,calls=await self.dispatch([SendResult(True,message_id="img1"),SendResult(True,message_id=bad)],
                    local=("/tmp/a.png","/tmp/b.png"),text="hello")
                self.assertNotEqual(result.status,"confirmed")
                self.assertEqual([c[0] for c in calls],["text","file","file"])
    async def test_partial_failure_and_exception_no_retries(self):
        for failed in (SendResult(False,error="timeout",retryable=True),TimeoutError(),None,
                       SendResult(True,message_id="fallback",link_fallback=True)):
            with self.subTest(failed=failed):
                result,calls=await self.dispatch([SendResult(True,message_id="img1"),failed],local=("/tmp/a.png","/tmp/b.png"))
                self.assertNotEqual(result.status,"confirmed")
                self.assertEqual([c[0] for c in calls],["file","file"])
    async def test_duplicate_ids_across_attachments_and_text(self):
        for duplicate in ("img1","t2"):
            result,calls=await self.dispatch([SendResult(True,message_id="img1"),SendResult(True,message_id=duplicate)],
                local=("/tmp/a.png","/tmp/b.png"),text="hello")
            self.assertNotEqual(result.status,"confirmed")
            self.assertEqual(len(calls),3)
    async def test_one_media_result_cannot_supply_two_attachments(self):
        adapter=SimpleNamespace(platform=SimpleNamespace(value="photon"))
        o=Observer(adapter)
        o.expected=o.media_expected=2
        r=SendResult(True,message_id="img2",continuation_message_ids=("img1",))
        o.results=o.media_results=[r]
        self.assertNotEqual(o.outcome().status,"confirmed")
    async def test_other_platform_batch_unchanged(self):
        for platform in ("telegram","discord"):
            with self.subTest(platform=platform):
                result,calls=await self.dispatch([SendResult(True,message_id="img2",continuation_message_ids=("img1",))],
                    platform=platform,local=("/tmp/a.png","/tmp/b.png"),text="hello")
                self.assertEqual(result.status,"confirmed")
                self.assertEqual([c[0] for c in calls],["text","batch"])
                self.assertEqual(len(calls[1][1]),2)

    async def test_durable_unknown_never_replays(self):
        import time
        from datetime import datetime,timezone
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import MagicMock,patch
        from hermes_initiative.core import Activity,Policy
        from hermes_initiative.native_delivery import deliver
        from hermes_initiative.outbox import Outbox
        adapter=Transport("photon",[SendResult(True,message_id="img1"),SendResult(True,message_id=None)])
        b=Binding("photon","fixture-chat","fixture-user","fixture:lane")
        adapter._extract_response_content=AsyncMock(return_value=_ExtractedResponse(
            text_content="hello",images=[],media_files=[("/tmp/a.png",False),("/tmp/b.png",False)],
            local_files=[],force_document_attachments=False,pre_extract="hello"))
        with TemporaryDirectory() as tmp:
            box=Outbox(Path(tmp)/"outbox.db")
            store=MagicMock()
            store.coordination.turn_lease_expires_at.return_value=time.time()+120
            args=dict(run="test",session_id="session",snapshot=Activity("rev"),body="hello",deadline=int(time.time())+120,
                      policy=Policy(),clock=lambda:datetime.now(timezone.utc),read_activity=lambda:Activity("rev"),
                      adapter=adapter,lease_holder="fixture",no_replay=True)
            with patch("hermes_initiative.native_delivery.current_revision",return_value=("session","rev")),patch("hermes_initiative.native_delivery.sync") as sync:
                self.assertEqual(await deliver(box,store,Path(tmp),b,**args),"partial_or_unknown")
                with box.tx() as db:self.assertEqual(db.execute("SELECT state,receipt FROM outbox").fetchone(),("unknown",None))
                self.assertEqual(await deliver(box,store,Path(tmp),b,**args),"not_claimed")
                sync.assert_not_called()
            self.assertEqual([c[0] for c in adapter.calls],["text","file","file"])
