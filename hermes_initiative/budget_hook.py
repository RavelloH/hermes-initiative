"""Advisory only: never mutate the ledger or block a tool result."""
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
import math
import sqlite3
import threading
import time
from .budget import timeouts


def make_hook(ctx, *, clock=time.time, config_reader=None, capacity=4096):
    seen=OrderedDict()
    lock=threading.Lock()

    def transform_tool_result(**kwargs):
        result=kwargs.get("result")
        if not isinstance(result,str):
            return result
        try:
            execution=ctx.current_cron_execution()
            name=str(getattr(execution,"job_name",""))
            eid=getattr(execution,"execution_id",None)
            if execution is None or not name.startswith("initiative-") or not eid:
                return result
            root=Path(ctx.state.data_dir)
            path=root/"inference.db"
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=.1)) as db:
                row=db.execute("""SELECT o.due,o.deadline,n.job_id,n.execution_id
                    FROM native_links n JOIN occurrences o ON o.job=n.job AND o.due=n.due
                    WHERE n.name=?""",(name,)).fetchone()
            if row is None:
                return result
            due,deadline,job_id,linked_execution=row
            if job_id!=execution.job_id or (linked_execution and linked_execution!=eid):
                return result
            if type(due) is not int or type(deadline) is not int or deadline<=due:
                return result
            from .runtime import config
            raw=(config_reader or config)(root.parent.parent)
            hard,soft=timeouts(raw)
            tz=timezone(timedelta(minutes=raw.get("utc_offset_minutes",480)))
            start=deadline-hard
            started=getattr(execution,"started_at",None)
            if started:
                parsed=datetime.fromisoformat(started.replace("Z","+00:00"))
                if parsed.tzinfo is not None:
                    start=parsed.timestamp()
            now=clock()
            remaining=deadline-now
            elapsed=max(0,now-start)
            if not math.isfinite(remaining):
                return result
            label=datetime.fromtimestamp(deadline,tz).strftime("%H:%M")
            pending=[]
            if elapsed>=soft or remaining<=hard-soft:
                pending.append((1,f"\n\n[Initiative 时间提醒：本轮已运行约 {round(elapsed/60,1)} 分钟，距硬截止时间（{label}）还剩约 {round(max(0,remaining)/60,1)} 分钟。请停止新的长时间探索，开始整理手记/状态并决定是否联系主人。]"))
            if remaining<=90:
                pending.append((2,f"\n\n[Initiative 紧急收尾提醒：距离硬截止时间（{label}）已不足 1.5 分钟，请立即完成必要的记录写入并输出最终回复（或 [SILENT]）。]"))
            with lock:
                for tier,message in pending:
                    key=(eid,tier)
                    if key not in seen:
                        result+=message
                        seen[key]=None
                while len(seen)>capacity:
                    seen.popitem(last=False)
            return result
        except Exception:
            return kwargs.get("result")
    return transform_tool_result


def install(ctx):
    transform=make_hook(ctx)
    def callback(**kwargs):
        original=kwargs.get("result")
        transformed=transform(**kwargs)
        # Hermes uses the first string returned by ANY transform hook. Abstain
        # when unchanged so unrelated sessions and other plugins are unaffected.
        return transformed if isinstance(transformed,str) and transformed!=original else None
    ctx.register_hook("transform_tool_result",callback)
