"""One schedule per profile data directory; preserve legacy run identities."""
from contextlib import closing
from pathlib import Path
import sqlite3

PROFILE_JOB="inference-profile-v1"

def ensure_key(store,now):
    """Adopt an existing day's plan without rewriting any native run keys."""
    day=now.date().isoformat()
    with store.tx() as db:
        db.execute("CREATE TABLE IF NOT EXISTS profile_schedule_days(day TEXT PRIMARY KEY,job TEXT NOT NULL)")
        row=db.execute("SELECT job FROM profile_schedule_days WHERE day=?",(day,)).fetchone()
        if row:return row[0]
        keys=[r[0] for r in db.execute("SELECT job FROM plans WHERE day=? AND job LIKE 'inference-%' ORDER BY job",(day,))]
        if len(keys)>1:
            # Previous versions could sample twice after a rebind. Do not
            # silently choose a plan or invent extra budget. Operator review.
            raise RuntimeError("multiple legacy daily plans; review before scheduling")
        key=keys[0] if keys else PROFILE_JOB
        db.execute("INSERT INTO profile_schedule_days VALUES (?,?)",(day,key))
        return key

def read_key(path,now,legacy_key):
    """Read only; support pre-upgrade native guards until the first new tick."""
    path=Path(path)
    if not path.is_file():return legacy_key
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='profile_schedule_days'").fetchone():
            row=db.execute("SELECT job FROM profile_schedule_days WHERE day=?",(now.date().isoformat(),)).fetchone()
            if row:return row[0]
        keys=[r[0] for r in db.execute("SELECT job FROM plans WHERE day=? AND job LIKE 'inference-%'",(now.date().isoformat(),))]
        if len(keys)>1:raise RuntimeError("multiple legacy daily plans")
        return keys[0] if keys else legacy_key
