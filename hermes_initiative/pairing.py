"""Direct native slash-command pairing; never grant a route from model arguments."""
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
import hashlib,hmac,json,secrets,sqlite3,time
from .native_activity import parse_binding
from .native_history import Binding,_resolve_exact
from .channels import configured
from .runtime import config
from .management import fingerprint

TTL=600

def digest(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()

def label(binding):
    return digest(binding.scope)[:16]

def source_binding(home,source,session_id,session_key,platform):
    from persistence_assembly import open_persistence_reader
    p=getattr(getattr(source,"platform",None),"value",None)
    if not p or p!=platform or p in ("local","cli","cron","tool","web") or getattr(source,"chat_type",None) not in ("dm","private","direct"):
        raise PermissionError("established private messaging chat required")
    if not all((session_id,session_key,getattr(source,"chat_id",None),getattr(source,"user_id",None))):
        raise PermissionError("send a normal chat message first")
    b=Binding(p,str(source.chat_id),str(source.user_id),session_key,getattr(source,"thread_id",None))
    with open_persistence_reader(home) as db:
        if _resolve_exact(db,b)!=session_id:raise PermissionError("private session identity mismatch")
    return b

def apply(ctx,root,data,b,action,arg=None,*,clock=time.time,validate=None):
    from hermes_cli.config import get_hermes_home
    from .revocation import revoke_pending
    from .shadow import settings
    data=Path(data).resolve();home=data.parent.parent
    if home!=Path(get_hermes_home()).resolve() or Path(root).resolve()!=home/"plugins"/"initiative":
        raise PermissionError("profile identity mismatch")
    data.mkdir(parents=True,exist_ok=True)
    if (data/"pairing.db").is_symlink():raise PermissionError("invalid pairing path")
    with closing(sqlite3.connect(data/"config-lock.db",timeout=5,isolation_level=None)) as lock,closing(sqlite3.connect(data/"runtime-lock.db",timeout=5,isolation_level=None)) as runtime:
        lock.execute("BEGIN IMMEDIATE");runtime.execute("BEGIN IMMEDIATE")
        raw=config(home)
        channels=configured(raw)
        owner=b==channels.primary
        if action!="join" and not owner:raise PermissionError("primary owner chat required")
        now=clock()
        with closing(sqlite3.connect(data/"pairing.db",timeout=5,isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS invitation(id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT NOT NULL,
                security_hash TEXT NOT NULL,expires REAL NOT NULL,request_hash TEXT NOT NULL,
                candidate TEXT,approval_hash TEXT)""")
            if action=="channels":
                return {"ok":True,"channels":[{"id":label(x),"platform":x.source,"primary":x==channels.primary} for x in channels.lanes],"delivery_mode":channels.mode}
            if action=="link":
                if len(channels.lanes)>=16:raise ValueError("channel limit reached")
                token=secrets.token_urlsafe(18)
                db.execute("INSERT OR REPLACE INTO invitation VALUES (1,?,?,?,?,NULL,NULL)",(b.scope,fingerprint(raw),now+TTL,digest(token)))
                db.commit()
                return {"ok":True,"next":"/initiative join "+token,"expires_in_seconds":TTL}
            if action=="cancel-link":
                db.execute("DELETE FROM invitation");db.commit()
                return {"ok":True}
            if action in ("join","confirm"):
                row=db.execute("SELECT owner,security_hash,expires,request_hash,candidate,approval_hash FROM invitation WHERE id=1").fetchone()
                if not row or row[0]!=channels.primary.scope or row[1]!=fingerprint(raw) or now>=row[2] or not isinstance(arg,str) or not 1<=len(arg)<=128:
                    raise PermissionError("invalid or expired pairing")
                if action=="join":
                    if b in channels.lanes or b.session_key in {x.session_key for x in channels.lanes} or row[4] is not None or not hmac.compare_digest(row[3],digest(arg)):
                        raise PermissionError("invalid or expired pairing")
                    token=secrets.token_urlsafe(18)
                    db.execute("UPDATE invitation SET candidate=?,approval_hash=? WHERE id=1",(json.dumps(asdict(b)),digest(token)))
                    db.commit()
                    return {"ok":True,"next":"/initiative confirm "+token,"instruction":"Run this command in the original primary private chat."}
                if not row[4] or not row[5] or not hmac.compare_digest(row[5],digest(arg)):
                    raise PermissionError("invalid or expired pairing")
                candidate=parse_binding(json.loads(row[4]))
                if validate is None:
                    from persistence_assembly import open_persistence_reader
                    with open_persistence_reader(home) as reader:_resolve_exact(reader,candidate)
                else:validate(candidate)
                changes={"linked_channels":[asdict(x) for x in (*channels.lanes[1:],candidate)]}
            elif action in ("unlink","primary"):
                matches=[x for x in channels.lanes[1:] if label(x)==arg]
                if len(matches)!=1:raise ValueError("exact linked channel ID required; use channels")
                candidate=matches[0]
                others=[x for x in channels.lanes[1:] if x!=candidate]
                if action=="unlink":changes={"linked_channels":[asdict(x) for x in others]}
                else:
                    if validate is None:
                        from persistence_assembly import open_persistence_reader
                        with open_persistence_reader(home) as reader:_resolve_exact(reader,candidate)
                    else:validate(candidate)
                    # Both identities were already linked; preserve the old
                    # primary as a secondary and switch management owner.
                    changes={"binding":asdict(candidate),"linked_channels":[asdict(x) for x in (channels.primary,*others)]}
            else:raise ValueError("unknown channel command")
            proposed={**raw,**changes}
            settings(proposed)
            if config(home)!=raw:raise RuntimeError("configuration changed")
            # Revoke before write; a failed write cannot resurrect old intents.
            revoke_pending(home,data.name)
            ctx.set_config("inference",changes)
            if config(home)!=proposed:raise RuntimeError("channel configuration write not verified")
            db.execute("DELETE FROM invitation");db.commit()
            return {"ok":True,"platform":candidate.source,"channel_id":label(candidate),"action":action}
