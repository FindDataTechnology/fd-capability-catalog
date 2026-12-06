"""Capability Catalog — MCP tool surface.

The catalog is a **service**, consumed the way every other capability in the
system is consumed: over MCP. A pack-install checker does not read our SQLite
file or spawn our CLI; it calls these tools through the gateway like it calls
fd-open-data-mcp.

Tools:
- ``list_capabilities`` — governed view (optionally narrowed by kind and by the
  caller's server_access), one JSON row per capability.
- ``has_serving_edge``  — per-server answer: does this server expose these
  tools? (``known: false`` = local/bundled binding, absence proves nothing).
  The tool a reference check should call: it aggregates server-side, so the
  client never receives the catalog.
- ``serving_edges``     — capability -> [[server, tool], ...]. Pass ``server``
  unless you really need the whole map: it is ~13 MB at 30k capabilities.
- ``resolve_for``       — model-C effective set for a principal's server_access.
- ``resident_for``      — runtime resident face: pack-used ∩ effective (change
  deliver-capability-scoped-views). Degrades honestly, never an empty set.
- ``retrieval_for``     — runtime retrieval face: paginated, effective-only.

The catalog owns its db / build / refresh. Callers only pass a db path via env
(``CAPABILITY_CATALOG_DB``) and an optional governor ``server_access``.

Change: wire-capability-catalog-into-pack-assembly (D3: MCP shape).
"""

from __future__ import annotations

import json
import os
from typing import Any

from .access import resolution_from_tool_grants, rules_from_server_access
from .adapter import build_kernel
from .projector import serving_map_from_catalog
from .readers import assembly_view, resident_view, retrieval_view

DEFAULT_SCOPE = os.getenv("CAPABILITY_CATALOG_SCOPE", "org:finddata")


def _db_path() -> str:
    p = os.getenv("CAPABILITY_CATALOG_DB", "").strip()
    if not p:
        raise RuntimeError("CAPABILITY_CATALOG_DB is not set")
    return p


def _units(scope_id: str):
    return build_kernel(_db_path()).live_units(scope_id=scope_id)


def _rules(server_access_json: str | None):
    if not server_access_json:
        return None
    try:
        parsed = json.loads(server_access_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"server_access is not valid JSON: {exc}") from exc
    if not isinstance(parsed, list):
        raise ValueError("server_access must be a JSON array of {server, tools}")
    return rules_from_server_access(parsed)


def list_capabilities(
    kind: str | None = None,
    server_access: str | None = None,
    scope_id: str = DEFAULT_SCOPE,
) -> list[dict[str, Any]]:
    """Governed list of capabilities.

    Args:
        kind: narrow to one capability kind (concept/indicator/graph/dataset).
        server_access: the caller's registry server_access as a JSON array
            (e.g. ``[{"server":"fd-open-data-mcp","tools":["read"]}]``). When
            given, only capabilities that server_access governs are returned;
            omitted = admin/full view.
        scope_id: ontology scope (default from CAPABILITY_CATALOG_SCOPE).
    """
    units = _units(scope_id)
    serving = serving_map_from_catalog(units)
    rows = assembly_view(
        units,
        governed_kinds=[kind] if kind else None,
        governor_rules=_rules(server_access),
        serving=serving,
    )
    return [r.to_public() for r in rows]


def serving_edges(
    server: str | None = None,
    scope_id: str = DEFAULT_SCOPE,
) -> dict[str, list[list[str]]]:
    """capability id -> [[server, tool], ...] serving edges.

    What a reference check uses to answer "is this (server, tool) real?".

    ``server`` narrows the answer to capabilities reachable through that one
    server. Pass it whenever the caller only cares about one server: the full
    map is ~13 MB at 30k capabilities (measured 2026-11-23) and does not fit a
    single MCP response over a real network — a per-server answer is a few KB.
    """
    units = _units(scope_id)
    edges = {cid: [list(t) for t in e] for cid, e in serving_map_from_catalog(units).items()}
    if server is None:
        return edges
    return {
        cid: [e for e in pairs if e[0] == server]
        for cid, pairs in edges.items()
        if any(e[0] == server for e in pairs)
    }


def has_serving_edge(
    server: str,
    tools: list[str],
    scope_id: str = DEFAULT_SCOPE,
) -> dict[str, Any]:
    """Does this server really expose these tools? One small answer, no map.

    The reference check's actual question — aggregated server-side so the
    client never receives the catalog. ``known`` distinguishes "this server
    serves nothing in the catalog" (a local/bundled binding: absence here is
    NOT evidence of absence) from "it serves some, but not these tools".
    """
    units = _units(scope_id)
    serving = serving_map_from_catalog(units)
    server_tools: set[str] = set()
    for pairs in serving.values():
        for s, t in pairs:
            if s == server:
                server_tools.add(t)
    if not server_tools:
        return {"server": server, "known": False, "present": [], "missing": []}
    present = [t for t in tools if t in server_tools]
    missing = [t for t in tools if t not in server_tools]
    return {"server": server, "known": True, "present": present, "missing": missing}


def resolve_for(
    server_access: str,
    needs: list[str] | None = None,
    owner_server_access: str | None = None,
    agent_id: str = "agent",
    scope_id: str = DEFAULT_SCOPE,
) -> dict[str, Any]:
    """Model-C effective capability set for a principal.

    Args:
        server_access: the agent's registry server_access (JSON array string).
        needs: optional pack.needs capability ids (narrows; default = whole catalog).
        owner_server_access: the owner's server_access (JSON array string);
            defaults to the agent's own.
        agent_id: label for the resolved principal.
    """
    units = _units(scope_id)
    catalog_ids = {u.external_key for u in units}
    serving = serving_map_from_catalog(units)
    agent_rules = _rules(server_access) or []
    owner_rules = _rules(owner_server_access) if owner_server_access else agent_rules
    res = resolution_from_tool_grants(
        agent_id=agent_id,
        agent_rules=agent_rules,
        owner_rules=owner_rules,
        pack_needs=needs or catalog_ids,
        serving=serving,
        catalog_ids=catalog_ids,
    )
    return {
        "agent_id": res.agent_id,
        "effective": sorted(res.effective),
        "fail_closed_reason": res.fail_closed_reason,
    }


# ── Runtime scoped views (change: deliver-capability-scoped-views) ────────────
#
# `resident_for` / `retrieval_for` are the SERVICE face for the two runtime
# readers already in readers.py. They never re-cut the visibility rule: both go
# through `resolution_from_tool_grants` then the reader. What they add is the
# three-state degrade the readers cannot express — "empty effective face" and
# "the catalog is down / this agent has no scope / the pack declared nothing"
# must not look alike:
#
#   catalog_unavailable  the DB could not be read
#   no_scope             the agent has no registered tool grants (fail-closed)
#   pack_undeclared      resident only: no pack_used source (caller must fall
#                        back to tool-level trim, not to an empty capability set)


def _catalog(scope_id: str):
    """(units, serving, degraded) — a DB read failure is reported, not thrown."""
    try:
        units = _units(scope_id)
        return units, serving_map_from_catalog(units), None
    except Exception as exc:  # noqa: BLE001 — any DB/open failure is "unavailable"
        return None, None, {"reason": "catalog_unavailable", "message": str(exc)}


def _resolve(units, serving, *, server_access, owner_server_access, pack_needs, agent_id):
    """The shared resolution step; (resolution, degraded)."""
    catalog_ids = {u.external_key for u in units}
    agent_rules = _rules(server_access) or []
    owner_rules = _rules(owner_server_access) if owner_server_access else agent_rules
    res = resolution_from_tool_grants(
        agent_id=agent_id,
        agent_rules=agent_rules,
        owner_rules=owner_rules,
        pack_needs=pack_needs or catalog_ids,
        serving=serving,
        catalog_ids=catalog_ids,
    )
    if res.fail_closed_reason:
        return res, {"reason": "no_scope", "message": res.fail_closed_reason}
    return res, None


def resident_for(
    server_access: str,
    pack_used: list[str] | None = None,
    owner_server_access: str | None = None,
    pack_needs: list[str] | None = None,
    agent_id: str = "agent",
    scope_id: str = DEFAULT_SCOPE,
) -> dict[str, Any]:
    """The runtime RESIDENT face: pack-used ∩ effective capabilities.

    ``pack_used`` is the set of capability ids the current pack actually
    references. Omit it and the caller gets ``ok: false`` with
    ``degraded.reason == "pack_undeclared"`` — the honest signal to fall back to
    tool-level trim, never an empty set passed off as "nothing to show".
    """
    units, serving, degraded = _catalog(scope_id)
    if degraded:
        return {"ok": False, "rows": [], "degraded": degraded}
    res, degraded = _resolve(
        units,
        serving,
        server_access=server_access,
        owner_server_access=owner_server_access,
        pack_needs=pack_needs,
        agent_id=agent_id,
    )
    if degraded:
        return {"ok": False, "rows": [], "degraded": degraded}
    if not pack_used:
        return {
            "ok": False,
            "rows": [],
            "degraded": {
                "reason": "pack_undeclared",
                "message": "no pack_used source; caller must fall back to tool-level trim",
            },
        }
    rows = resident_view(units, res, pack_used=pack_used)
    return {"ok": True, "rows": [r.to_public() for r in rows]}


def retrieval_for(
    server_access: str,
    owner_server_access: str | None = None,
    pack_needs: list[str] | None = None,
    query: str | None = None,
    kind: str | None = None,
    offset: int = 0,
    limit: int = 20,
    agent_id: str = "agent",
    scope_id: str = DEFAULT_SCOPE,
) -> dict[str, Any]:
    """The runtime RETRIEVAL face: paginated, effective-face-only.

    An unauthorized id is filtered out BEFORE paging, so it is absent from
    ``total``, ordering and timing alike.
    """
    units, serving, degraded = _catalog(scope_id)
    if degraded:
        return {"ok": False, "page": [], "total": 0, "degraded": degraded}
    res, degraded = _resolve(
        units,
        serving,
        server_access=server_access,
        owner_server_access=owner_server_access,
        pack_needs=pack_needs,
        agent_id=agent_id,
    )
    if degraded:
        return {"ok": False, "page": [], "total": 0, "degraded": degraded}
    view = retrieval_view(units, res, query=query or "", kind=kind, offset=offset, limit=limit)
    return {
        "ok": True,
        "page": view["items"],
        "total": view["total"],
    }


def build_mcp():
    """Construct the FastMCP server (imported lazily so the core lib avoids the dep)."""
    from fastmcp import FastMCP

    mcp = FastMCP(
        name="capability-catalog",
        instructions=(
            "Federated capability catalog. Call serving_edges to check whether a "
            "(server, tool) reference is real; resolve_for for a principal's "
            "effective capability set; list_capabilities for a governed browse."
        ),
    )
    mcp.tool(list_capabilities)
    mcp.tool(serving_edges)
    mcp.tool(has_serving_edge)
    mcp.tool(resolve_for)
    mcp.tool(resident_for)
    mcp.tool(retrieval_for)
    return mcp


def main(transport: str = "stdio", host: str = "127.0.0.1", port: int = 8320) -> None:
    """Run the catalog MCP server (stdio default; http serves at /mcp)."""
    mcp = build_mcp()
    if transport == "stdio":
        mcp.run()
        return
    import uvicorn

    uvicorn.run(mcp.http_app(), host=host, port=port)


def serve_cli(argv: list[str] | None = None) -> None:
    """Console entry (``capability-catalog-mcp``): parse flags, then run.

    The parsing used to live under ``if __name__ == "__main__"``, which the
    console script never triggers — so ``capability-catalog-mcp --transport http``
    silently started **stdio** (measured 2026-11-23). A deployed server must not
    be able to ignore its own transport flag.
    """
    import argparse

    p = argparse.ArgumentParser(description="Capability catalog MCP server.")
    p.add_argument("--transport", default=os.getenv("MCP_TRANSPORT", "stdio"), choices=["stdio", "http"])
    p.add_argument("--host", default=os.getenv("MCP_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.getenv("MCP_PORT", "8320")))
    a = p.parse_args(argv)
    main(transport=a.transport, host=a.host, port=a.port)


if __name__ == "__main__":  # pragma: no cover
    serve_cli()