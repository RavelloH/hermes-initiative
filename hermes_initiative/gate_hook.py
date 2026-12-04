"""Operator-owned external gate. Trusted executable code, not a sandbox."""
from dataclasses import dataclass
from pathlib import Path
import json,os,stat,subprocess,sys,time,threading,signal

MAX_OUTPUT=4096
MAX_REASON=256
MAX_HINT=1024

@dataclass(frozen=True)
class HookSettings:
    script: str
    timeout_seconds: int=5
    on_error: str="allow"
    defer_delay_minutes: int=20
    max_defers: int=2

@dataclass(frozen=True)
class Verdict:
    decision: str
    reason: str=""
    context_hint: str=""

def settings(raw):
    if "gate_hook" not in raw:return None
    obj=raw["gate_hook"]
    if not isinstance(obj,dict) or set(obj)-{"script","timeout_seconds","on_error","defer_delay_minutes","max_defers"}:
        raise ValueError("invalid gate_hook settings")
    script=obj.get("script")
    if not isinstance(script,str) or not script or len(script)>4096 or "\x00" in script or not Path(script).is_absolute():
        raise ValueError("gate_hook.script must be an absolute file path")
    h=HookSettings(**obj)
    for v,lo,hi in ((h.timeout_seconds,1,30),(h.defer_delay_minutes,1,1440),(h.max_defers,0,10)):
        if type(v) is not int or not lo<=v<=hi:raise ValueError("invalid gate_hook bounds")
    if h.on_error not in ("allow","deny"):raise ValueError("invalid gate_hook.on_error")
    return h

def trusted_file(script):
    p=Path(script)
    if not p.is_absolute():raise ValueError("absolute script required")
    for part in (p,*p.parents):
        if part.is_symlink() or (hasattr(part,"is_junction") and part.is_junction()):
            raise ValueError("linked gate_hook path refused")
    if p.resolve(strict=True)!=p or not stat.S_ISREG(p.stat().st_mode):
        raise ValueError("gate_hook must be a regular canonical file")
    return p

def parse_output(output):
    if len(output)>MAX_OUTPUT:raise ValueError("output too long")
    obj=json.loads(output.decode("utf-8"))
    if not isinstance(obj,dict) or set(obj)-{"decision","reason","context_hint"}:
        raise ValueError("invalid output fields")
    decision=obj.get("decision")
    if decision not in ("allow","skip","defer"):raise ValueError("invalid decision")
    reason=obj.get("reason","")
    hint=obj.get("context_hint","")
    for value,limit in ((reason,MAX_REASON),(hint,MAX_HINT)):
        if not isinstance(value,str) or len(value.encode("utf-8"))>limit or any(ord(c)<32 and c not in "\n\t" for c in value):
            raise ValueError("invalid output text")
    return Verdict(decision," ".join(reason.split()),hint if decision=="allow" else "")

def context(now,activity,platform,due):
    def age(t):
        return max(0,int((now-t).total_seconds())) if t is not None else None
    return {"now_iso":now.isoformat(),"utc_offset_minutes":int(now.utcoffset().total_seconds()//60),
            "sent_today":activity.sent_today,"unanswered":activity.unanswered,
            "last_chat_age_seconds":age(activity.last_chat),"last_sent_age_seconds":age(activity.last_sent),
            "platform":platform,"due":due}

def bounded_output(p,h,ctx,env):
    # A bounded reader never accumulates more than MAX_OUTPUT+1 bytes.
    # On POSIX isolate the process group for timeout/overflow cleanup.
    deadline=time.monotonic()+h.timeout_seconds
    proc=subprocess.Popen([sys.executable,"-I",str(p)],stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          cwd=p.parent,env=env,start_new_session=(os.name!="nt"))
    result=[]
    def read():
        try:result.append(proc.stdout.read(MAX_OUTPUT+1))
        except OSError:result.append(None)
        finally:proc.stdout.close()
    reader=threading.Thread(target=read,daemon=True)
    reader.start()
    try:
        try:proc.stdin.write(json.dumps(ctx,ensure_ascii=False).encode("utf-8"))
        except BrokenPipeError:pass
        finally:
            try:proc.stdin.close()
            except BrokenPipeError:pass
        reader.join(max(0,deadline-time.monotonic()))
        if reader.is_alive():raise subprocess.TimeoutExpired(str(p),h.timeout_seconds)
        if not result or result[0] is None:raise HookError("stdout_unavailable")
        if len(result[0])>MAX_OUTPUT:raise HookError("output_too_long")
        code=proc.wait(timeout=max(0,deadline-time.monotonic()))
        if code:raise HookError("nonzero_exit")
        return result[0]
    except BaseException:
        try:
            if os.name!="nt":os.killpg(proc.pid,signal.SIGKILL)
            elif proc.poll() is None:proc.kill()
        except OSError:
            # If group cleanup is unavailable, still kill the direct child.
            try:
                if proc.poll() is None:proc.kill()
            except OSError:pass
        try:proc.wait(timeout=1)
        except subprocess.TimeoutExpired:pass
        raise

def run(h,ctx):
    # The operator trusts this file with the OS identity of Hermes. Strip
    # ambient provider credentials and session identifiers; do not use shell.
    keep={"PATH","SYSTEMROOT","WINDIR","TEMP","TMP","TMPDIR","LANG","LC_ALL","TZ"}
    env={k:v for k,v in os.environ.items() if k.upper() in keep}
    try:
        p=trusted_file(h.script)
        return parse_output(bounded_output(p,h,ctx,env))
    except subprocess.TimeoutExpired:reason="timeout"
    except HookError as exc:reason=str(exc)
    except (OSError,ValueError,TypeError,UnicodeError):reason="invalid_script_or_output"
    return Verdict("allow" if h.on_error=="allow" else "skip","hook_error:"+reason)

class HookError(Exception):
    pass
