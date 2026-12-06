"""Runtime scoped-view tools (change: deliver-capability-scoped-views).

`resident_for` / `retrieval_for` deliver the two runtime readers over MCP and add
the three-state degrade the readers cannot express. These tests pin the reader
semantics (unperceivable / no pagination leak) AND the degrade arms — an empty
effective face must never be confused with a broken catalog, a scope-less agent,
or an undeclared pack.
"""

from __future__ import annotations

import pytest

from fd_capability_catalog import server
from fd_capability_catalog.adapter import build_kernel
from fd_capability_catalog.projector import CatalogEntry, StaticSource, project

SCOPE = "org:finddata"
READ = '[{"server":"fd-open-data-mcp","tools":["read"]}]'
GRAPH = '[{"server":"fd-open-data-mcp","tools":["graph_search"]}]'


@pytest.fixture
def catalog_db(tmp_path, monkeypatch):
    db = str(tmp_path / "mcp.db")
    k = build_kernel(db)
    project(
        k,
        [
            StaticSource(
                "fd-open-data-mcp",
                [
                    CatalogEntry("price.close", "concept", "收盘价", "fd-open-data-mcp", "verified",
                                 served_by_tools=(("fd-open-data-mcp", "read"),)),
                    CatalogEntry("gdp.cn", "indicator", "GDP", "fd-open-data-mcp", "verified",
                                 served_by_tools=(("fd-open-data-mcp", "read"),)),
                    CatalogEntry("graph:entity-graph", "graph", "entity graph", "fd-open-data-mcp", "verified",
                                 served_by_tools=(("fd-open-data-mcp", "graph_search"),)),
                ],
            )
        ],
        scope_id=SCOPE,
    )
    monkeypatch.setenv("CAPABILITY_CATALOG_DB", db)
    return db


# ── 1.1 resident face ─────────────────────────────────────────────────────────


def test_resident_only_pack_used_and_effective(catalog_db):
    # pack uses price.close + graph; the agent is read-only → graph is dropped even
    # though it is pack-used. gdp.cn is effective but NOT pack-used → absent.
    r = server.resident_for(READ, pack_used=["price.close", "graph:entity-graph"])
    assert r["ok"] is True
    assert [row["id"] for row in r["rows"]] == ["price.close"]


def test_resident_two_agents_disjoint(catalog_db):
    used = ["price.close", "graph:entity-graph"]
    a = {row["id"] for row in server.resident_for(READ, pack_used=used)["rows"]}
    b = {row["id"] for row in server.resident_for(GRAPH, pack_used=used)["rows"]}
    assert a == {"price.close"}
    assert b == {"graph:entity-graph"}
    assert a.isdisjoint(b)


# ── 1.2 retrieval face ────────────────────────────────────────────────────────


def test_retrieval_excludes_unauthorized_before_paging(catalog_db):
    # The graph capability matches "entity" but the read-only agent may not see it:
    # absent from page AND total (no "N hidden" trace).
    r = server.retrieval_for(READ, query="entity")
    assert r["ok"] is True
    assert r["total"] == 0
    assert r["page"] == []


def test_retrieval_pagination_total_is_effective_face(catalog_db):
    r = server.retrieval_for(READ, offset=0, limit=1)
    assert r["ok"] is True
    assert r["total"] == 2  # price.close + gdp.cn; graph is outside the face
    assert len(r["page"]) == 1


# ── 1.3 three degrade arms ────────────────────────────────────────────────────


def test_degraded_catalog_unavailable(monkeypatch):
    monkeypatch.delenv("CAPABILITY_CATALOG_DB", raising=False)
    r = server.resident_for(READ, pack_used=["price.close"])
    assert r["ok"] is False
    assert r["degraded"]["reason"] == "catalog_unavailable"


def test_degraded_no_scope(catalog_db):
    r = server.resident_for("[]", pack_used=["price.close"])
    assert r["ok"] is False
    assert r["degraded"]["reason"] == "no_scope"


def test_degraded_pack_undeclared(catalog_db):
    r = server.resident_for(READ, pack_used=None)
    assert r["ok"] is False
    assert r["degraded"]["reason"] == "pack_undeclared"


def test_retrieval_degraded_no_scope(catalog_db):
    r = server.retrieval_for("[]")
    assert r["ok"] is False
    assert r["total"] == 0
    assert r["degraded"]["reason"] == "no_scope"
