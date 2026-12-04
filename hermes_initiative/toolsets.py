"""Explicitly approved toolsets; no implicit MCP expansion."""
import re

DENIED=frozenset({"all","*","initiative","cronjob","messaging","clarify","terminal",
                  "file","files","memory","skills","delegate","delegation","kanban",
                  "browser","computer_use","mcp","moa","session_search","todo","shell",
                  "execute_code","code_execution","web","initiative_cadence"})
CADENCE_TOOLSET="initiative_cadence"

def selected_toolsets(raw):
    """Syntax only. MCP membership requires the full profile configuration."""
    values=raw.get("enabled_toolsets",[])
    if not isinstance(values,list) or len(values)>17:
        raise ValueError("enabled_toolsets must be a list of up to 16 named toolsets")
    out=[]
    for name in values:
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",name):
            raise ValueError("invalid toolset name")
        if name in DENIED or name.startswith("hermes-"):
            raise ValueError("broad, management and direct action toolsets are not allowed")
        if name not in out:out.append(name)
    if len([n for n in out if n!="no_mcp"])>16:raise ValueError("too many toolsets")
    return out

def checked_toolsets(raw,cfg):
    from tools.toolsets import TOOLSETS,_LEGACY_TOOLSET_MAP,enabled_mcp_server_names
    names=selected_toolsets(raw)
    servers=cfg.get("mcp_servers") or {}
    if not isinstance(servers,dict):raise ValueError("invalid MCP configuration")
    enabled=enabled_mcp_server_names(cfg)
    out=[]
    has_mcp=False
    for n in names:
        if n=="no_mcp":continue
        alias=n[4:] if n.startswith("mcp-") else n
        if n=="search":
            spec=TOOLSETS.get(n,{})
            if set(spec.get("tools",[]))!={"web_search"} or spec.get("includes") or n in servers or n in enabled:
                raise ValueError("search toolset is not exclusively web_search")
        elif n in TOOLSETS or n in _LEGACY_TOOLSET_MAP:
            raise ValueError("use narrow plugin toolsets, not built-in bundles")
        elif alias in servers:
            if n!=alias and n in servers:raise ValueError("ambiguous MCP service name: "+n)
            if alias not in enabled or alias in TOOLSETS or alias in _LEGACY_TOOLSET_MAP or alias in DENIED or alias=="no_mcp":
                raise ValueError("MCP service disabled or ambiguous: "+alias)
            n="mcp-"+alias
            has_mcp=True
        elif n.startswith(("mcp-","mcp_")) or n in enabled:
            raise ValueError("unknown MCP service: "+n)
        if n not in out:out.append(n)
    if has_mcp:return out
    return out+["no_mcp"] if out or "no_mcp" in names else []

def effective_toolsets(raw,cfg):
    names=checked_toolsets(raw,cfg)
    if raw.get("cadence_autonomy") is True:
        from tools.toolsets import enabled_mcp_server_names
        if CADENCE_TOOLSET in (cfg.get("mcp_servers") or {}) or CADENCE_TOOLSET in enabled_mcp_server_names(cfg):
            raise ValueError("cadence toolset name collision")
        if not names:names=["no_mcp"]
        names.insert(0,CADENCE_TOOLSET)
    return names
