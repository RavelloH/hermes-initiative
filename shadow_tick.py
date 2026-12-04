"""Native no_agent entrypoint; copied into the same profile's scripts folder."""
import sys
from pathlib import Path

DATA_NAMESPACE = "__INITIATIVE_DATA_NAMESPACE__"

def main():
    # This script is only installed as HERMES_HOME/scripts/initiative-shadow.py.
    home=Path(__file__).resolve().parent.parent
    from ruamel.yaml import YAML
    cfg=YAML(typ="safe",pure=True).load((home/"config.yaml").read_text(encoding="utf-8-sig")) or {}
    plugins=cfg.get("plugins",{})
    if "initiative" not in plugins.get("enabled",[]) or "initiative" in plugins.get("disabled",[]):
        return
    raw=plugins.get("entries",{}).get("initiative",{}).get("settings",{}).get("shadow",{})
    if not isinstance(raw,dict) or raw.get("enabled") is not True:
        return
    root=home/"plugins"/"initiative"
    if not (root/"plugin.yaml").is_file() or not (root/"hermes_initiative"/"shadow.py").is_file():
        return
    sys.path.insert(0,str(root))
    from hermes_initiative.shadow import Shadow
    data=home/"plugin-data"/DATA_NAMESPACE
    if data.resolve().parent!=(home/"plugin-data").resolve():
        raise ValueError("invalid data namespace")
    result=Shadow(data,lambda:raw).execute("tick")
    if not result["ok"]:
        raise RuntimeError("shadow check failed")
if __name__=="__main__":
    # Empty stdout -> silent no_agent success. Errors go to local Cron diagnostics.
    main()
