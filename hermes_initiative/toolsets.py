"""Explicit operator-approved, narrowly named Cron plugin toolsets.

The no_mcp sentinel prevents Hermes from implicitly adding all MCP servers.
A toolset grants the code in that toolset real permissions, not a sandbox.
"""
import re

# Do not expose broad core bundles, scheduling, direct delivery or management.
DENIED=frozenset({"all","*","initiative","cronjob","messaging","clarify","terminal",
                  "file","files","memory","skills","delegate","delegation","kanban",
                  "browser","computer_use","mcp","moa","session_search","todo","shell",
                  "execute_code","code_execution"})

def selected_toolsets(raw):
    values=raw.get("enabled_toolsets",[])
    if not isinstance(values,list) or len(values)>17:
        raise ValueError("enabled_toolsets must be a list of up to 16 named plugin toolsets")
    out=[]
    for name in values:
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",name):
            raise ValueError("invalid toolset name")
        if name in DENIED or name.startswith(("hermes-","mcp-","mcp_")):
            raise ValueError("broad, management, direct action and MCP toolsets are not allowed")
        if name not in out and name!="no_mcp":out.append(name)
    if len(out)>16:raise ValueError("too many plugin toolsets")
    return out+["no_mcp"] if out or "no_mcp" in values else []

def checked_toolsets(raw,cfg):
    names=selected_toolsets(raw)
    servers=cfg.get("mcp_servers") or {}
    if not isinstance(servers,dict):raise ValueError("invalid MCP configuration")
    if any(n in servers for n in names if n!="no_mcp"):
        raise ValueError("explicit MCP toolsets are not supported")
    if any(n!="no_mcp" for n in names):
        from tools.toolsets import TOOLSETS,_LEGACY_TOOLSET_MAP
        if any(n in TOOLSETS or n in _LEGACY_TOOLSET_MAP for n in names if n!="no_mcp"):
            raise ValueError("use individually named plugin toolsets, not built-in bundles")
    return names
