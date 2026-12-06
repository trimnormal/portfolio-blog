"""docs/api.md documents every route in handler.ROUTES, and nothing else.

Route headings in the reference look like ### `PUT /api/kitchen/items/{id}`; a path segment
matched by [^/]+ in ROUTES is written {id}.
"""

import re
from pathlib import Path

from familyapi.handler import ROUTES

API_DOC = Path(__file__).resolve().parents[2] / "docs" / "api.md"
HEADING = re.compile(r"^### `(GET|POST|PUT|PATCH|DELETE) (/api/\S+)`\s*$", re.MULTILINE)


def documented_routes() -> set[tuple[str, str]]:
    return {(method, path) for method, path in HEADING.findall(API_DOC.read_text())}


def implemented_routes() -> set[tuple[str, str]]:
    return {(r.method, r.pattern.pattern.replace("[^/]+", "{id}")) for r in ROUTES}


def test_every_route_is_documented():
    missing = implemented_routes() - documented_routes()
    assert not missing, f"add these routes to docs/api.md: {sorted(missing)}"


def test_no_documented_route_is_gone():
    stale = documented_routes() - implemented_routes()
    assert not stale, f"docs/api.md documents routes that aren't in ROUTES: {sorted(stale)}"
