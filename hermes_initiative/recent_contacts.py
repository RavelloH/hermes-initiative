"""Bounded confirmed user-visible proactive contact history, without raw model output."""
from datetime import datetime,timezone
from contextlib import closing
from pathlib import Path
import sqlite3
from .native_delivery import decode_receipt

def read_recent(path,lanes,last_user_at=None,*,max_contacts=10,max_bytes=4096):
    path=Path(path)
    if not path.is_file():return (),set()
    if not 1<=max_contacts<=100 or not 1<=max_bytes<=32768:raise ValueError("invalid contact bounds")
    bindings={b.scope:b for b in lanes}
    if not bindings:return (),set()
    placeholders=",".join("?" for _ in bindings)
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        rows=db.execute(f"""SELECT scope,confirmed_at,receipt FROM outbox WHERE scope IN ({placeholders})
            AND state IN ('delivered','mirrored','confirmed_unmirrored') AND confirmed_at IS NOT NULL ORDER BY confirmed_at DESC,run DESC LIMIT ?""",(*bindings,max_contacts)).fetchall()
    result=[]; identities=set(); remaining=max_bytes
    for scope,stamp,receipt in rows:
        try:_,outcome=decode_receipt(receipt)
        except (ValueError,TypeError):continue
        text=outcome.text.encode("utf8")[-remaining:].decode("utf8",errors="ignore")
        if outcome.text and not text:break
        platform=bindings[scope].source
        result.append({"platform":platform,"time":datetime.fromtimestamp(stamp,timezone.utc).isoformat(),
                       "text":text,"media_only":not bool(outcome.text.strip()),
                       "user_contact_after":bool(last_user_at and last_user_at.timestamp()>stamp)})
        # The native mirror uses only the first receipt ID. Deduplicate
        # only exact IDs, not matching text, and only included contacts.
        identities.add((scope,outcome.ids[0]))
        remaining-=len(text.encode("utf8"))
        if remaining<=0:break
    return tuple(reversed(result)),identities
