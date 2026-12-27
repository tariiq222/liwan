#!/usr/bin/env python3
"""Generate docs/api/openapi.json from the Odoo controller routes and the Zod contracts.

The route half is extracted statically with the ast module from every controller module
under an addon's ``controllers`` package — ``odoo-addons/*/controllers/**/*.py``, so a
nested area package such as ``controllers/shifts/hr_shifts.py`` counts exactly like a flat
module — no Odoo runtime, always true to the code. The vendor layer's addons
(``vendor/odoo-addons``) are read by tools/route_gate_policy.py only: a vendor route is
never part of the customer API documents.
The schema half is harvested from ``packages/contracts`` by
``tools/contracts_jsonschema.mjs`` (Zod v4 native JSON Schema, via Node).

It also writes docs/api/route-capabilities.json, the route to gate matrix: for every
``/api/v1`` operation its feature keys, capability keys (decorator or checked in the body) or,
for a route intentionally without one, the reason from tools/route_gate_allowlist.json.
Both files come from the same static analysis as tools/route_gate_policy.py.

Usage::

    python3 tools/api_surface.py            # regenerate docs/api/openapi.json and route-capabilities.json
    python3 tools/api_surface.py --check    # exit 1 when either committed file is stale

Per-route request/response bodies are not yet wired to named components; every
contract schema is published under components/schemas and each operation
carries an ``x-liwan-contracts`` namespace hint. Route-level refs are the next
increment once the route->symbol map is curated.
"""
from __future__ import annotations

import argparse
import ast
import functools
import json
import re
import subprocess
import sys
from pathlib import Path

import arch_policy

REPO = Path(__file__).resolve().parent.parent
ADDONS = REPO / "odoo-addons"
TOOLS = REPO / "tools"
OUTPUT = REPO / "docs" / "api" / "openapi.json"
CAPABILITIES_OUTPUT = REPO / "docs" / "api" / "route-capabilities.json"

PARAM_RE = re.compile(r"<(?:(?P<conv>[a-zA-Z_]\w*):)?(?P<name>[a-zA-Z_]\w*)>")
CONVERTER_SCHEMAS = {
    "int": {"type": "integer"},
    "string": {"type": "string"},
    "path": {"type": "string"},
}
METHOD_ORDER = ["GET", "POST", "PATCH", "PUT", "DELETE"]
# namespace hints: the contracts barrel namespace that owns a route family.
NAMESPACE_HINTS = (
    ("/api/v1/hr/", "hr"),
    ("/api/v1/projects", "pmo"),
    ("/api/v1/tasks", "pmo"),
    ("/api/v1/milestones", "pmo"),
    ("/api/v1/meetings", "pmo"),
    ("/api/v1/notifications", "pmo"),
    ("/api/v1/projects-templates", "pmo"),
    ("/api/v1/chat", "chat"),
    ("/api/v1/me", "access"),
    ("/api/v1/admin/", "access"),
    ("/api/v1/branding", "common"),
    ("/api/v1/payments/", "payments"),
)


def vendor_addons() -> Path:
    """The folder of the vendor layer's addons (the `vendor` block of tools/arch_layers.json)."""
    return arch_policy.vendor_addons_root(REPO, arch_policy.registered_vendor())


def decorator_name(dec: ast.expr) -> str:
    func = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def module_constants(tree: ast.Module, known: dict[str, str | tuple[str, ...]] | None = None) -> dict[str, str | tuple[str, ...]]:
    """The top-level string constants of a module.

    A single ``NAME = 'text'`` is a route prefix such as ``RUN``; a tuple of
    strings such as ``FEATURES = ('crm.enabled', 'crm.import')`` is what a
    controller spreads into ``requires_feature(*FEATURES)``. A tuple may also
    be built from names of string constants, such as
    ``PICK = (REPLY, MANAGE_FLOWS)``; those names resolve against the constants
    defined earlier in the module and ``known`` (the ones it imports). A tuple
    with any element that does not resolve is left out, never half-filled.
    """
    found: dict[str, str | tuple[str, ...]] = {}
    scope = dict(known or {})
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if isinstance(node.value, (ast.Tuple, ast.List)):
            elements = [resolved_string(element, scope) for element in node.value.elts]
            value = None if any(element is None for element in elements) else tuple(elements)
        else:
            value = resolved_string(node.value, scope)
        if value is None:
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                found[target.id] = scope[target.id] = value
    return found


@functools.lru_cache(maxsize=None)
def _parsed_module(path: Path) -> ast.Module | None:
    """One module parsed for constant resolution, or None when it cannot be read."""
    try:
        return ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None


def _imported_module(path: Path, node: ast.ImportFrom) -> Path | None:
    """The file an ``ImportFrom`` names, for the two forms controllers use.

    Absolute ``from odoo.addons.<addon>.<...> import NAME`` resolves under
    ``odoo-addons`` or the vendor layer's addons; a relative ``from .x import NAME`` resolves
    beside the module.
    """
    module = node.module or ''
    if node.level:
        base = path.parent
        for _ in range(node.level - 1):
            base = base.parent
        candidate = base / module.replace('.', '/') if module else base
        candidates = [candidate]
    elif module.startswith('odoo.addons.'):
        candidates = [root / module[len('odoo.addons.'):].replace('.', '/') for root in (ADDONS, vendor_addons())]
    else:
        return None
    for candidate in candidates:
        for option in (candidate.with_suffix('.py'), candidate / '__init__.py'):
            if option.is_file():
                return option
    return None


def resolvable_constants(path: Path, tree: ast.Module, _seen: frozenset[Path] = frozenset()) -> dict[str, str]:
    """Module constants plus the string constants it imports from other modules.

    A controller writes its feature and capability keys as names — some defined in
    the module itself (``FEATURE``) and some imported from a service module
    (``ORDERS_READ``). Resolving both is what keeps the generated gate matrix
    equal to the gate the controller enforces (issue #470). Only string constants
    are followed; a name that resolves to nothing is left out, never guessed.
    """
    seen = _seen | {path}
    imported: dict[str, str | tuple[str, ...]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        target = _imported_module(path, node)
        if target is None or target in seen:
            continue
        other = _parsed_module(target)
        if other is None:
            continue
        resolved = resolvable_constants(target, other, seen)
        for alias in node.names:
            if alias.name in resolved:
                imported[alias.asname or alias.name] = resolved[alias.name]
    return {**module_constants(tree, imported), **imported}


def resolved_string(node: ast.expr, constants: dict[str, str | tuple[str, ...]]) -> str | None:
    """The text of a string literal, a string constant, an f-string over constants or a ``+`` of those; else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        value = constants.get(node.id)
        return value if isinstance(value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts = [
            part.value if isinstance(part, ast.Constant) else resolved_string(part.value, constants)
            for part in node.values
        ]
        return None if any(part is None for part in parts) else "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = resolved_string(node.left, constants), resolved_string(node.right, constants)
        return None if left is None or right is None else left + right
    return None


def const_strings(node: ast.expr, constants: dict[str, str | tuple[str, ...]] | None = None) -> list[str]:
    """Every string a node stands for: a literal, a tuple/list, or a constant naming either."""
    constants = constants or {}
    if isinstance(node, ast.Name):
        value = constants.get(node.id)
        if isinstance(value, tuple):
            return list(value)
    if isinstance(node, (ast.List, ast.Tuple)):
        texts = [resolved_string(e, constants) for e in node.elts]
    else:
        texts = [resolved_string(node, constants)]
    return [text for text in texts if text is not None]


def kw_const(call: ast.Call, name: str):
    for keyword in call.keywords:
        if keyword.arg == name and isinstance(keyword.value, ast.Constant):
            return keyword.value.value
    return None


FEATURE_DECORATORS = ("requires_feature", "requires_registered_feature", "requires_tenant_access")


def feature_metadata(fn: ast.FunctionDef, constants: dict[str, str] | None = None) -> tuple[list[str], str | None]:
    """Documented feature keys and operation of a route.

    ``requires_feature`` lists its keys as positional arguments.
    ``requires_registered_feature`` resolves its keys at request time and
    documents them in its ``keys=`` argument.

    A key is normally written as the module constant that names it (``FEATURE``,
    ``ORDERS_READ``); resolving those through ``constants`` keeps the generated
    matrix equal to the gate the controller actually enforces. A key that is
    neither a literal nor a resolvable constant is reported, never dropped.
    """
    constants = constants or {}
    feature = next((d for d in fn.decorator_list if decorator_name(d) in FEATURE_DECORATORS), None)
    if not isinstance(feature, ast.Call):
        return [], None
    if decorator_name(feature) == "requires_feature":
        keys = [k for a in feature.args for k in const_strings(_unstar(a), constants)]
    else:
        keys = next((const_strings(kw.value, constants) for kw in feature.keywords if kw.arg == "keys"), [])
    return keys, kw_const(feature, "operation")


def _unstar(node: ast.expr) -> ast.expr:
    """The value a starred argument expands (``*FEATURES``); any other node as it is."""
    return node.value if isinstance(node, ast.Starred) else node


def api_version() -> str:
    manifest = ast.literal_eval((ADDONS / "liwan_api" / "__manifest__.py").read_text())
    return str(manifest.get("version", "0.0.0"))


def addon_name(path: Path) -> str:
    """The addon owning a module: the first path segment under ``odoo-addons`` or the vendor addons folder.

    A controller module lives at any depth below its addon (a nested area package such as
    ``controllers/shifts/``), so the addon is read from the path root, never from the
    module's own parent directories.
    """
    root = ADDONS if path.is_relative_to(ADDONS) else vendor_addons()
    return path.relative_to(root).parts[0]


def parse_controllers(roots: tuple[Path, ...] | None = None) -> dict[Path, ast.Module]:
    """The parsed controller modules of ``<root>/*/controllers`` at any depth (``odoo-addons`` unless ROOTS
    says otherwise), in a stable path order. ``__init__.py`` only imports its package's modules and is skipped."""
    paths = sorted({py for root in (roots or (ADDONS,)) for py in root.glob("*/controllers/**/*.py") if py.name != "__init__.py"})
    return {py: ast.parse(py.read_text()) for py in paths}


def extract_routes(trees: dict[Path, ast.Module] | None = None) -> list[dict]:
    """Every ``@route`` handler of the controller modules. ``decorators``, ``node`` and
    ``class_node`` serve tools/route_gate_policy.py, which reads the same extraction."""
    routes = []
    for py, tree in (trees if trees is not None else parse_controllers()).items():
        addon = addon_name(py)
        constants = resolvable_constants(py, tree)
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for fn in (n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
                names = [decorator_name(d) for d in fn.decorator_list]
                route = next(
                    (
                        d for d in fn.decorator_list
                        if decorator_name(d) in ROUTE_DECORATORS and isinstance(d, ast.Call)
                    ),
                    None,
                )
                if route is None or not route.args:
                    continue
                declaration = route_declaration(route, names)
                paths = const_strings(route.args[0], constants)
                if not paths:
                    raise SystemExit(f"{py.relative_to(REPO)}:{fn.name}: route path is not a literal or a module constant")
                feature_keys, feature_operation = feature_metadata(fn, constants)
                docstring = ast.get_docstring(fn) or ""
                routes.append(
                    {
                        "addon": addon,
                        "file": str(py.relative_to(REPO)),
                        "controller": cls.name,
                        "handler": fn.name,
                        "docstring": docstring,
                        "summary": docstring.strip().splitlines()[0] if docstring.strip() else None,
                        "paths": paths,
                        "http_type": declaration["http_type"],
                        "auth": declaration["auth"],
                        "methods": declaration["methods"],
                        "readonly": declaration["readonly"],
                        "api_handler": declaration["api_handler"],
                        "feature_keys": feature_keys,
                        "feature_operation": feature_operation,
                        "decorators": declaration["decorators"],
                        "node": fn,
                        "class_node": cls,
                        "module": tree,
                    }
                )
    return routes


# The decorators that declare a route: Odoo's ``route`` and ``integration_route`` of liwan_integrations_sa, which is
# ``route(type='json2', auth='integration_key', save_session=False)`` plus ``api_handler`` in one declaration.
ROUTE_DECORATORS = ("route", "integration_route")
INTEGRATION_AUTH = "integration_key"
# The CORS preflight of a `cors=True` integration route: the browser sends no key, so the operation is not bearer-secured.
PREFLIGHT_DESCRIPTION = (
    "CORS preflight, unauthenticated by design: a preflight carries no key. Answers 204 with the CORS headers for an "
    "origin allowlisted on an active publishable key holding the route's scope, and the same single 404 as every "
    "refused request for any other origin."
)


def route_declaration(route: ast.Call, names: list[str]) -> dict:
    """The routing facts of a ``route`` or ``integration_route`` call and the decorator names the gate order reads."""
    if decorator_name(route) == "route":
        return {
            "http_type": kw_const(route, "type"),
            "auth": kw_const(route, "auth"),
            "methods": [m.upper() for m in route_keywords_methods(route)] or ["GET"],
            "readonly": kw_const(route, "readonly"),
            "api_handler": "api_handler" in names,
            "decorators": names,
        }
    methods = [m.upper() for m in route_keywords_methods(route)]
    if kw_const(route, "cors") is True:
        # A CORS route answers the preflight of an allowlisted origin.
        methods.append("OPTIONS")
    return {
        "http_type": "json2",
        "auth": INTEGRATION_AUTH,
        "methods": methods or ["GET"],
        "readonly": False,
        "api_handler": True,
        # `integration_route` wraps the handler in api_handler itself: it stands where both decorators would.
        "decorators": [part for name in names for part in (("route", "api_handler") if name == "integration_route" else (name,))],
    }


def route_keywords_methods(route: ast.Call) -> list[str]:
    for keyword in route.keywords:
        if keyword.arg == "methods":
            return const_strings(keyword.value)
    return []


def openapi_params(odoo_path: str) -> tuple[str, list[dict]]:
    params = []
    for match in PARAM_RE.finditer(odoo_path):
        conv, name = match.group("conv"), match.group("name")
        params.append(
            {
                "name": name,
                "in": "path",
                "required": True,
                "schema": dict(CONVERTER_SCHEMAS.get(conv or "string", {"type": "string"})),
            }
        )
    return PARAM_RE.sub(lambda m: "{%s}" % m.group("name"), odoo_path), params


def application_names() -> frozenset[str]:
    """Rank-4 applications of arch_layers.json without their `liwan_` prefix."""
    ranks = json.loads((TOOLS / "arch_layers.json").read_text(encoding="utf-8")).get("ranks", {})
    return frozenset(name.removeprefix("liwan_") for name, rank in ranks.items() if rank == 4)


def namespace_hint(path: str) -> str | None:
    for prefix, namespace in NAMESPACE_HINTS:
        if path.startswith(prefix):
            return namespace
    # Any other application owns its own `/api/v1/<app>` family and contracts namespace.
    parts = path.split("/")
    if path.startswith("/api/v1/") and len(parts) > 3 and parts[3] in application_names():
        return parts[3]
    return None


WEBHOOK_AUTH_FALLBACK = "Authorized by the provider's webhook protocol, not by a LiwanOS session."

# The handlers that answer 404 `not_found` on a path with no parameter, because what they address is the database's one
# record rather than a path segment: here the recording settings row `data/telephony_settings.xml` installs. Declared one
# route at a time, by addon and handler, so no unspecified route gains a 404 answer and a renamed handler stops the
# generator instead of dropping the documented case.
SINGLETON_RECORD_404 = frozenset({
    ("liwan_telephony", "get_settings"),
    ("liwan_telephony", "patch_settings"),
})

# Routes that read a record named by a query parameter: the parameter is documented, and with it the 404 `not_found` of a
# record that is missing or that the caller does not see. Declared one route at a time, by addon and handler, as above.
RECORD_QUERY_ROUTES = {
    ("liwan_helpdesk", "reference"): [{
        "in": "query", "name": "ticket_id", "required": False,
        "description": "Serve the lists of the company that owns this ticket, with the stages its team may use; "
                       "absent serves the session company.",
        "schema": {"type": "integer", "minimum": 1},
    }],
}

# Routes whose query parameters and `{items, total}` response schema are documented. Declared one route at a time, by
# addon and handler, as above; a renamed handler or a missing contract schema stops the generator instead of dropping them.
# Every list route takes the shared `limit`/`offset` page (docs/api/pagination.md); `query` adds the route's own parameters.
PAGED_ROUTES = {
    ("liwan_pmo", "timeline"): {
        "default_limit": 200,
        "max_limit": 200,
        "schema": "TimelinePageSchema",
        "query": [{
            "in": "query", "name": "kind", "required": False,
            "description": "Keep one kind of entry: `comment` or `tracking`; empty or absent keeps both. `total` counts the kept kind.",
            "schema": {"type": "string", "enum": ["comment", "tracking"]},
        }],
    },
}

# What each route `auth` value really requires. `security` is the OpenAPI requirement list;
# `description` is added to the operation when the requirement is not a declared scheme.
AUTH_REQUIREMENTS = {
    "user": {"security": [{"sessionCookie": []}], "description": None},
    "bearer": {"security": [{"bearerAuth": []}], "description": None},
    "public": {"security": [], "description": None},
    "inbox_hook": {
        "security": [],
        "description": WEBHOOK_AUTH_FALLBACK,
        "documented_by_handler": True,
    },
    # The machine routes of integration keys: no session, no cookie. The caller sends `Authorization: Bearer <key>`;
    # every refusal is one and the same 404 (spec 2026-12-21-integration-keys-and-events-contract.md, section 9).
    "integration_key": {
        "security": [{"bearerAuth": []}],
        "description": "Integration key in `Authorization: Bearer`, no session cookie. Every refused request "
                       "(unknown or disabled key, missing scope, unbound record, origin) answers the same 404.",
        "documented_by_handler": False,
    },
    # The telephony machine route: no session, no cookie. The company's agent proves itself with the per-database
    # derived key in `X-Liwan-Telephony-Signature` over the raw body and a timestamp header (design 4.5, 12.6).
    "telephony_events": {
        "security": [],
        "description": 'Signed machine request: `X-Liwan-Telephony-Timestamp` and `X-Liwan-Telephony-Signature` '
                       'over the raw body with the company\'s derived key.',
        "documented_by_handler": False,
    },
}


def route_description(route: dict) -> str | None:
    """The handler's own docstring (first paragraph) when its auth says the handler documents itself."""
    requirement = auth_requirement(route)
    if requirement.get("documented_by_handler"):
        paragraph = (route.get("docstring") or "").strip().split("\n\n")[0]
        if paragraph:
            return " ".join(paragraph.split())
    return requirement["description"]


def auth_requirement(route: dict) -> dict:
    try:
        return AUTH_REQUIREMENTS[route["auth"]]
    except KeyError:
        raise SystemExit(
            f"{route['addon']}.{route['handler']}: auth={route['auth']!r} has no entry in AUTH_REQUIREMENTS"
        ) from None


def documents_missing_record(route: dict) -> bool:
    """Whether this handler answers 404 for a missing record although its path names no parameter."""
    key = (route["addon"], route["handler"])
    return key in SINGLETON_RECORD_404 or key in RECORD_QUERY_ROUTES


def refuse_stale_declarations(routes: list[dict]) -> None:
    """Stop the generator when a declared handler is gone, so its documented 404, query or page is not silently dropped."""
    handlers = {(route["addon"], route["handler"]) for route in routes}
    for name, declared in (
        ("SINGLETON_RECORD_404", SINGLETON_RECORD_404),
        ("RECORD_QUERY_ROUTES", RECORD_QUERY_ROUTES),
        ("PAGED_ROUTES", PAGED_ROUTES),
    ):
        stale = sorted(set(declared) - handlers)
        if stale:
            raise SystemExit(
                "api_surface: %s names no extracted route: %s" % (name, ", ".join("%s.%s" % pair for pair in stale))
            )


def paged_parameters(paged: dict) -> list[dict]:
    """The shared `limit` and `offset` page parameters of a list route, then the route's own.

    `parse_page` (docs/api/pagination.md) reads any non-negative `limit`: `0` means the route default and a value
    above the route maximum is capped, not refused, so the schema states no `maximum`."""
    default, maximum = paged["default_limit"], paged["max_limit"]
    return [
        {"in": "query", "name": "limit", "required": False,
         "description": (
             f"Page size. Missing or `0` means {default}; a value above {maximum} is capped at {maximum}."
         ),
         "schema": {"type": "integer", "minimum": 0, "default": default}},
        {"in": "query", "name": "offset", "required": False, "schema": {"type": "integer", "minimum": 0, "default": 0}},
        *paged["query"],
    ]


def operation_slug(path: str) -> str:
    """A stable, readable disambiguator from the literal segments of an API path.

    Parameter segments name no operation, so they are dropped; what remains names the action
    (``roles.disable``, ``documents.files.archive``). Two operations of one handler always differ
    in a literal segment, because a path that differed only in its converters would be the same route.
    """
    segments = [part for part in path.strip("/").split("/")
                if part and not (part.startswith("{") and part.endswith("}"))]
    if segments[:2] == ["api", "v1"]:
        segments = segments[2:]
    return ".".join(segments).lower()


def disambiguate_operation_ids(paths: dict) -> list[str]:
    """Make every ``operationId`` unique, keeping each existing id that is already unique.

    OpenAPI requires an operation id to identify one operation, and a generated client keys its
    methods by it. One handler serving several paths (archive/restore, lock/unlock) produced one id
    for all of them, so only a colliding id gains a path-derived suffix. Returns the rewritten ids and
    stops the generator when a suffix cannot separate two operations.
    """
    occurrences: dict = {}
    for path, entry in paths.items():
        for method, operation in entry.items():
            occurrences.setdefault(operation["operationId"], []).append((path, method, operation))
    rewritten = []
    for operation_id, sites in occurrences.items():
        if len(sites) == 1:
            continue
        seen = set()
        for path, _method, operation in sites:
            suffix = operation_slug(path)
            candidate = "%s.%s" % (operation_id, suffix)
            if not suffix or candidate in seen or candidate in occurrences:
                raise SystemExit(
                    "api_surface: cannot disambiguate operationId %r: %r collides"
                    % (operation_id, candidate)
                )
            seen.add(candidate)
            operation["operationId"] = candidate
            rewritten.append(candidate)
    return rewritten


def build_document(routes: list[dict], contract_schemas: dict) -> dict:
    paths: dict = {}
    for route in sorted(routes, key=lambda r: (r["addon"], r["paths"][0], r["handler"])):
        paged = PAGED_ROUTES.get((route["addon"], route["handler"]))
        record_query = RECORD_QUERY_ROUTES.get((route["addon"], route["handler"]), [])
        if paged and paged["schema"] not in contract_schemas:
            raise SystemExit(
                "api_surface: %s.%s documents the contract schema %r, which the contracts do not define"
                % (route["addon"], route["handler"], paged["schema"]),
            )
        for odoo_path in route["paths"]:
            path, path_params = openapi_params(odoo_path)
            entry = paths.setdefault(path, {})
            for method in sorted(route["methods"], key=lambda m: (METHOD_ORDER + [m]).index(m)):
                requirement = auth_requirement(route)
                secured = route["auth"] != "public"
                operation = {
                    "tags": [route["addon"]],
                    "summary": route["summary"] or route["handler"],
                    "operationId": f"{route['addon']}.{route['controller']}.{route['handler']}.{method.lower()}",
                    "x-liwan": {
                        "addon": route["addon"],
                        "controller": route["controller"],
                        "handler": route["handler"],
                        "route_type": route["http_type"],
                        "auth": route["auth"],
                        "readonly": route["readonly"],
                        "api_handler": route["api_handler"],
                        "feature_keys": route["feature_keys"],
                        "feature_operation": route["feature_operation"],
                        "contract_namespace": namespace_hint(odoo_path),
                    },
                    "responses": {"200": {"description": "Success (serializer-whitelisted shape)."}},
                }
                parameters = path_params + record_query + (paged_parameters(paged) if paged else [])
                if parameters:
                    operation["parameters"] = parameters
                if paged:
                    operation["responses"]["200"] = {
                        "description": "A page of `items` and the `total` the filter keeps.",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/%s" % paged["schema"]}}},
                    }
                if route["http_type"] == "json2":
                    operation["x-liwan"]["body"] = "application/json (JSON-RPC style params)"
                if secured:
                    operation["security"] = requirement["security"]
                    operation["responses"]["403"] = {"$ref": "#/components/responses/Forbidden"}
                    operation["responses"]["422"] = {"$ref": "#/components/responses/Invalid"}
                    if path_params or documents_missing_record(route):
                        operation["responses"]["404"] = {"$ref": "#/components/responses/NotFound"}
                else:
                    operation["security"] = requirement["security"]
                description = route_description(route)
                if description:
                    operation["description"] = description
                if route["auth"] == INTEGRATION_AUTH and method == "OPTIONS":
                    operation["security"] = []
                    operation["description"] = PREFLIGHT_DESCRIPTION
                    operation["responses"] = {
                        "204": {"description": "Preflight answered for an allowlisted origin."},
                        "404": {"$ref": "#/components/responses/NotFound"},
                    }
                entry[method.lower()] = operation

    disambiguate_operation_ids(paths)

    components = {
        "securitySchemes": {
            "sessionCookie": {
                "type": "apiKey",
                "in": "cookie",
                "name": "session_id",
                "description": "Odoo session cookie; browser traffic is same-origin.",
            },
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "API key in the Authorization header for machine routes; a session cookie alone answers 401.",
            },
        },
        "responses": {
            "Forbidden": {
                "description": "Caller lacks the capability or entitlement.",
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LiwanError"}}},
            },
            "NotFound": {
                "description": "Resource does not exist or is not visible.",
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LiwanError"}}},
            },
            "Invalid": {
                "description": "Payload failed validation.",
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LiwanError"}}},
            },
        },
        "schemas": {
            "LiwanError": {
                "type": "object",
                "description": "Contract error shape returned by api_handler with a real HTTP status.",
                "required": ["code", "message"],
                "properties": {
                    "code": {"type": "string", "examples": ["forbidden", "not_found", "invalid"]},
                    "message": {"type": "string"},
                    "field": {"type": "string"},
                    "details": {},
                },
            }
        },
    }
    for name, schema in sorted(contract_schemas.items()):
        schema = json.loads(json.dumps(schema))  # deep copy
        defs = schema.pop("$defs", {})
        for key, sub in defs.items():
            components["schemas"][f"{name}__{key}"] = sub
        components["schemas"][name] = _rebind_refs(schema, name, {k: f"{name}__{k}" for k in defs})

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "liwan /api/v1",
            "version": api_version(),
            "description": (
                "Generated surface of every /api/v1 route across the liwan Odoo addons, "
                "with contract schemas harvested from @liwan/contracts. Regenerate with "
                "`python3 tools/api_surface.py`; never edit by hand."
            ),
        },
        "servers": [{"url": "/", "description": "Same-origin behind the reverse proxy"}],
        "tags": sorted({r["addon"] for r in routes}),
        "paths": dict(sorted(paths.items())),
        "components": components,
    }


def _rebind_refs(node, root_name: str, mapping: dict):
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/") and ref[len("#/$defs/"):] in mapping:
            node["$ref"] = f"#/components/schemas/{mapping[ref[len('#/$defs/'):]]}"
        return {k: _rebind_refs(v, root_name, mapping) for k, v in node.items()}
    if isinstance(node, list):
        return [_rebind_refs(item, root_name, mapping) for item in node]
    return node


def harvest_contracts() -> dict:
    result = subprocess.run(
        ["node", str(TOOLS / "contracts_jsonschema.mjs")],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stderr)
        raise SystemExit("contracts harvest failed")
    return json.loads(result.stdout)


def capability_matrix(routes: list | None = None, allow: dict | None = None) -> dict:
    """``{"METHOD /path": gate summary}`` for every /api/v1 operation, derived statically.

    Paths use the openapi.json syntax (``{id}``); the rows come from tools/route_gate_policy.py.
    """
    import route_gate_policy  # imported here: the policy module imports this one for the extraction

    routes = routes if routes is not None else route_gate_policy.extract_routes(include_vendor=False)
    allow = allow if allow is not None else route_gate_policy.load_allowlist()
    operations = {}
    for route in routes:
        reason = allow["no_capability"].get(route.key)
        for odoo_path in route.paths:
            path = openapi_params(odoo_path)[0]
            for method in route.methods:
                operations[f"{method} {path}"] = {
                    "addon": route.addon,
                    "handler": route.handler,
                    "auth": route.auth,
                    "feature_keys": route.feature_keys,
                    "capability_source": route.capability_source or "none",
                    "capability_keys": route.capability_keys,
                    "capability_match": route.capability_match,
                    "no_capability_reason": reason,
                }
    return {
        "description": (
            "Route to capability matrix of every /api/v1 operation, paths as in openapi.json. "
            "capability_source is 'decorator' (requires_capability), 'body' (a check the handler or a "
            "helper makes before returning data; capability_keys lists the literal keys, empty when a "
            "helper resolves them) or 'none' (intentionally without one, see no_capability_reason). "
            "Generated by tools/api_surface.py; never edit by hand."
        ),
        "operations": dict(sorted(operations.items(), key=lambda item: (item[0].split(" ", 1)[1], item[0]))),
    }


def serialize(doc: dict) -> str:
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail when docs/api/openapi.json is stale")
    args = parser.parse_args()

    routes = extract_routes()
    refuse_stale_declarations(routes)
    doc = build_document(routes, harvest_contracts())
    rendered = serialize(doc)

    matrix = serialize(capability_matrix())

    if args.check:
        stale = [
            f"{path.relative_to(REPO)} is stale — run: python3 tools/api_surface.py"
            for path, text in ((OUTPUT, rendered), (CAPABILITIES_OUTPUT, matrix))
            if not path.exists() or path.read_text() != text
        ]
        for message in stale:
            sys.stderr.write(message + "\n")
        if stale:
            return 1
        print("openapi.json and route-capabilities.json are up to date")
        return 0

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(rendered)
    CAPABILITIES_OUTPUT.write_text(matrix)
    operations = sum(len(v) for v in doc["paths"].values())
    print(
        f"wrote {OUTPUT.relative_to(REPO)}: {len(doc['paths'])} paths, "
        f"{operations} operations, {len(doc['components']['schemas'])} schemas"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
