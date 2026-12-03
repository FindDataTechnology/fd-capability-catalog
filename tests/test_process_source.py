"""Process-provider projection into the catalog (unify-data-provider-plane 5.2)."""
from __future__ import annotations

import os

from fd_capability_catalog.adapter import build_kernel
from fd_capability_catalog.projector import project
from fd_capability_catalog.source_process import ProcessCapabilitySource

SCOPE = "org:finddata"
CAPS = [{
    "external_key": "erp.get./erp/supply-chain/v1/crm/contacts",
    "name": "GET /erp/supply-chain/v1/crm/contacts",
    "method": "GET",
    "path": "/erp/supply-chain/v1/crm/contacts",
    "required_scopes": ["crm.read"],
    "declared_in": "supply-chain.se",
    "served_by": "fd-erp-vertical-api",
}]


def _kernel(tmp_path):
    return build_kernel(os.path.join(str(tmp_path), "cat.db"))


def test_capability_nodes_land_in_catalog_without_data_body(tmp_path):
    k = _kernel(tmp_path)
    rep = project(k, [ProcessCapabilitySource(CAPS)], scope_id=SCOPE)
    assert rep.by_kind == {"capability": 1}
    unit = k.live_units(scope_id=SCOPE)[0]
    assert unit.kind == "capability"
    assert unit.external_key == CAPS[0]["external_key"]
    assert unit.attrs["required_scopes"] == ["crm.read"]
    assert unit.attrs["method"] == "GET"
    # The catalog carries the address, never the ERP rows.
    assert "rows" not in unit.attrs and "data" not in unit.attrs


def test_same_external_key_in_two_scopes_coexist(tmp_path):
    k = _kernel(tmp_path)
    project(k, [ProcessCapabilitySource(CAPS)], scope_id="org:a")
    project(k, [ProcessCapabilitySource(CAPS)], scope_id="org:b")
    assert len(k.live_units(scope_id="org:a")) == 1
    assert len(k.live_units(scope_id="org:b")) == 1


def test_empty_projection_publishes_nothing(tmp_path):
    k = _kernel(tmp_path)
    rep = project(k, [ProcessCapabilitySource([])], scope_id=SCOPE)
    assert rep.written == 0
    assert k.live_units(scope_id=SCOPE) == []
