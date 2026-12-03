"""Process-provider source: index entries for action capabilities.

Change ``unify-data-provider-plane`` (process-provider spec). The input is the
capability declarations produced from an internal system's own REST contract
(fd-erp's ``tools/process_provider_projection.py``); this adapter only maps them
to the catalog's ``CatalogEntry`` shape. It never reads the system's data — the
catalog holds the address (method/path/scopes), not the rows.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from .projector import CatalogEntry


class ProcessCapabilitySource:
    """A ``CapabilitySource`` over precomputed capability declarations."""

    system = "fd-erp-vertical-api"

    def __init__(self, capabilities: Sequence[Mapping[str, object]]) -> None:
        self._capabilities = list(capabilities)

    def list_capabilities(self, *, scope_id: str) -> Sequence[CatalogEntry]:
        out = []
        for cap in self._capabilities:
            out.append(CatalogEntry(
                federated_id=str(cap["external_key"]),
                kind="capability",
                name=str(cap.get("name") or cap["external_key"]),
                served_by=str(cap.get("served_by") or self.system),
                status="registered",
                extra={
                    "required_scopes": list(cap.get("required_scopes") or []),
                    "method": cap.get("method"),
                    "path": cap.get("path"),
                    "declared_in": cap.get("declared_in"),
                },
                served_by_tools=((self.system, str(cap.get("method") or "").lower()),)
                if cap.get("method") else (),
            ))
        return out
