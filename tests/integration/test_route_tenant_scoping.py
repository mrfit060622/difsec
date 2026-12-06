"""ADR-0010: structural regression test for the multi-tenant isolation gap it found — every
route in the app takes SOME path parameter naming a specific resource (demand_id, document_id,
...) is required to also carry `slug` in the same path, so the resource can be checked against
the resolved project before being returned. This doesn't re-verify each handler's internal
ownership check (that's what test_route_tenant_scoping's sibling tests and the dashboard/API
tests do) — it exists so a *new* route that skips the `{slug}` nesting fails immediately and
loudly, instead of silently reintroducing Finding B's shape from ADR-0010.
"""

from __future__ import annotations

import re

from psycortex.main import app

_PATH_PARAM = re.compile(r"\{(\w+)\}")

# Route params that are themselves the tenant boundary, not a resource needing one.
_TENANT_PARAMS = {"slug", "project_slug"}

# Any route below is allowed to carry a non-tenant path param WITHOUT `slug` also present in the
# same path — every entry here is a conscious exception, reviewed at the time it was added.
# Empty today: every id-keyed route is nested under /projects/{slug}/... (or /projects/{slug}
# itself). Adding a route here should be rare and should come with a comment explaining why it's
# safe (e.g. the resource has no project scope at all, or scoping happens another way).
_ALLOWLIST: set[str] = set()


def _iter_routes(routes):
    """A newer Starlette wraps each `include_router()` call's routes in an `_IncludedRouter`
    object with no `.path` of its own (only `.original_router.routes`) for lazy matching —
    iterating `app.routes` directly used to see every endpoint flat, but now only sees these
    wrapper objects, silently making this test check zero routes. Recurse through
    `original_router.routes` so every real endpoint is still inspected."""
    for route in routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            yield from _iter_routes(original_router.routes)
            continue
        yield route


def test_every_resource_scoped_route_carries_a_tenant_param():
    offending = []
    for route in _iter_routes(app.routes):
        path = getattr(route, "path", None)
        if path is None:
            continue
        params = set(_PATH_PARAM.findall(path))
        resource_params = params - _TENANT_PARAMS
        if not resource_params:
            continue  # no resource id in this path at all — nothing to scope
        if params & _TENANT_PARAMS:
            continue  # has a tenant param in the same path — properly scoped
        if path in _ALLOWLIST:
            continue
        offending.append(path)

    assert offending == [], (
        f"Route(s) {offending} take a resource id with no tenant-scoping param in the same path — "
        "this is exactly the shape of the leak ADR-0010 found (GET /demands/{demand_id} etc. "
        "resolved by raw id with no project check). Nest the route under /projects/{slug}/... , or "
        "add it to _ALLOWLIST above with a comment justifying why it's safe unscoped."
    )
