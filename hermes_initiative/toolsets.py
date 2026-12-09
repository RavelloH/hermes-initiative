"""Explicit allowlist or owner-authorized platform inheritance with hard exclusions."""
import re

DENIED=frozenset({"all","*","initiative","initiative_cadence","cronjob","messaging","clarify"})
CADENCE_TOOLSET="initiative_cadence"
# Legacy aliases and custom bundles must not expose these capabilities indirectly.
FORBIDDEN_TOOLS=frozenset({"cronjob_manage","send_message","clarify","initiative_manage","initiative_adjust_cadence","manage_connections","discord","discord_admin","react_to_message","manage_catalog"})


def _denied(name):
    return name in DENIED or name.startswith("hermes-") or name in ("hermes","cronjob_tools")


def _names(raw,key):
    values=raw.get(key,[])
    if not isinstance(values,list):
        raise ValueError(key+" must be a list of named toolsets")
    out=[]
    for name in values:
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",name):
            raise ValueError("invalid toolset name")
        if name not in out:out.append(name)
    return out


def selected_toolsets(raw):
    """Syntax and mode validation; actual membership needs profile configuration."""
    if raw.get("toolset_mode","allowlist") not in ("allowlist","denylist"):
        raise ValueError("invalid toolset_mode")
    _names(raw,"disabled_toolsets")
    names=_names(raw,"enabled_toolsets")
    if any(_denied(n) for n in names):
        raise ValueError("broad, management and direct action toolsets are not allowed")
    return names


def _catalog(cfg):
    from tools import toolsets as ts
    servers=cfg.get("mcp_servers") or {}
    if not isinstance(servers,dict):raise ValueError("invalid MCP configuration")
    enabled=set(ts.enabled_mcp_server_names(cfg))
    known=set(servers)|enabled
    plugins=set(ts._get_plugin_toolset_keys())
    return ts,known,enabled,plugins


def _safe_members(name, ts, visited=None):
    """Do not allow a custom include to smuggle in a hard-denied bundle."""
    visited=set() if visited is None else visited
    if name in visited:return
    visited.add(name)
    if _denied(name):raise ValueError("prohibited included toolset: "+name)
    spec=ts.get_toolset(name) or {}
    for included in spec.get("includes",()):
        _safe_members(included,ts,visited)


def _canonical(name, catalog):
    ts,known,enabled,plugins=catalog
    if name=="no_mcp":return name
    if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",name):
        raise ValueError("invalid toolset name")
    if _denied(name):raise ValueError("prohibited toolset: "+name)
    alias=name[4:] if name.startswith("mcp-") else name
    if alias in known:
        if alias not in enabled or _denied(alias) or alias=="no_mcp" or alias in ts.TOOLSETS or alias in ts._LEGACY_TOOLSET_MAP or alias in plugins:
            raise ValueError("MCP service disabled or ambiguous: "+alias)
        if name!=alias and name in known:
            raise ValueError("ambiguous MCP service name: "+name)
        return "mcp-"+alias
    if name.startswith(("mcp-","mcp_")):
        raise ValueError("unknown MCP service: "+name)
    if name not in ts.TOOLSETS and name not in ts._LEGACY_TOOLSET_MAP and name not in plugins and ts.get_toolset(name) is None:
        raise ValueError("unknown toolset: "+name)
    if name=="search":
        spec=ts.TOOLSETS.get(name,{})
        if set(spec.get("tools",[]))!={"web_search"} or spec.get("includes"):
            raise ValueError("search toolset is not exclusively web_search")
    _safe_members(name,ts)
    tools=set(ts._LEGACY_TOOLSET_MAP.get(name,()))|set(ts.resolve_toolset(name))
    if tools & FORBIDDEN_TOOLS:
        raise ValueError("toolset exposes prohibited tools: "+name)
    return name


def _finish(names, *, explicit_empty=False):
    out=list(dict.fromkeys(n for n in names if n!="no_mcp"))
    if any(n.startswith("mcp-") for n in out):return out
    return out+["no_mcp"] if out or explicit_empty or "no_mcp" in names else []


def checked_toolsets(raw,cfg):
    names=selected_toolsets(raw)
    catalog=_catalog(cfg)
    return _finish([_canonical(n,catalog) for n in names])


def _denylist(raw,cfg):
    catalog=_catalog(cfg)
    ts,known,enabled,plugins=catalog
    from agent.skill_utils import parse_config_string_list
    global_disabled=(cfg.get("agent") or {}).get("disabled_toolsets") or []
    disabled=set(_names(raw,"disabled_toolsets"))|set(parse_config_string_list(global_disabled))
    def excluded(name):
        alias=name[4:] if name.startswith("mcp-") else name
        return _denied(name) or _denied(alias) or name in disabled or alias in disabled or "mcp-"+alias in disabled
    binding=raw.get("binding") or {}
    source=binding.get("source","cli")
    platforms=cfg.get("platform_toolsets") or {}
    platform=source if source in platforms else "cli"
    base=set(ts._get_platform_tools(cfg,platform,include_default_mcp_servers=False))
    if "no_mcp" not in disabled:
        base.update("mcp-"+n for n in enabled)
    else:
        base={n for n in base if n not in known and not n.startswith("mcp-")}
    # Global/owner exclusions also subtract tools exposed through alternate
    # names or overlapping bundles, rather than accidentally restoring them.
    removed_tools=set()
    for n in disabled:
        if n not in known and not n.startswith("mcp-"):
            removed_tools.update(ts._LEGACY_TOOLSET_MAP.get(n,()))
            removed_tools.update(ts.resolve_toolset(n))
    out=[]
    for n in sorted(base):
        if n=="no_mcp" or excluded(n):continue
        try:
            canonical=_canonical(n,catalog)
        except ValueError:
            # Unknown/stale names and unsafe bundles never enter a native job.
            continue
        if not canonical.startswith("mcp-") and (set(ts.resolve_toolset(n))|set(ts._LEGACY_TOOLSET_MAP.get(n,()))) & removed_tools:
            continue
        out.append(canonical)
    return _finish(out,explicit_empty=True)


def effective_toolsets(raw,cfg):
    selected_toolsets(raw)
    names=_denylist(raw,cfg) if raw.get("toolset_mode","allowlist")=="denylist" else checked_toolsets(raw,cfg)
    if raw.get("cadence_autonomy") is True:
        from tools.toolsets import enabled_mcp_server_names
        if CADENCE_TOOLSET in (cfg.get("mcp_servers") or {}) or CADENCE_TOOLSET in enabled_mcp_server_names(cfg):
            raise ValueError("cadence toolset name collision")
        if not names:names=["no_mcp"]
        names.insert(0,CADENCE_TOOLSET)
    return names
