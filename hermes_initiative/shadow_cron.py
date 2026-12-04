"""Operator-only, local-only native Cron registration for Shadow Mode."""
from pathlib import Path
import sys
import sqlite3
from contextlib import closing

NAME="initiative-shadow-check"
SCRIPT="initiative-shadow.py"

def _is_owned(job):
    return (job.get("name")==NAME and job.get("script")==SCRIPT and
            job.get("no_agent") is True and job.get("deliver")=="local" and
            job.get("failure_deliver")=="local" and job.get("wrap_response") is False)

def manage(action,root,data_dir,enabled):
    from cron.jobs import create_job,list_jobs,remove_job
    from hermes_cli.config import get_hermes_home
    home=Path(get_hermes_home()).resolve()
    root=Path(root).resolve()
    data_dir=Path(data_dir).resolve()
    if root!=home/"plugins"/"initiative" or data_dir.parent!=(home/"plugin-data").resolve():
        raise ValueError("install in standard profile path first")
    data_dir.mkdir(parents=True,exist_ok=True)
    # Serialize management operations across CLI processes.
    with closing(sqlite3.connect(data_dir/"management.db",timeout=10,isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        matches=[j for j in list_jobs(include_disabled=True) if j.get("name")==NAME]
        if len(matches)>1 or any(not _is_owned(j) for j in matches):
            raise ValueError("conflicting native job")
        if action=="shadow-remove":
            removed=bool(matches and remove_job(matches[0]["id"]))
            return {"ok":True,"mode":"shadow","removed":removed}
        if action!="shadow-install" or enabled is not True:
            raise ValueError("explicit shadow enable required")
        script_dir=home/"scripts"
        script_dir.mkdir(exist_ok=True)
        if script_dir.resolve()!=script_dir:
            raise ValueError("unexpected scripts directory")
        target=script_dir/SCRIPT
        import re
        if not re.fullmatch(r"[A-Za-z0-9_-]+",data_dir.name):
            raise ValueError("invalid data namespace")
        content=(root/"shadow_tick.py").read_bytes().replace(b"__INITIATIVE_DATA_NAMESPACE__",data_dir.name.encode("ascii"))
        if target.exists():
            if target.is_symlink() or target.read_bytes()!=content:
                raise ValueError("conflicting script; review manually")
        else:
            with target.open("xb") as fp:
                fp.write(content)
        if matches:
            return {"ok":True,"mode":"shadow","job_id":matches[0]["id"],"existing":True}
        job=create_job(prompt=None,schedule="* * * * *",name=NAME,script=SCRIPT,no_agent=True,
                       deliver="local",failure_deliver="local",attach_to_session=False,
                       catch_up=False,wrap_response=False,interpreter=sys.executable)
        return {"ok":True,"mode":"shadow","job_id":job["id"],"existing":False}
