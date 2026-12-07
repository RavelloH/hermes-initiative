"""Operator-only recovery; never sends, invents receipts, or reopens a run."""
from contextlib import closing
from pathlib import Path
import math,re,sqlite3,time
from .outbox import Outbox
from .native_delivery import decode_receipt

def unresolved(path):
    path=Path(path)
    if not path.is_file():return []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        return [{"run":r,"state":s,"deadline":d} for r,s,d in db.execute(
            "SELECT run,state,deadline FROM outbox WHERE state IN ('sending','unknown','delivered') ORDER BY deadline LIMIT 100")]

def resolve(root,run,decision,*,reason,confirmed_at=None,now=None):
    """Call only under the runtime lock, with the checker removed.

    'confirmed' is an operator attestation, not a platform receipt.
    'close' abandons an unknown result without asserting nondelivery.
    'retain-confirmed' accepts a real receipt without mirroring history.
    """
    root=Path(root)
    if (root/"inference-enabled").exists():raise PermissionError("stop inference before recovery")
    if not isinstance(run,str) or not re.fullmatch(r"[0-9a-f]{64}",run):raise ValueError("exact run ID required")
    if not isinstance(reason,str) or not reason.strip() or len(reason.encode("utf8"))>512:raise ValueError("operator reason required (max 512 bytes)")
    stamp=time.time() if now is None else now
    path=root/"outbox.db"
    if not path.is_file() or path.is_symlink():raise ValueError("missing outbox")
    ledger=root/"inference.db"
    due=None
    if ledger.is_file():
        with closing(sqlite3.connect(ledger.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "bridge_intents" in tables and db.execute("SELECT 1 FROM bridge_intents WHERE run=? AND status='pending'",(run,)).fetchone():
                raise PermissionError("revoke pending delivery before recovery")
            if "native_links" in tables:
                row=db.execute("SELECT due FROM native_links WHERE run=?",(run,)).fetchone()
                if row:due=row[0]
    box=Outbox(path)
    with box.tx() as db:
        row=db.execute("SELECT state,receipt,confirmed_at,deadline FROM outbox WHERE run=?",(run,)).fetchone()
        if row is None:raise ValueError("unknown run")
        prior,receipt,previous,deadline=row
        # Never interfere with an adapter that may still be sending.
        if prior not in ("unknown","delivered") or stamp<=deadline+120:
            raise PermissionError("only expired unknown or confirmed-unmirrored delivery may be resolved")
        if decision=="confirmed" and prior=="unknown":
            if type(confirmed_at) not in (float,int) or not math.isfinite(confirmed_at) or not 0<confirmed_at<=stamp or (due is not None and confirmed_at<due):
                raise ValueError("valid observed delivery timestamp required")
            state="operator_confirmed";sent=confirmed_at
        elif decision=="close" and prior=="unknown" and confirmed_at is None:
            state="operator_closed";sent=None
        elif decision=="retain-confirmed" and prior=="delivered" and confirmed_at is None:
            decode_receipt(receipt)
            if previous is None:raise ValueError("missing original confirmation timestamp")
            state="confirmed_unmirrored";sent=previous
        else:raise ValueError("resolution incompatible with delivery state")
        # Separate audit table preserves installations with historical manually
        # created operator_reconciliations tables of a different schema.
        db.execute("""CREATE TABLE IF NOT EXISTS recovery_audit(
            run TEXT PRIMARY KEY,prior_state TEXT NOT NULL,resolution TEXT NOT NULL,
            resolved_at REAL NOT NULL,confirmed_at REAL,reason TEXT NOT NULL)""")
        db.execute("INSERT INTO recovery_audit VALUES (?,?,?,?,?,?)",(run,prior,decision,stamp,sent,reason.strip()))
        db.execute("UPDATE outbox SET state=?,confirmed_at=? WHERE run=?",(state,sent,run))
    return {"ok":True,"run":run,"state":state,"confirmed_at":sent,"replayed":False}
