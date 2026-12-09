import json,unittest,time
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import MagicMock,patch
from hermes_initiative.native_history import Binding
from hermes_initiative.pairing import apply,label,source_binding
from hermes_initiative.runtime import config
from hermes_initiative.management import apply as manage

class PairingTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        def cleanup():
            # Windows may briefly retain SQLite journal directory entries.
            for attempt in range(5):
                try:
                    t.cleanup()
                    return
                except OSError as exc:
                    if getattr(exc,"winerror",None) not in (32,145) or attempt==4:
                        raise
                    time.sleep(.1*(attempt+1))
        self.addCleanup(cleanup)
        self.home=Path(t.name);self.root=self.home/"plugins"/"initiative"
        self.root.mkdir(parents=True);self.data=self.home/"plugin-data"/"fixture"
        self.data.mkdir(parents=True)
        self.a=Binding("photon","a","a","a", "old-thread")
        self.b=Binding("telegram","b","b","b")
        self.c=Binding("discord","c","c","c")
        self.raw={"enabled":True,"binding":asdict(self.a),"delivery_mode":"auto","prompt":"preserve","gate_hook":{"script":str(self.home/"hook.py")}}
        self.write(self.raw)
        self.ctx=MagicMock()
        self.ctx.set_config.side_effect=lambda k,v:self.write({**config(self.home),**v})
        self.clock=100
        p=patch("hermes_cli.config.get_hermes_home",return_value=str(self.home));p.start();self.addCleanup(p.stop)
        p=patch("hermes_initiative.revocation.revoke_pending");self.revoke=p.start();self.addCleanup(p.stop)
    def write(self,raw):
        (self.home/"config.yaml").write_text(json.dumps({"plugins":{"enabled":["initiative"],"entries":{"initiative":{"settings":{"inference":raw}}}}}))
    def call(self,b,action,arg=None):
        return apply(self.ctx,self.root,self.data,b,action,arg,clock=lambda:self.clock,validate=lambda b:None)
    def codes(self):
        code=self.call(self.a,"link")["next"].split()[-1]
        confirm=self.call(self.b,"join",code)["next"].split()[-1]
        return code,confirm
    def test_two_sided_pairing_no_privilege_before_confirm(self):
        code,confirm=self.codes()
        self.assertEqual(config(self.home),self.raw)
        with self.assertRaises(PermissionError):self.call(self.b,"confirm",confirm)
        with self.assertRaises(PermissionError):self.call(self.c,"join",code)
        with self.assertRaises(PermissionError):self.call(self.a,"confirm",code)
        self.assertTrue(self.call(self.a,"confirm",confirm)["ok"])
        self.assertEqual(config(self.home),{**self.raw,"linked_channels":[asdict(self.b)]})
        with self.assertRaises(PermissionError):self.call(self.a,"confirm",confirm)
        self.revoke.assert_called_once()
    def test_expiry_and_config_fence(self):
        code=self.call(self.a,"link")["next"].split()[-1]
        self.clock=700
        with self.assertRaises(PermissionError):self.call(self.b,"join",code)
        self.clock=701
        _,confirm=self.codes()
        self.write({**self.raw,"prompt":"changed"})
        with self.assertRaises(PermissionError):self.call(self.a,"confirm",confirm)
        self.ctx.set_config.assert_not_called()
    def test_owner_only_invite_and_remove_and_promote(self):
        with self.assertRaises(PermissionError):self.call(self.c,"link")
        _,confirm=self.codes();self.call(self.a,"confirm",confirm)
        with self.assertRaises(PermissionError):self.call(self.b,"primary",label(self.a))
        self.call(self.a,"primary",label(self.b))
        raw=config(self.home)
        self.assertEqual(raw["binding"],asdict(self.b))
        self.assertEqual(raw["linked_channels"],[asdict(self.a)])
        self.assertTrue(raw["enabled"])
        with self.assertRaises(PermissionError):self.call(self.a,"channels")
        self.call(self.b,"unlink",label(self.a))
        self.assertEqual(config(self.home)["linked_channels"],[])
    def test_stop_does_not_allow_arbitrary_rebind(self):
        self.write({**self.raw,"enabled":False})
        with self.assertRaises(PermissionError):
            manage(self.ctx,self.root,self.data,"rebind",resolve=lambda *a:self.c)
        self.ctx.set_config.assert_not_called()
    def test_source_binding_rejects_group_local_and_mismatch(self):
        source=NS(platform=NS(value="telegram"),chat_type="dm",chat_id="b",user_id="b",thread_id=None)
        with patch("persistence_assembly.open_persistence_reader",return_value=MagicMock()),patch("hermes_initiative.pairing._resolve_exact",return_value="sid"):
            self.assertEqual(source_binding(self.home,source,"sid","b","telegram"),self.b)
            with self.assertRaises(PermissionError):source_binding(self.home,source,"other","b","telegram")
            source.chat_type="group"
            with self.assertRaises(PermissionError):source_binding(self.home,source,"sid","b","telegram")
