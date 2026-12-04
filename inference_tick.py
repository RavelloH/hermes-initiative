"""Installed native no_agent periodic checker. Always local-only."""
import os,sys
from pathlib import Path
DATA_NAMESPACE="__INITIATIVE_DATA_NAMESPACE__"
def main():
    home=Path(__file__).resolve().parent.parent
    os.environ["HERMES_HOME"]=str(home)
    root=home/"plugins"/"initiative"
    if not (root/"plugin.yaml").is_file():return
    sys.path.insert(0,str(root))
    from hermes_initiative.runtime import tick
    tick(home,DATA_NAMESPACE,require_installed=True)
if __name__=="__main__":main()
