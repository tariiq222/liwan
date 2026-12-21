# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Architecture rules R1-R10 with a shrinking baseline.

Spec: docs/superpowers/specs/2026-10-05-liwan-reference-architecture-and-git-workflow-design.md
"""
from __future__ import annotations

import argparse
import ast
import dataclasses
import fnmatch
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAYERS_FILE = Path(__file__).resolve().parent / 'arch_layers.json'
BASELINE_FILE = Path(__file__).resolve().parent / 'arch_baseline.json'
DOCUMENTED_SUDO_FILE = Path(__file__).resolve().parent / 'arch_documented_sudo.json'

# The addon folder of the repository; the vendor layer keeps its addons in the same folder name under its root.
ADDONS_DIR = 'odoo-addons'
# Rank bands: 0-2 foundation (core, platform, api), 3 shared service, 4 app, 5 bridge, 6 customer overlay; the vendor
# layer's rank and root folder are the `vendor` block of arch_layers.json.
APPROVAL_TRAILER = 'Architecture-approved-by'
BRIDGE_RANK = 5
APP_RANK = 4
BASE_APPLICATIONS = frozenset({'liwan_documents', 'liwan_operations'})
FOUNDATION_MAX_RANK = 2
# R3: the most lines of Python (outside tests and migrations) a bridge addon may hold before it counts as an application.
BRIDGE_MAX_PYTHON_LINES = 700
# R3 (hard, never baselined): a bridge links two addons of the same layer only (application with application, or
# shared service/foundation with shared service/foundation/stock module); see bridge_layer_problems().
# R3 baseline keys of the bridge limit. The marker key (always count 0) is written with the baseline once the
# existing violations are recorded; only a baseline without it may take the bridge-limit counts for the first time.
BRIDGE_LIMIT_KINDS = ('bridge-model ', 'bridge-size ')
BRIDGE_LIMIT_RECORDED = 'bridge-limit recorded'

# R2 tokens that are not an addon of this repository: Odoo models.
# app_token() adds every registered application and bridge (ranks 4 and 5 in arch_layers.json).
STATIC_APP_TOKENS = ('project',)
ADDON_IMPORT = re.compile(r'odoo\.addons\.((?:liwan|customer)_\w+)')
CONTROL_PLANE_IMPORT = re.compile(r"""(?:from|import|require\()\s*\(?['"][^'"\n]*control-plane""")
# UI1: a file of a shared UI layer (packages/ui, packages/commercial-ui) reaches into an application, an addon, an app alias, the contracts or the control plane.
UI_LAYER_FORBIDDEN = re.compile(
    # A JS specifier needs its opening quote, so prose such as "moved from apps/web/app/x" in a comment is not an import;
    # CSS at-rules and url() may be unquoted.
    r"""(?:(?:\bfrom|\bimport|\brequire\(|import\.meta\.glob\()\s*[(\[]?\s*['"]|(?:@import|@source|url\()\s*['"]?)"""
    r"""(?:[./]*/)?(?:apps/|odoo-addons/|@/|@@/|~/|~~/|@liwan/contracts|[^'"\n]*control-plane)""",
)
UI_LAYER_FILES = ('.ts', '.vue', '.css')
# VA1: a file of the vendor admin app (a) imports an application, an addon, the customer contracts or the control plane, or
# leaves its own folder through a relative path or an alias, or (b) names an Odoo route as a string. Specifiers are read from
# quoted import forms (JS) and at-rules / url() (CSS) only, so prose in comments never matches; they are judged by path
# segment, so `~/components/control-plane-status` is fine while `../control-plane/x` is not.
JS_SPECIFIER = re.compile(r"""(?:\bfrom|\bimport|\brequire\(|import\.meta\.glob\()\s*[(\[]?\s*(['"`])([^'"`\n]+)\1""")
CSS_SPECIFIER = re.compile(r"""(?:@import|@source)\s*(?:url\()?\s*['"`]?([^'"`);\s]+)|\burl\(\s*['"`]?([^'"`)\s]+)""")
# nuxt.config / vitest.config strings that are paths: `extends`, `alias`, `srcDir`, layer entries.
CONFIG_PATH_STRING = re.compile(r"""['"`]((?:\.{1,2}|~~?|@@?)/[^'"`\n]*)['"`]""")
VENDOR_ADMIN_ODOO_ROUTE = re.compile(
    r"""['"`]/(?:api/v1|web|odoo|jsonrpc|json/2|websocket|mail|longpolling)(?:[/?#'"`]|$)""", re.MULTILINE)
VENDOR_ADMIN_FILES = ('.ts', '.vue', '.css', '.js', '.mjs', '.mts', '.cjs', '.tsx')
GENERATED_DIRS = {'node_modules', '.nuxt', '.output', 'dist', 'storybook-static'}
# R5 and the vendor layer: the JS/TS sources of apps/ and packages/ that may reach the control plane or the vendor layer.
PRODUCT_SOURCE_FILES = ('.ts', '.vue', '.js', '.mjs', '.cjs', '.mts', '.tsx')
PRODUCT_SOURCE_ROOTS = ('apps', 'packages')
# R5: the control plane itself, and the vendor admin app, where VA1 already forbids the import as a hard rule.
CONTROL_PLANE_SCAN_SKIPPED = ('apps/control-plane/', 'apps/vendor-admin/')
# The images a customer runs; none of them may carry the vendor layer. A stage named `vendor*` builds vendor artifacts.
CUSTOMER_DOCKERFILES = ('deploy/odoo/Dockerfile', 'apps/web/Dockerfile')
VENDOR_STAGE_PREFIX = 'vendor'
ARG_REFERENCE = re.compile(r'\$\{(\w+)\}|\$(\w+)')
# A reference no ARG default resolves (`${TARGETARCH}`, `${X:-y}`): it may stand for anything inside its path segment.
UNRESOLVED_ARG = re.compile(r'\$\{[^}]*\}|\$\w+')
# A heredoc opener (`<<EOF`, `<<-'EOF'`, `2<<END-X`): a whole shell word of a shell-form RUN, COPY or ADD (the only
# instructions BuildKit reads heredocs on); the lines up to its terminator are a body, not instructions. `<<-` lets the
# terminator line start with tabs.
HEREDOC = re.compile(r"""\d*<<(-?)(['"]?)([^<'"]+)\2""")
# A shell word: unquoted characters and quoted runs, quotes kept; whitespace outside quotes splits words, and a quote
# left open runs to the end of the line.
SHELL_WORD = re.compile(r"""(?:[^\s'"]|'[^']*'?|"(?:\\.|[^"\\])*"?)+""")
HEREDOC_INSTRUCTIONS = ('RUN', 'COPY', 'ADD')
GLOB_CHARS = re.compile(r'[*?\[]')
# Specifiers the vendor layer check reads beside the import forms.
REQUIRE_RESOLVE = re.compile(r"""\brequire\.resolve\(\s*(['"`])([^'"`\n]+)\1""")
IMPORT_META_URL = re.compile(r"""\bnew\s+URL\(\s*(['"`])([^'"`\n]+)\1\s*,\s*import\.meta\.url""")
PACKAGE_DEPENDENCY_FIELDS = ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies')
# A dependency value npm reads as a local folder without the `file:` prefix.
BARE_LOCAL_PATH = ('.', '/', '~/')
VENDOR_ADMIN_TEST_DIRS = {'test', 'tests', 'e2e'}
FORBIDDEN_SEGMENTS = {'apps', 'odoo-addons', 'control-plane'}
COMMERCIAL_IMPORT = re.compile(r"""(?:from|import)\s*\(?['"]@liwan/commercial-contracts""")
CUSTOMER_COMMERCIAL_MODULE = 'apps/web/server/utils/customer-commercial'
CUSTOMER_KIND = re.compile(r'\b(?:government|is_gov|gov_)', re.IGNORECASE)
SQL_TABLE = re.compile(
    r'\b(?:FROM|JOIN|UPDATE|INSERT\s+INTO|DELETE\s+FROM)\s+(?:ONLY\s+)?'
    r'(?!(?:OF|SET|LATERAL|SELECT|ROWS?|UNNEST|GENERATE_SERIES)\b)"?([a-z][a-z0-9_]*)"?',
    re.IGNORECASE,
)
# Constructs whose FROM is not a table reference: IS DISTINCT FROM and the argument of EXTRACT/SUBSTRING/...
SQL_NON_TABLE_FROM = re.compile(
    r'\bIS\s+(?:NOT\s+)?DISTINCT\s+FROM\b|\b(?:EXTRACT|SUBSTRING|TRIM|OVERLAY|POSITION)\s*\([^()]*\)', re.IGNORECASE,
)
ODOO_INHERIT = re.compile(r'''_inherit\s*=\s*['"](?!liwan\.)''')
ACCESS_OVERRIDE = re.compile(r'^\s+def (?:_search|check_access|_check_access)\(', re.MULTILINE)
ENABLED_FEATURE = re.compile(r'''['"]key['"]\s*:\s*['"][a-z_]+\.enabled['"]''')

Violations = dict[str, dict[str, int]]
# A weakening comparator: the weakenings one file content has that another one, compared with it, does not.
Weakenings = Callable[..., list[str]]


def is_test_path(path: Path) -> bool:
    parts = set(path.parts)
    return bool(parts & {'tests', '__tests__', 'e2e'}) or '.test.' in path.name or '.spec.' in path.name


def ui_layer_violations(text: str) -> int:
    """UI1: imports of an application, addon, alias, the contracts or the control plane in a shared UI layer file."""
    return count(UI_LAYER_FORBIDDEN, text)


def specifiers(text: str, file: Path) -> list[str]:
    """Import-like specifiers of one file: JS imports, CSS at-rules and url(), config path strings."""
    found = [m[1] for m in JS_SPECIFIER.findall(text)]
    if file.suffix == '.css' or file.suffix == '.vue':
        found += [first or second for first, second in CSS_SPECIFIER.findall(text)]
    if '.config.' in file.name:
        found += CONFIG_PATH_STRING.findall(text)
    return [item for item in found if ':' not in item and not item.startswith('data')]


def escapes_app(specifier: str, file: Path, app_dir: Path) -> bool:
    """A relative path or alias that resolves outside the application folder (`~/` and `@/` mean its `app/`, `~~/` and `@@/` its root)."""
    if specifier.startswith(('~~/', '@@/')):
        target = os.path.join(app_dir, specifier[3:])
    elif specifier.startswith(('~/', '@/')):
        target = os.path.join(app_dir, 'app', specifier[2:])
    elif specifier.startswith('.'):
        target = os.path.join(file.parent, specifier)
    else:
        return False
    base = os.path.normpath(app_dir)
    target = os.path.normpath(target)
    return target != base and not target.startswith(base + os.sep)


def vendor_admin_violations(text: str, file: Path, app_dir: Path) -> int:
    """VA1: forbidden imports, folder escapes or Odoo route strings in a vendor admin app file."""
    found = count(VENDOR_ADMIN_ODOO_ROUTE, text)
    for specifier in specifiers(text, file):
        segments = specifier.split('/')
        bare = not specifier.startswith(('.', '~', '@/', '@@'))
        if escapes_app(specifier, file, app_dir) or (
                bare and (FORBIDDEN_SEGMENTS & set(segments) or segments[:2] == ['@liwan', 'contracts'])):
            found += 1
    return found


def vendor_admin_imported(text: str, file: Path) -> int:
    """VA1: imports of the vendor admin app from the customer app (a `vendor-admin` path segment)."""
    return sum('vendor-admin' in specifier.split('/') for specifier in specifiers(text, file))


def is_vendor_admin_test(rel: Path) -> bool:
    """Tight exemption: *.test.* / *.spec.* files and the top-level test, tests or e2e folder of the app."""
    parts = rel.parts[2:]
    return '.test.' in rel.name or '.spec.' in rel.name or (len(parts) > 1 and parts[0] in VENDOR_ADMIN_TEST_DIRS)


def count(pattern: re.Pattern[str], text: str) -> int:
    return len(pattern.findall(text))


def app_token(ranks: dict[str, int]) -> re.Pattern[str]:
    """R2: `<prefix>.x` and `<addon>.` tokens a foundation file must not contain.

    Each registered application or bridge `liwan_<name>` contributes `<name>.` (its capability
    and feature keys) and `liwan_<name>.` (its xml ids and imports). Shared services (rank 3),
    the foundation and customer overlays contribute nothing. Longer alternatives come first,
    and `\\b` keeps `meetings_pmo.` inside `liwan_meetings_pmo.` from counting twice.
    """
    addons = sorted((a for a, rank in ranks.items() if rank in (APP_RANK, BRIDGE_RANK)), key=lambda a: (-len(a), a))
    prefixes = sorted({*STATIC_APP_TOKENS, *(a.removeprefix('liwan_') for a in addons)}, key=lambda p: (-len(p), p))
    names = '|'.join(map(re.escape, addons)) or '(?!)'
    return re.compile(rf'\b(?:(?:{"|".join(map(re.escape, prefixes))})\.[a-z_]|(?:{names})\.)')


def manifest_depends(text: str) -> list[str]:
    return list(ast.literal_eval(text).get('depends', []))


def unregistered_addons(addons: list[str], ranks: dict[str, int], exempt: list[str]) -> list[str]:
    return sorted(a for a in addons if a not in ranks and a not in exempt)


def core_depends_violations(depends: list[str]) -> dict[str, int]:
    """R1: liwan_core depends on base only."""
    return {f'liwan_core depends on {dep}': 1 for dep in depends if dep != 'base'}


def layer_violations(addon: str, targets: list[str], ranks: dict[str, int], kind: str) -> dict[str, int]:
    """R3/R4: a layered addon may only reach a strictly lower rank."""
    found: dict[str, int] = {}
    for target in targets:
        if target == addon or target not in ranks:
            continue
        if (
            kind == 'depends on' and addon == 'liwan_approval_service'
            and target == 'base_tier_validation' and ranks[addon] == ranks[target] == 3
        ):
            continue
        if ranks[target] >= ranks[addon]:
            key = f'{addon} {kind} {target}'
            found[key] = found.get(key, 0) + 1
    return found


def _decorator_name(node: ast.expr) -> str:
    target = node.func if isinstance(node, ast.Call) else node
    return target.attr if isinstance(target, ast.Attribute) else getattr(target, 'id', '')


def sudo_sites(text: str, superuser_id: bool = True) -> list[tuple[int, str]]:
    """R7: the (line, kind) of every sudo site: `.sudo()` calls, `su=True` keywords and used SUPERUSER_ID names.

    `sudo_calls` is its length, so the count and the per-line report can never drift apart. Comments and
    strings are not counted; a call that both chains `.sudo()` and passes `su=True` is two sites.
    """
    tree = ast.parse(text)
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == 'sudo':
                sites.append((node.lineno, 'sudo'))
            for kw in node.keywords:
                if kw.arg == 'su' and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    sites.append((node.lineno, 'su'))
        elif superuser_id and isinstance(node, ast.Name) and node.id == 'SUPERUSER_ID':
            sites.append((node.lineno, 'SUPERUSER_ID'))
    return sorted(sites)


def sudo_calls(text: str, superuser_id: bool = True) -> int:
    """R7: the number of sudo sites of one file."""
    return len(sudo_sites(text, superuser_id))


def _class_strings(node: ast.ClassDef, attribute: str) -> list[str]:
    """The string constants a class body assigns to `attribute` (a single string or a list or tuple of strings)."""
    found: list[str] = []
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == attribute for t in stmt.targets):
            found += [c.value for c in _string_constants(stmt.value)]
    return found


def new_models(text: str) -> int:
    """R3: classes that define a model of their own, a `_name` that is not one of the models the class inherits."""
    total = 0
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ClassDef):
            names = _class_strings(node, '_name')
            if names and not set(names) & set(_class_strings(node, '_inherit')):
                total += 1
    return total


def bridge_limit_violations(addon: str, files: list[Path]) -> dict[str, int]:
    """R3: a bridge addon defines no model of its own and stays within BRIDGE_MAX_PYTHON_LINES lines of Python."""
    sources = [_read(p) for p in files if p.suffix == '.py' and 'migrations' not in p.parts]
    found: dict[str, int] = {}
    _put(found, f'bridge-model odoo-addons/{addon}', sum(new_models(text) for text in sources))
    _put(found, f'bridge-size odoo-addons/{addon}', max(0, sum(len(text.splitlines()) for text in sources) - BRIDGE_MAX_PYTHON_LINES))
    return found


def depends_closure(manifests: dict[str, list[str]]) -> dict[str, set[str]]:
    """The addons each addon reaches through its manifest `depends`, directly or through other addons of MANIFESTS."""
    def reach(addon: str, seen: set[str]) -> set[str]:
        for dep in manifests.get(addon, []):
            if dep not in seen:
                seen.add(dep)
                reach(dep, seen)
        return seen

    return {addon: reach(addon, set()) for addon in manifests}


def bridge_layer_problems(addon: str, depends: list[str], ranks: dict[str, int], closure: dict[str, set[str]]) -> list[str]:
    """R3: a bridge links applications with applications, or lower layers with lower layers, never both kinds.

    Stock and OCA modules have no rank and are ignored. A lower-layer dependency that another listed lower-layer one
    already brings in (CLOSURE) does not count, nor does one that every listed application brings in when two or more
    applications are listed (an application pair that also lists `liwan_api`). A single application next to a
    lower-layer addon it depends on is exactly the case this rule rejects, so it still counts.
    """
    listed = [dep for dep in dict.fromkeys(depends) if dep in ranks]
    apps = [dep for dep in listed if ranks[dep] == APP_RANK]
    lower = [dep for dep in listed if ranks[dep] < APP_RANK]
    lower = [
        dep for dep in lower
        if not any(dep in closure.get(other, set()) for other in lower if other != dep)
        and not (len(apps) > 1 and all(dep in closure.get(app, set()) for app in apps))
    ]
    if not (apps and lower):
        return []
    return [
        f'bridge addon {addon} links application {", ".join(apps)} with lower-layer addon {", ".join(lower)}: '
        f'the application must depend on {", ".join(lower)} from inside its own addon (R3)'
    ]


# R10: a route names its feature, or (requires_registered_feature) the features installed addons register for it.
FEATURE_GATES = frozenset({'requires_feature', 'requires_registered_feature', 'requires_tenant_access'})


def routes_without_feature(text: str) -> list[str]:
    """R10: controller functions with a route decorator and no feature gate."""
    missing = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef):
            names = [_decorator_name(d) for d in node.decorator_list]
            if 'route' in names and not FEATURE_GATES & set(names):
                missing.append(node.name)
    return missing


def _scope_nodes(scope: ast.AST) -> list[ast.AST]:
    """Nodes of one function body (or the module), not descending into nested functions."""
    found: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        found.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack.extend(ast.iter_child_nodes(node))
    return found


def _string_constants(node: ast.AST) -> list[ast.Constant]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def _sql_strings(text: str) -> list[str]:
    """String constants (f-string literal parts included) inside arguments of `.execute(...)` / `SQL(...)`.

    A Name argument also contributes the strings assigned to that name in the same function (module-level
    calls: module-level assignments), through `=`, annotated `=` and `+=`.
    """
    tree = ast.parse(text)
    seen: set[int] = set()
    strings: list[str] = []

    def collect(node: ast.AST) -> None:
        for const in _string_constants(node):
            if id(const) not in seen:
                seen.add(id(const))
                strings.append(const.value)

    scopes = [tree, *(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))]
    for scope in scopes:
        nodes = _scope_nodes(scope)
        assigned: dict[str, list[ast.AST]] = {}
        for node in nodes:
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and isinstance(node.target, ast.Name):
                targets = [node.target.id]
            else:
                continue
            if node.value is not None:
                for name in targets:
                    assigned.setdefault(name, []).append(node.value)
        for node in nodes:
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', '')
            if name not in ('execute', 'SQL'):
                continue
            pending = [*node.args, *(kw.value for kw in node.keywords)]
            resolved: set[str] = set()
            while pending:
                arg = pending.pop()
                collect(arg)
                for n in ast.walk(arg):
                    if isinstance(n, ast.Name) and n.id not in resolved:
                        resolved.add(n.id)
                        pending.extend(assigned.get(n.id, []))
    return strings


def sql_on_odoo_tables(text: str) -> int:
    """R9: SQL passed to execute()/SQL() that names a table that is not a liwan_ table."""
    return sum(
        1 for sql in _sql_strings(text) for table in SQL_TABLE.findall(SQL_NON_TABLE_FROM.sub(' ', sql)) if not table.lower().startswith('liwan_')
    )


def odoo_access_overrides(text: str) -> int:
    """R9: _search/check_access overrides in a file that extends an Odoo model."""
    return count(ACCESS_OVERRIDE, text) if ODOO_INHERIT.search(text) else 0


def pascal(name: str) -> str:
    return ''.join(part.capitalize() for part in name.split('-'))


def kebab(prefix: str) -> str:
    return re.sub(r'(?<!^)(?=[A-Z])', '-', prefix).lower()


def tag_prefixes(dirs: dict) -> list[str]:
    """PascalCase tag prefixes of an app's components: the optional `tags` list, else one per components folder."""
    return list(dirs['tags']) if dirs.get('tags') else [pascal(d) for d in dirs['components']]


def component_tag(prefix: str) -> re.Pattern[str]:
    """A Nuxt tag starting with a PascalCase prefix: PascalCase or kebab-case, with or without `Lazy`."""
    return re.compile(rf'<(?:Lazy)?{re.escape(prefix)}[A-Z]|<(?:lazy-)?{re.escape(kebab(prefix))}-[a-z]')


# Strings are matched first so a `//` inside one (a URL) does not start a comment.
SOURCE_TOKEN = re.compile(
    r"""('(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`)|(/\*.*?\*/|//[^\n]*|<!--.*?-->)""",
    re.DOTALL,
)
IMPORT_SPECIFIER = re.compile(
    r"""(?:\b(?:import|export)\b[^'"`;]*?\bfrom\s*|\bimport\s*\(?\s*)(['"])([^'"\n]+)\1""",
)


def strip_comments(text: str) -> str:
    return SOURCE_TOKEN.sub(lambda m: m.group(1) or ' ', text)


def mask_strings(text: str) -> str:
    """The same text with every string body blanked, so parenthesis scanning never sees one inside a string."""
    return SOURCE_TOKEN.sub(
        lambda m: m.group(1)[:1] + ' ' * (len(m.group(1)) - 2) + m.group(1)[-1:] if m.group(1) else ' ', text,
    )


DEFINE_PAGE_META = re.compile(r'\bdefinePageMeta\s*\(')
MIDDLEWARE_PROPERTY = re.compile(r'\bmiddleware\s*:\s*(?:\[([^\[\]]*)\]|([^,}\n]+))')
STRING_LITERAL = re.compile(r"""'([^'\n]*)'|"([^"\n]*)"|`([^`]*)`""")


def define_page_meta_arguments(text: str) -> list[str]:
    """The argument text of every `definePageMeta(...)` call; comments and strings are not scanned for its parentheses."""
    code = strip_comments(text)
    scan = mask_strings(code)
    arguments = []
    for match in DEFINE_PAGE_META.finditer(scan):
        depth = 1
        for index in range(match.end(), len(scan)):
            if scan[index] == '(':
                depth += 1
            elif scan[index] == ')':
                depth -= 1
                if depth == 0:
                    arguments.append(code[match.end():index])
                    break
    return arguments


def string_literals(text: str) -> list[str]:
    """The contents of the quoted string literals in one source fragment."""
    return [first or second or third for first, second, third in STRING_LITERAL.findall(text)]


def declared_middleware(argument: str) -> list[str]:
    """The names one `definePageMeta(...)` argument list gives to its `middleware` property.

    The property is located on a string-blanked copy so a `middleware:` inside a string value is no
    declaration, while the names themselves are read from the original text.
    """
    scan = mask_strings(argument)
    names = []
    for match in MIDDLEWARE_PROPERTY.finditer(scan):
        group = 1 if match.group(1) is not None else 2
        names += string_literals(argument[match.start(group):match.end(group)])
    return names


def page_declares_middleware(text: str, middleware: str) -> bool:
    """R8: the page declares the middleware as the value of a `definePageMeta(...)` middleware property."""
    return any(middleware in declared_middleware(argument) for argument in define_page_meta_arguments(text))


def import_specifiers(text: str, rel: str | None = None) -> list[str]:
    """Module specifiers of static and dynamic imports (comments ignored, `import.meta.glob` excluded).

    A relative specifier is resolved against the importing file's folder `rel` (a repository path)
    so `../hr/manifest` from modules/pmo/ becomes `.../modules/hr/manifest`.
    """
    found = []
    for match in IMPORT_SPECIFIER.finditer(strip_comments(text)):
        spec = match.group(2)
        if spec.startswith('.') and rel:
            spec = posixpath.normpath(posixpath.join(posixpath.dirname(rel), spec))
        found.append(spec)
    return found


def commercial_path_allowed(path: str, allowances: list[str]) -> bool:
    """A slash-terminated entry covers a directory; any other entry covers exactly one file."""
    return any(path.startswith(entry) if entry.endswith('/') else path == entry for entry in allowances)


def commercial_imports(text: str, rel: str) -> int:
    """Count commercial contract imports and imports of the customer server helper."""
    aliases = {
        '~/': 'apps/web/app/', '@/': 'apps/web/app/',
        '~~/': 'apps/web/', '@@/': 'apps/web/', '#server/': 'apps/web/server/',
    }
    total = count(COMMERCIAL_IMPORT, text)
    for specifier in import_specifiers(text, rel):
        prefix = specifier.partition('/')[0] + '/'
        if prefix in aliases:
            specifier = posixpath.normpath(aliases[prefix] + specifier[len(prefix):])
        if specifier in (CUSTOMER_COMMERCIAL_MODULE, CUSTOMER_COMMERCIAL_MODULE + '.ts', CUSTOMER_COMMERCIAL_MODULE + '.js'):
            total += 1
    return total


WEB_APP_DIR = 'apps/web/app/'
# Shell composables outside composables/nav: the navigation, rail, palette and shortcut models every module shares.
SHELL_COMPOSABLES = ('useShellModel.ts', 'useShellNavigation.ts', 'useShellShortcuts.ts', 'useQuickViews.ts', 'usePalette.ts')
SOURCE_EXTENSION = re.compile(r'\.(?:ts|vue|js)$')


def web_import_target(specifier: str) -> str | None:
    """The `apps/web/app`-relative path a specifier names, without extension; None for a package or an unresolved relative one."""
    if specifier.startswith(('@/', '~/')):
        return SOURCE_EXTENSION.sub('', specifier[2:])
    if specifier.startswith(WEB_APP_DIR):
        return SOURCE_EXTENSION.sub('', specifier[len(WEB_APP_DIR):])
    return None


def web_path_owner(app_path: str, web_apps: dict) -> str | None:
    """The app that declares `app_path` (relative to apps/web/app, no extension) among its `composables` globs."""
    for app, dirs in web_apps.items():
        # `*` stays inside one folder level, so `utils/project*` never claims `utils/projects/x`.
        if any(app_path.count('/') == pattern.count('/') and fnmatch.fnmatchcase(app_path, pattern) for pattern in dirs.get('composables', [])):
            return app
    return None


def foreign_component_uses(text: str, own_app: str, web_apps: dict, rel: str | None = None) -> int:
    """R3 (web): tags or imports of another app's components, module manifest folder or declared composables."""
    total = 0
    code = strip_comments(text)
    specifiers = import_specifiers(text, rel)
    for specifier in specifiers:
        target = web_import_target(specifier)
        owner = web_path_owner(target, web_apps) if target else None
        if owner and owner != own_app:
            total += 1
    for app, dirs in web_apps.items():
        if app == own_app:
            continue
        total += sum(1 for s in specifiers if re.search(rf'(?:^|/)modules/{re.escape(app)}(?:/|$)', s))
        for prefix in tag_prefixes(dirs):
            total += len(component_tag(prefix).findall(code))
        for directory in dirs['components']:
            total += sum(1 for s in specifiers if re.search(rf'(?:^|/)components/{re.escape(directory)}(?:/|$)', s))
    return total


def increases(current: Violations, baseline: Violations) -> list[str]:
    problems = []
    for rule in sorted(current):
        base = baseline.get(rule, {})
        for key, have in sorted(current[rule].items()):
            if have > base.get(key, 0):
                problems.append(f'{rule}: {key}: {have} found, baseline allows {base.get(key, 0)}')
    return problems


def stale(current: Violations, baseline: Violations) -> list[str]:
    problems = []
    for rule in sorted(baseline):
        now = current.get(rule, {})
        for key, allowed in sorted(baseline[rule].items()):
            if now.get(key, 0) < allowed:
                problems.append(
                    f'{rule}: {key}: {now.get(key, 0)} found, baseline says {allowed}; '
                    'lower the baseline with --write-baseline',
                )
    return problems


def compare(current: Violations, baseline: Violations) -> list[str]:
    return increases(current, baseline) + stale(current, baseline)


def rule_totals(v: Violations) -> dict[str, int]:
    return {rule: sum(keys.values()) for rule, keys in v.items()}


def totals_growth(new: dict[str, int], old: dict[str, int], label: str) -> list[str]:
    return [
        f'{rule}: baseline total {have} exceeds {label} total {old.get(rule, 0)}'
        for rule, have in sorted(new.items()) if have > old.get(rule, 0)
    ]


def bridge_limit_recorded(v: Violations) -> bool:
    """R3: whether this baseline already recorded the existing bridge-limit violations."""
    return BRIDGE_LIMIT_RECORDED in v.get('R3', {})


def comparable_totals(v: Violations, older: Violations) -> dict[str, int]:
    """The rule totals of V to compare with OLDER's; the bridge-limit counts are left out while OLDER never recorded them."""
    totals = rule_totals(v)
    if not bridge_limit_recorded(older) and 'R3' in totals:
        totals['R3'] -= sum(count for key, count in v['R3'].items() if key.startswith(BRIDGE_LIMIT_KINDS))
    return totals


class UnknownRef(RuntimeError):
    pass


def _git_show(root: Path, ref: str, rel: str) -> str | None:
    """File content at REF, or None when only that path is missing there."""
    verify = subprocess.run(
        ['git', 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}'],
        cwd=root, capture_output=True, text=True, check=False, shell=False,
    )
    if verify.returncode != 0:
        raise UnknownRef(f"git rev-parse {ref} failed: unknown ref '{ref}'")
    return file_at(root, ref, rel)


def file_at(root: Path, rev: str, rel: str) -> str | None:
    """File content at REV, or None when REV has no such path (a root commit has no `REV^` either)."""
    done = subprocess.run(
        ['git', 'show', f'{rev}:{rel}'], cwd=root, capture_output=True, text=True, check=False, shell=False,
    )
    return done.stdout if done.returncode == 0 else None


def ratchet_problems(
    ref: str, root: Path, layers_file: Path, baseline_file: Path, written: Violations, baseline_exists: bool,
    documented_file: Path | None = None,
) -> list[str]:
    """Compare the baseline totals, the layers file and the documented sudo cases with the same files at REF."""
    ref_baseline = _git_show(root, ref, baseline_file.relative_to(root).as_posix())
    ref_layers = _git_show(root, ref, layers_file.relative_to(root).as_posix())
    problems = []
    if ref_baseline is not None:
        if not baseline_exists:
            problems.append(f'baseline file deleted; restore it from {ref}')
        ref_violations = json.loads(ref_baseline)
        problems += totals_growth(comparable_totals(written, ref_violations), rule_totals(ref_violations), ref)
    if ref_layers is not None:
        layer_problems = layers_weakened(json.loads(ref_layers), json.loads(_read(layers_file)), root)
        if layer_problems and not change_approved(ref, root, layers_file, layer_weakenings):
            problems += layer_problems
    if documented_file is not None:
        problems += documented_growth(ref, root, documented_file)
    return problems


def layer_weakenings(root: Path, before: str | None, after: str | None) -> list[str]:
    """The arch_layers.json weakenings the `after` content has that `before` does not; an absent file is empty."""
    if after is None:
        return []
    return layers_weakened(json.loads(before) if before is not None else {}, json.loads(after), root)


def documented_weakenings(_root: Path, before: str | None, after: str | None) -> list[str]:
    """The documented sudo cases whose count the `after` content raises above `before`; an absent file is empty.

    `_root` only completes the `change_approved` weakening-comparator signature; a documented case count
    needs no filesystem lookup.
    """
    old = documented_counts(json.loads(before)) if before is not None else {}
    new = documented_counts(json.loads(after)) if after is not None else {}
    return [rel for rel, count in sorted(new.items()) if count > old.get(rel, 0)]


def commits_touching(root: Path, ref: str, rel: str) -> list[tuple[str, str]]:
    """The (commit id, message body) of every commit in REF..HEAD that changes `rel`, one entry per commit.

    `--full-history` keeps the commits behind a merge: the default path simplification drops the commit
    that made a change when a later merge also touches the file, which would hide the weakening to attribute.
    The listing is keyed by commit id, so a commit with an empty message is still one entry.
    """
    done = subprocess.run(
        ['git', 'log', '--full-history', '--format=%H%x1f%B%x00', f'{ref}..HEAD', '--', rel],
        cwd=root, capture_output=True, text=True, check=False, shell=False,
    )
    commits = []
    for record in done.stdout.split('\x00'):
        if '\x1f' in record:
            sha, body = record.split('\x1f', 1)
            commits.append((sha.strip(), body))
    return commits


def commit_approved(body: str) -> bool:
    """One commit message carries the owner approval trailer."""
    return bool(re.search(rf'^{re.escape(APPROVAL_TRAILER)}: .+$', body, re.MULTILINE))


def commit_parents(root: Path, sha: str) -> list[str]:
    """The parent commit ids of SHA, in order (nothing for a root commit or an unknown id)."""
    done = subprocess.run(
        ['git', 'log', '-1', '--format=%P', sha], cwd=root, capture_output=True, text=True, check=False, shell=False,
    )
    return done.stdout.split()


def change_approved(
    ref: str, root: Path, tracked_file: Path, weakenings: Weakenings,
) -> bool:
    """True when every commit in REF..HEAD that introduces a weakening carries the owner approval trailer.

    `weakenings(root, before, after)` lists the weakenings the file content at a commit has that another
    content does not, and it is asked for every parent. A commit introduces a weakening only when no parent
    already has it, so a merge that merely combines branches whose weakenings their own commits carry needs
    no trailer of its own, while a weakening no parent has (a conflict resolution) does. A commit with no
    parent is compared with an empty file, and a range that introduces no weakening at all is not approved,
    because the weakening then comes from something outside the range (an uncommitted edit).
    """
    rel = tracked_file.relative_to(root).as_posix()
    approved = 0
    for sha, body in commits_touching(root, ref, rel):
        after = file_at(root, sha, rel)
        parents = commit_parents(root, sha) or [f'{sha}^']  # no parent: compared with an empty file
        introduced = set.intersection(*(
            set(weakenings(root, file_at(root, parent, rel), after)) for parent in parents
        ))
        if not introduced:
            continue
        if not commit_approved(body):
            return False
        approved += 1
    return approved > 0


def documented_counts(documented: dict) -> dict[str, int]:
    return {rel: case['count'] for rel, case in documented.get('cases', {}).items()}


def documented_at(ref: str, root: Path, documented_file: Path) -> dict | None:
    """The sudo registry content at REF, or None when REF has no such file; an unknown ref raises."""
    ref_text = _git_show(root, ref, documented_file.relative_to(root).as_posix())
    return json.loads(ref_text) if ref_text is not None else None


def documented_growth(ref: str, root: Path, documented_file: Path) -> list[str]:
    """R7: a documented case that no longer exists in the code, or a count below it.

    The owner removed the `Architecture-approved-by:` requirement for documenting a
    sudo case (decision 2026-10-25): a written reason is still mandatory and still has to
    name the elevating call and the blocking ACL or rule (tools/sudo_gate.py), but adding
    one no longer needs a trailer. What remains here is the stale direction: a documented
    count that the code no longer reaches is a defect, not a licence.
    """
    ref_text = _git_show(root, ref, documented_file.relative_to(root).as_posix())
    old = documented_counts(json.loads(ref_text)) if ref_text is not None else {}
    new = documented_counts(json.loads(_read(documented_file))) if documented_file.is_file() else {}
    # A count may only shrink together with the code: the recorded cases must still be
    # reachable. A file whose own documented count drops while its sudo sites stay put
    # is a stale record, not a cleanup.
    problems = []
    for rel, have in sorted(new.items()):
        if have >= old.get(rel, 0):
            continue
        text = _read(root / rel) if (root / rel).is_file() else ''
        sites = len(sudo_sites(text)) if text else 0
        if sites < have:
            problems.append(
                f'R7: {rel}: documented sudo case count fell from {old.get(rel, 0)} to {have} '
                f'but the file has {sites} sudo sites; correct the documented count',
            )
    return problems


def without_documented(current: Violations, documented: dict[str, int]) -> Violations:
    """The violations that are left for the baseline once the documented sudo cases are taken out of R7."""
    r7 = {rel: n - documented.get(rel, 0) for rel, n in current.get('R7', {}).items()}
    return {**current, 'R7': {rel: n for rel, n in r7.items() if n > 0}}


def documented_problems(documented: dict[str, int], current: Violations) -> list[str]:
    """Documented sudo cases must still exist in the code; the registry is their only description."""
    problems = []
    for rel, allowed in sorted(documented.items()):
        found = current.get('R7', {}).get(rel, 0)
        if found < allowed:
            problems.append(
                f'R7: {rel}: {found} found, documented sudo case says {allowed}; lower or remove it in {DOCUMENTED_SUDO_FILE.name}',
            )
    return problems


def _web_owners(web_apps: dict, kind: str) -> dict[str, str]:
    return {d: app for app, dirs in web_apps.items() for d in dirs.get(kind, [])}


def _web_tags(web_apps: dict) -> dict[str, list[str]]:
    """The effective tag prefixes of every registered web app (its `tags`, else one per components folder)."""
    return {app: tag_prefixes(dirs) for app, dirs in web_apps.items()}


def layers_weakened(old: dict, new: dict, root: Path) -> list[str]:
    """Changes to arch_layers.json that hide violations; strengthening changes are not listed."""
    problems = [f'exempt list grew: {a}' for a in new.get('exempt', []) if a not in set(old.get('exempt', []))]
    new_ranks = new.get('ranks', {})
    roots = [root / ADDONS_DIR] + [vendor_addons_root(root, block) for block in (old.get('vendor'), new.get('vendor')) if block]
    for addon, rank in old.get('ranks', {}).items():
        if addon in new_ranks and new_ranks[addon] != rank:
            problems.append(f'rank of {addon} changed {rank} -> {new_ranks[addon]}')
        elif addon not in new_ranks and any((base / addon).is_dir() for base in roots):
            problems.append(f'{addon} removed from arch_layers.json')
    # The vendor block decides where the control-plane exception applies and which rank sits on top.
    if old.get('vendor') != new.get('vendor'):
        problems.append(
            f'vendor layer changed: {json.dumps(old.get("vendor"), sort_keys=True)} -> {json.dumps(new.get("vendor"), sort_keys=True)}',
        )
    old_commercial, new_commercial = old.get('commercial', {}), new.get('commercial', {})
    old_allowed = old_commercial.get('allowed', [])
    problems += [
        f'commercial allowed list grew: {path}' for path in new_commercial.get('allowed', [])
        if not commercial_path_allowed(path, old_allowed)
    ]
    new_pages = new_commercial.get('pages', {})
    problems += [
        f'commercial page gate weakened: {folder}' for folder, middleware in old_commercial.get('pages', {}).items()
        if new_pages.get(folder) != middleware
    ]
    for kind, base in (('components', 'components'), ('pages', 'pages')):
        old_owner, new_owner = _web_owners(old.get('web_apps', {}), kind), _web_owners(new.get('web_apps', {}), kind)
        for directory, app in old_owner.items():
            if new_owner.get(directory) != app and (root / 'apps' / 'web' / 'app' / base / directory).is_dir():
                problems.append(f'web app folder {directory} moved from {app} to {new_owner.get(directory, "nowhere")}')
    # A tag prefix is what R3 matches against an app's components, so an app that stops covering one
    # hides foreign component uses. Only the effective prefixes count: a `tags` entry the components
    # folders already derive is removable without losing anything.
    old_prefixes, new_prefixes = _web_tags(old.get('web_apps', {})), _web_tags(new.get('web_apps', {}))
    problems += [
        f'web app tag {prefix} removed from {app}'
        for app, prefixes in old_prefixes.items()
        for prefix in prefixes if prefix not in new_prefixes.get(app, [])
    ]
    new_web_apps = new.get('web_apps', {})
    for app, dirs in old.get('web_apps', {}).items():
        kept = set(new_web_apps.get(app, {}).get('composables', []))
        problems += [
            f'web app composables {pattern} removed from {app}' for pattern in dirs.get('composables', [])
            if pattern not in kept and _declared_files(root, pattern)
        ]
    return problems


def _declared_files(root: Path, pattern: str) -> list[Path]:
    """Source files under apps/web/app whose extensionless path matches a declared `composables` glob."""
    base = root / 'apps' / 'web' / 'app'
    return [
        path for path in base.rglob('*') if path.is_file() and path.suffix in ('.ts', '.vue')
        and fnmatch.fnmatchcase(SOURCE_EXTENSION.sub('', path.relative_to(base).as_posix()), pattern)
    ]


def _read(path: Path) -> str:
    return path.read_text(encoding='utf-8', errors='replace')


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _put(found: dict[str, int], key: str, value: int) -> None:
    if value:
        found[key] = value


def _addon_files(addon_dir: Path, suffixes: tuple[str, ...], root: Path | None = None) -> list[Path]:
    return sorted(
        p for p in addon_dir.rglob('*')
        if p.is_file() and p.suffix in suffixes and not is_test_path(p.relative_to(root) if root else p)
        and '__pycache__' not in p.parts and 'i18n' not in p.parts
    )


def new_app_r2_hits(root: Path, layers: dict, app: str) -> dict[str, int]:
    """R2 hits a new application `app` (addon `liwan_<app>`, rank 4) would add to files of rank 0-3.

    The token set is built exactly as `collect` does, once for the current ranks and once with the
    new application added; a file whose count grows would gain a violation.
    """
    ranks = layers['ranks']
    before, after = app_token(ranks), app_token({**ranks, f'liwan_{app}': APP_RANK})
    addons_root = root / 'odoo-addons'
    hits: dict[str, int] = {}
    if app in STATIC_APP_TOKENS:
        # Already an R2 token (an Odoo model), so no count can grow.
        hits[f'STATIC_APP_TOKENS contains {app!r}'] = 1
    for addon, rank in sorted(ranks.items()):
        if rank >= APP_RANK or not (addons_root / addon).is_dir():
            continue
        for path in _addon_files(addons_root / addon, ('.py', '.xml', '.csv'), root):
            if path.name == '__manifest__.py':
                continue
            text = _read(path)
            grown = count(after, text) - count(before, text)
            if grown > 0:
                hits[_rel(path, root)] = grown
    return hits


def registered_vendor() -> dict:
    """The `vendor` block of tools/arch_layers.json: the vendor layer's rank and root folder."""
    return json.loads(_read(LAYERS_FILE))['vendor']


def vendor_addons_root(root: Path, vendor: dict) -> Path:
    """The folder of the vendor layer's Odoo addons, `<vendor root>odoo-addons/`."""
    return root / vendor['root'] / ADDONS_DIR


def addon_roots(root: Path, vendor: dict) -> list[Path]:
    """The folders that hold Odoo addons: `odoo-addons/` and the vendor layer's addon folder."""
    return [root / ADDONS_DIR, vendor_addons_root(root, vendor)]


def addon_locations(root: Path, vendor: dict) -> tuple[dict[str, Path], list[str]]:
    """Every addon folder of both addon roots, by name, and a hard problem for a name present in both."""
    found: dict[str, Path] = {}
    hard = []
    for base in addon_roots(root, vendor):
        for manifest in sorted(base.glob('*/__manifest__.py')):
            name = manifest.parent.name
            if name in found:
                hard.append(f'addon {name} exists in both {_rel(found[name].parent, root)}/ and {_rel(base, root)}/')
            else:
                found[name] = manifest.parent
    return found, hard


def vendor_rank_problems(addons: dict[str, Path], ranks: dict[str, int], root: Path, vendor: dict) -> list[str]:
    """The vendor rank is the top and belongs to the vendor root: no rank above it, and only its addons at or above it."""
    vendor_base = vendor_addons_root(root, vendor)
    hard = [
        f'addon {name} has rank {rank}, above the vendor rank {vendor["rank"]}, which is the top'
        for name, rank in sorted(ranks.items()) if rank > vendor['rank']
    ]
    for name, path in sorted(addons.items()):
        if name not in ranks or ranks[name] > vendor['rank']:
            continue
        inside = path.parent == vendor_base
        if inside and ranks[name] != vendor['rank']:
            hard.append(f'vendor addon {name} must have the vendor rank {vendor["rank"]}, not {ranks[name]}')
        elif not inside and ranks[name] == vendor['rank']:
            hard.append(f'addon {name} has the vendor rank {vendor["rank"]} but lives outside {_rel(vendor_base, root)}/')
    return hard


def imported_addons(text: str) -> set[str]:
    """The addons whose modules a Python file imports through `odoo.addons.<addon>`."""
    found = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules = [f'{node.module}.{alias.name}' for alias in node.names]
        else:
            continue
        found |= {module.split('.')[2] for module in modules if module.startswith('odoo.addons.') and module.count('.') >= 2}
    return found


def vendor_addon_import_problems(root: Path, vendor_addons: set[str]) -> list[str]:
    """The vendor layer is the top: no Python file under odoo-addons/, tests included, imports a vendor addon."""
    hard = []
    for path in sorted((root / ADDONS_DIR).rglob('*.py')) if vendor_addons else []:
        text = _read(path)
        if '__pycache__' not in path.parts and any(name in text for name in vendor_addons):
            hard += [f'{_rel(path, root)} imports the vendor addon {name}' for name in sorted(imported_addons(text) & vendor_addons)]
    return hard


def product_files(root: Path) -> list[Path]:
    """The non-test sources (JS/TS and CSS) and the package.json files under apps/ and packages/, generated folders left out."""
    found = []
    for base in PRODUCT_SOURCE_ROOTS:
        for path in sorted((root / base).rglob('*')):
            rel = Path(_rel(path, root))
            wanted = path.suffix in PRODUCT_SOURCE_FILES or path.suffix == '.css' or path.name == 'package.json'
            if wanted and path.is_file() and not GENERATED_DIRS & set(rel.parts) and not is_test_path(rel):
                found.append(path)
    return found


def vendor_package_names(root: Path, vendor: dict) -> set[str]:
    """The names of the npm packages whose package.json sits under the vendor root."""
    names = set()
    for path in sorted((root / vendor['root']).rglob('package.json')):
        if 'node_modules' not in path.parts:
            name = json.loads(_read(path)).get('name')
            if name:
                names.add(name)
    return names


def specifier_path(specifier: str, file: Path, root: Path) -> str | None:
    """The path a relative, absolute or alias specifier names (aliases of FILE's app or package); None for a bare one."""
    owner = root.joinpath(*Path(_rel(file, root)).parts[:2])
    if specifier.startswith(('~~/', '@@/')):
        return os.path.normpath(owner / specifier[3:])
    if specifier.startswith(('~/', '@/')):
        return os.path.normpath(owner / 'app' / specifier[2:])
    if specifier.startswith(('.', '/')):
        return os.path.normpath(file.parent / specifier)
    return None


def inside_folder(target: str, folder: str) -> bool:
    return target == folder or target.startswith(folder + os.sep)


def names_vendor_layer(specifier: str, file: Path, root: Path, vendor_dir: str, packages: set[str]) -> bool:
    """SPECIFIER names one of the vendor packages, or a path at or under the vendor root."""
    if any(specifier == name or specifier.startswith(name + '/') for name in packages):
        return True
    target = specifier_path(specifier, file, root)
    return target is not None and inside_folder(target, vendor_dir)


def local_dependency_path(version: str) -> str | None:
    """The folder a dependency value names on disk: a `file:` / `link:` path or a bare local path (`./x`, `/x`, `~/x`);
    None for any other value (a range, an alias, a workspace or git reference)."""
    if version.startswith(('file:', 'link:')):
        return version.partition(':')[2]
    return version if version.startswith(BARE_LOCAL_PATH) else None


def dependency_reaches_vendor_layer(name: str, version: str, file: Path, vendor_dir: str, packages: set[str]) -> bool:
    """A dependency entry names a vendor package, aliases one (`npm:<name>@<range>`) or points into the vendor root
    (a local path resolves against the package.json's folder, `~/` against the home folder)."""
    if name in packages:
        return True
    local = local_dependency_path(version)
    if local is not None:
        return inside_folder(os.path.normpath(file.parent / os.path.expanduser(local)), vendor_dir)
    if version.startswith('npm:'):
        aliased = version.removeprefix('npm:')
        return aliased[:aliased.find('@', 1)] in packages if '@' in aliased[1:] else aliased in packages
    return False


def vendor_layer_candidates(text: str, file: Path) -> list[str]:
    """What a source file reaches: its imports, `require.resolve` and `new URL(..., import.meta.url)` specifiers, and
    every string of a nuxt.config (an `extends` entry is a string). A pattern guard: a path computed at run time
    (`join('..', 'vendor')`) is out of its reach."""
    found = specifiers(text, file) + [m[1] for m in REQUIRE_RESOLVE.findall(text)] + [m[1] for m in IMPORT_META_URL.findall(text)]
    if file.name.startswith('nuxt.config.'):
        found += string_literals(strip_comments(text))
    return found


def json_strings(value: object) -> list[str]:
    """Every string inside a JSON value (the targets of a package.json `imports` map, conditions included)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in json_strings(item)]
    if isinstance(value, list):
        return [s for item in value for s in json_strings(item)]
    return []


def package_manifest(text: str) -> tuple[dict, str]:
    """The package.json object and, when its shape is not a package.json, why (bad JSON, not an object, a dependency
    field that is not an object of version strings)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        return {}, f'is not valid JSON ({error.msg})'
    if not isinstance(data, dict):
        return {}, 'is not a JSON object'
    for field in PACKAGE_DEPENDENCY_FIELDS:
        entries = data.get(field, {})
        if not isinstance(entries, dict) or not all(isinstance(version, str) for version in entries.values()):
            return {}, f'has a {field} field that is not an object of version strings'
    return data, ''


def package_reaches_vendor_layer(data: dict, file: Path, root: Path, vendor_dir: str, packages: set[str]) -> bool:
    """A package.json depends on a vendor package or maps one of its `imports` into the vendor layer."""
    if any(
        dependency_reaches_vendor_layer(name, version, file, vendor_dir, packages)
        for field in PACKAGE_DEPENDENCY_FIELDS for name, version in data.get(field, {}).items()
    ):
        return True
    return any(names_vendor_layer(target, file, root, vendor_dir, packages) for target in json_strings(data.get('imports', {})))


def vendor_layer_problems(text: str, file: Path, root: Path, vendor: dict, packages: set[str]) -> list[str]:
    """The vendor layer is the top: FILE (a source or a package.json) reaches no path under it and none of its packages."""
    rel = _rel(file, root)
    vendor_dir = os.path.normpath(root / vendor['root'])
    if file.name == 'package.json':
        data, malformed = package_manifest(text)
        if malformed:
            return [f'{rel} {malformed}']
        reaches = package_reaches_vendor_layer(data, file, root, vendor_dir, packages)
    else:
        reaches = any(names_vendor_layer(s, file, root, vendor_dir, packages) for s in vendor_layer_candidates(text, file))
    return [f'{rel} imports or extends the vendor layer {vendor["root"]}: nothing outside it may'] if reaches else []


@dataclasses.dataclass
class Stage:
    """One build stage of a Dockerfile and the absolute paths in it that hold vendor layer content."""

    label: str
    vendor: bool
    workdir: str = '/'
    tainted: set[str] = dataclasses.field(default_factory=set)


def dockerfile_instruction(line: str) -> tuple[str, str]:
    word, _, rest = line.partition(' ')
    return word.upper(), rest.strip()


def heredoc_terminators(word: str, arguments: str) -> list[tuple[bool, str]]:
    """The heredocs an instruction opens, in order: (tabs allowed before the terminator, the terminator). Only a whole
    shell word opens one, and a JSON exec form opens none."""
    if word not in HEREDOC_INSTRUCTIONS or leading_flags(arguments)[1].startswith('['):
        return []
    matches = (HEREDOC.fullmatch(shell_word) for shell_word in SHELL_WORD.findall(arguments))
    return [(match[1] == '-', match[3]) for match in matches if match]


def ends_heredoc(raw: str, strip_tabs: bool, terminator: str) -> bool:
    return (raw.lstrip('\t') if strip_tabs else raw) == terminator


def dockerfile_instructions(text: str) -> list[tuple[str, str]]:
    """The (instruction, arguments) of a Dockerfile: continuation lines joined (a continuation left open at the end of
    the file still ends its instruction), comments dropped, heredoc bodies skipped; a ValueError names a heredoc that
    is never closed."""
    found: list[tuple[str, str]] = []
    pending = ''
    heredocs: list[tuple[bool, str]] = []
    for raw in text.splitlines():
        if heredocs:
            if ends_heredoc(raw, *heredocs[0]):
                heredocs.pop(0)
            continue
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.endswith('\\'):
            pending += line[:-1] + ' '
            continue
        found.append(dockerfile_instruction(pending + line))
        pending = ''
        heredocs = heredoc_terminators(*found[-1])
    if pending:
        found.append(dockerfile_instruction(pending))
    if heredocs:
        raise ValueError(f'a heredoc <<{heredocs[0][1]} is never closed')
    return found


def expand_args(text: str, args: dict[str, str]) -> str:
    """TEXT with every `$NAME` / `${NAME}` of an ARG that has a default replaced, and any other reference turned into
    the glob `*`, so a path that still depends on an unknown value is judged as covering whatever it could name."""
    return UNRESOLVED_ARG.sub('*', ARG_REFERENCE.sub(lambda m: args.get(m[1] or m[2], m[0]), text))


def leading_flags(arguments: str) -> tuple[dict[str, list[str]], str]:
    """The `--flag=value` options in front of an instruction's arguments, and the rest."""
    flags: dict[str, list[str]] = {}
    rest = arguments
    while rest.startswith('--'):
        flag, _, rest = rest.partition(' ')
        key, _, value = flag.partition('=')
        flags.setdefault(key, []).append(value)
        rest = rest.strip()
    return flags, rest


def copy_paths(rest: str) -> tuple[list[str], str]:
    """The sources and the destination of a COPY/ADD, shell or JSON form; a ValueError says what is malformed."""
    if rest.startswith('['):
        try:
            paths = json.loads(rest)
        except json.JSONDecodeError as error:
            raise ValueError(f'a COPY/ADD with a malformed JSON form ({error.msg})') from error
        if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
            raise ValueError('a COPY/ADD with a malformed JSON form (not a list of strings)')
    else:
        paths = rest.split()
    if len(paths) < 2:
        raise ValueError('a COPY/ADD with no destination')
    return paths[:-1], paths[-1]


def path_segments(path: str) -> list[str]:
    return [part for part in posixpath.normpath('/' + path).split('/') if part]


def overlaps(pattern: str, path: str) -> bool:
    """PATTERN equals PATH, lies under it or is one of its parents; either side may be a glob (a location in a stage
    holds one when it was built from an unresolved WORKDIR)."""
    return all(
        fnmatch.fnmatchcase(part, glob) or fnmatch.fnmatchcase(glob, part)
        for glob, part in zip(path_segments(pattern), path_segments(path)))


def excludes(patterns: list[str], path: str) -> bool:
    """One of the `--exclude` PATTERNS names PATH or a parent of it (a trailing `**` covers a whole folder)."""
    for pattern in patterns:
        segments = path_segments(pattern)
        while segments and segments[-1] == '**':
            segments.pop()
        if len(segments) <= len(path_segments(path)) and overlaps('/'.join(segments), path):
            return True
    return False


def reaches_into(pattern: str, path: str) -> bool:
    """PATTERN names PATH itself or something under it, not only a parent folder of it."""
    return len(path_segments(pattern)) >= len(path_segments(path)) and overlaps(pattern, path)


def moved_location(source: str, location: str, destination: str) -> str:
    """Where LOCATION, inside the tree SOURCE names, lands once SOURCE is copied to DESTINATION."""
    inner = path_segments(location)[len(path_segments(source)):]
    if GLOB_CHARS.search(source) or not inner:
        return destination
    return posixpath.join(destination, *inner)


def env_values(arguments: str) -> dict[str, str]:
    """The variables an ENV sets: `ENV A=1 B="2 3"` or the legacy `ENV A 1 2`."""
    words = shlex.split(arguments)
    if words and '=' not in words[0]:
        return {words[0]: ' '.join(words[1:])}
    return dict(word.partition('=')[::2] for word in words)


class ImageScan:
    """Follows where the vendor layer's content goes through the stages of one customer Dockerfile."""

    def __init__(self, rel: str, vendor: dict):
        self.rel = rel
        self.vendor_root = vendor['root'].rstrip('/')
        self.stages: list[Stage] = []
        self.args: dict[str, str] = {}
        self.problems: list[str] = []

    def stage(self, reference: str) -> Stage | None:
        """A stage by name or by index (`--from=0`); None for an outside image."""
        for index, stage in enumerate(self.stages):
            if reference.lower() in (stage.label.lower(), str(index)):
                return stage
        return None

    def fail(self, message: str) -> None:
        self.problems.append(f'{self.rel}: stage {self.stages[-1].label} {message}')

    def start(self, arguments: str) -> None:
        _flags, rest = leading_flags(arguments)
        words = rest.split()
        if not words:
            self.problems.append(f'{self.rel}: a FROM names no image')
            words = ['']
        name = words[2] if len(words) > 2 and words[1].lower() == 'as' else f'#{len(self.stages)}'
        base = self.stage(words[0])
        self.stages.append(Stage(name, name.lower().startswith(VENDOR_STAGE_PREFIX)))
        current = self.stages[-1]
        if base is not None:
            current.workdir, current.tainted = base.workdir, set(base.tainted)
            if base.vendor and not current.vendor:
                self.fail(f'is built FROM the vendor stage {base.label}')

    def copy(self, arguments: str) -> None:
        flags, rest = leading_flags(arguments)
        try:
            sources, target = copy_paths(rest)
        except ValueError as error:
            self.problems.append(f'{self.rel}: {error}')
            return
        current = self.stages[-1]
        destination = posixpath.normpath(posixpath.join(current.workdir, target))
        origin = flags.get('--from', [None])[-1]
        if origin is None:
            for source in sources:
                if reaches_into(source, self.vendor_root):
                    self.fail(f'copies {source} from the vendor layer')
                elif overlaps(source, self.vendor_root) and not excludes(flags.get('--exclude', []), self.vendor_root):
                    current.tainted.add(moved_location(source, self.vendor_root, destination))
            return
        donor = self.stage(origin)
        if donor is not None and donor.vendor:
            self.fail(f'copies from the vendor stage {donor.label}')
        elif donor is not None:
            current.tainted |= {
                moved_location(source, location, destination)
                for source in sources for location in donor.tainted if overlaps(source, location)
            }

    def run(self, arguments: str) -> None:
        flags, _rest = leading_flags(arguments)
        for mount in flags.get('--mount', []):
            options = dict(option.partition('=')[::2] for option in mount.split(','))
            source = options.get('source') or options.get('src') or '/'
            if 'from' not in options:
                if ('source' in options or 'src' in options) and reaches_into(source, self.vendor_root):
                    self.fail(f'mounts {source} from the vendor layer')
                continue
            donor = self.stage(options['from'])
            if donor is not None and (donor.vendor or any(overlaps(source, location) for location in donor.tainted)):
                self.fail(f'mounts {source} from the stage {donor.label}, which holds the vendor layer')

    def read(self, word: str, arguments: str) -> None:
        arguments = expand_args(arguments, self.args)
        if word == 'ARG':
            name, has_default, default = arguments.partition('=')
            if has_default:
                self.args[name.strip()] = default.strip().strip('"\'')
        elif word == 'ENV':
            try:
                self.args.update(env_values(arguments))
            except ValueError as error:
                self.problems.append(f'{self.rel}: an ENV whose value does not parse ({error})')
        elif word == 'FROM':
            self.start(arguments)
        elif self.stages and not self.stages[-1].vendor:
            if word == 'WORKDIR':
                self.stages[-1].workdir = posixpath.normpath(posixpath.join(self.stages[-1].workdir, arguments))
            elif word in ('COPY', 'ADD'):
                self.copy(arguments)
            elif word == 'RUN':
                self.run(arguments)

    def finish(self) -> list[str]:
        """The final stage is the customer image: never a vendor stage (vendor images are built with `--target`), never
        holding vendor content."""
        if not self.stages:
            return [*self.problems, f'{self.rel}: has no FROM, so no stage to judge']
        final = self.stages[-1]
        if final.vendor:
            self.problems.append(f'{self.rel}: the final stage {final.label} is a vendor stage; a customer image is never one')
        elif final.tainted:
            self.problems.append(f'{self.rel}: the final stage {final.label} carries the vendor layer at {", ".join(sorted(final.tainted))}')
        return self.problems


def customer_image_problems(text: str, rel: str, vendor: dict) -> list[str]:
    """A customer image lacks the vendor layer: no stage but a `vendor*` one takes it in, and the final stage holds none."""
    try:
        instructions = dockerfile_instructions(text)
    except ValueError as error:
        return [f'{rel}: {error}']
    scan = ImageScan(rel, vendor)
    for word, arguments in instructions:
        scan.read(word, arguments)
    return scan.finish()


def collect(root: Path, layers: dict) -> tuple[Violations, list[str]]:
    ranks, exempt, web_apps = layers['ranks'], layers['exempt'], layers['web_apps']
    commercial, vendor = layers['commercial'], layers['vendor']
    token = app_token(ranks)
    locations, hard = addon_locations(root, vendor)
    addons = sorted(locations)
    hard += [f'unregistered addon {a}: add it to tools/arch_layers.json' for a in unregistered_addons(addons, ranks, exempt)]
    hard += [f'arch_layers.json lists missing addon {a}' for a in sorted(ranks) if a not in addons]
    hard += vendor_rank_problems(locations, ranks, root, vendor)
    vendor_base = vendor_addons_root(root, vendor)
    hard += vendor_addon_import_problems(root, {name for name, path in locations.items() if path.parent == vendor_base})
    closure = depends_closure({a: manifest_depends(_read(locations[a] / '__manifest__.py')) for a in addons})
    v: Violations = {rule: {} for rule in ('R1', 'R2', 'R3', 'R4', 'R5', 'R6', 'R7', 'R8', 'R9', 'R10')}

    for addon in addons:
        if addon not in ranks:
            continue
        addon_dir = locations[addon]
        manifest = ast.literal_eval(_read(addon_dir / '__manifest__.py'))
        depends = list(manifest.get('depends', []))
        if addon == 'liwan_core':
            v['R1'].update(core_depends_violations(depends))
        v['R4'].update(layer_violations(addon, depends, ranks, 'depends on'))
        if ranks[addon] == BRIDGE_RANK and not manifest.get('auto_install'):
            hard.append(f'bridge addon {addon} must set auto_install')
        if ranks[addon] == BRIDGE_RANK:
            hard += bridge_layer_problems(addon, depends, ranks, closure)
        if ranks[addon] == APP_RANK and addon not in BASE_APPLICATIONS:
            registry = addon_dir / 'models' / 'feature_registry.py'
            text = _read(registry) if registry.is_file() else ''
            if not (ENABLED_FEATURE.search(text) and f"'owner': '{addon}'" in text):
                v['R10'][f'{addon} registers no <app>.enabled feature it owns'] = 1
        files = _addon_files(addon_dir, ('.py', '.xml', '.csv'), root)
        if ranks[addon] == BRIDGE_RANK:
            v['R3'].update(bridge_limit_violations(addon, files))
        for path in files:
            text, rel = _read(path), _rel(path, root)
            if ranks[addon] <= FOUNDATION_MAX_RANK and path.name != '__manifest__.py':
                _put(v['R2'], rel, count(token, text))
            if path.suffix != '.py':
                continue
            for key, n in layer_violations(addon, ADDON_IMPORT.findall(text), ranks, 'imports').items():
                v['R3'][key] = v['R3'].get(key, 0) + n
            _put(v['R6'], rel, count(CUSTOMER_KIND, text))
            _put(v['R7'], rel, sudo_calls(text, superuser_id='migrations' not in path.parts))
            if ranks[addon] in (APP_RANK, BRIDGE_RANK) and 'controllers' in path.parts:
                if addon not in BASE_APPLICATIONS and any(
                    isinstance(node, ast.Call) and _decorator_name(node) == 'requires_tenant_access'
                    for node in ast.walk(ast.parse(text))
                ):
                    v['R10'][f'{rel}: lifecycle-only gate belongs to a base application'] = 1
                for name in routes_without_feature(text):
                    v['R10'][f'{rel}:{name} has no requires_feature'] = 1
            if 'migrations' not in path.parts:
                _put(v['R9'], f'sql {rel}', sql_on_odoo_tables(text))
                _put(v['R9'], f'override {rel}', odoo_access_overrides(text))

    web = root / 'apps' / 'web'
    for base in (web / 'app', web / 'server'):
        for path in sorted(base.rglob('*')):
            rel = _rel(path, root)
            if not path.is_file() or path.suffix not in ('.ts', '.vue') or is_test_path(Path(rel)):
                continue
            text = _read(path)
            if not commercial_path_allowed(rel, commercial['allowed']):
                _put(v['R5'], f'commercial import {rel}', commercial_imports(text, rel))
            _put(v['R6'], rel, count(CUSTOMER_KIND, text))
    # R5: only the vendor layer may use the control-plane client, so no product source outside it imports the control plane.
    # The vendor layer is the top: nothing outside it imports or extends it (a hard rule, never baselined).
    packages = vendor_package_names(root, vendor)
    for path in product_files(root):
        rel, text = _rel(path, root), _read(path)
        if path.suffix in PRODUCT_SOURCE_FILES and not rel.startswith(CONTROL_PLANE_SCAN_SKIPPED):
            _put(v['R5'], f'control-plane import {rel}', count(CONTROL_PLANE_IMPORT, text))
        hard += vendor_layer_problems(text, path, root, vendor, packages)
    # Customer images never carry the vendor layer (a hard rule, never baselined).
    for rel in CUSTOMER_DOCKERFILES:
        if (root / rel).is_file():
            hard += customer_image_problems(_read(root / rel), rel, vendor)
    for directory, middleware in commercial['pages'].items():
        folder = web / 'app' / 'pages' / directory
        for path in sorted(folder.rglob('*.vue')) if folder.is_dir() else []:
            rel = _rel(path, root)
            if not is_test_path(Path(rel)) and not page_declares_middleware(_read(path), middleware):
                v['R8'][f'{rel} lacks {middleware} middleware'] = 1
    for app, dirs in web_apps.items():
        folders = [web / 'app' / 'components' / d for d in dirs['components']]
        folders += [web / 'app' / 'pages' / d for d in dirs['pages']]
        folders.append(web / 'app' / 'modules' / app)
        for folder in folders:
            if not folder.is_dir():
                continue
            for path in sorted(folder.rglob('*')):
                rel = _rel(path, root)
                if path.is_file() and path.suffix in ('.ts', '.vue') and not is_test_path(Path(rel)):
                    _put(v['R3'], f'web {rel}', foreign_component_uses(_read(path), app, web_apps, rel))
    # Composables and utils an app declares among its `composables` globs follow the app's boundary too (R3).
    for path in sorted((web / 'app').rglob('*')):
        rel = _rel(path, root)
        if not path.is_file() or path.suffix not in ('.ts', '.vue') or is_test_path(Path(rel)):
            continue
        owner = web_path_owner(SOURCE_EXTENSION.sub('', path.relative_to(web / 'app').as_posix()), web_apps)
        if owner and f'web {rel}' not in v['R3']:
            _put(v['R3'], f'web {rel}', foreign_component_uses(_read(path), owner, web_apps, rel))
    # The foundation shell (layout, shell components and the navigation model) names no application (R3).
    ui = root / 'packages' / 'ui'
    shell_folders = [web / 'app' / 'components' / 'shell', web / 'app' / 'layouts', ui / 'app' / 'components' / 'shell']
    shell_folders += [web / 'app' / 'composables' / 'nav'] + [web / 'app' / 'composables' / name for name in SHELL_COMPOSABLES]
    for folder in shell_folders:
        for path in sorted(folder.rglob('*')) if folder.is_dir() else [folder] if folder.is_file() else []:
            rel = _rel(path, root)
            if path.is_file() and path.suffix in ('.ts', '.vue') and not is_test_path(Path(rel)):
                _put(v['R3'], f'web {rel}', foreign_component_uses(_read(path), '', web_apps, rel))
    # The shared UI layers (packages/ui and packages/commercial-ui) are a hard rule, never baselined: they import nothing
    # from an application (UI1). Tests under them are exempt (is_test_path): they may read application files to prove the
    # layer stays independent.
    for layer in (ui, root / 'packages' / 'commercial-ui'):
        for path in sorted(layer.rglob('*')) if layer.is_dir() else []:
            rel = _rel(path, root)
            if 'node_modules' in path.parts or not path.is_file() or path.suffix not in UI_LAYER_FILES or is_test_path(Path(rel)):
                continue
            if ui_layer_violations(_read(path)):
                hard.append(f'UI1 {rel} imports from an application, an addon, an app alias, the contracts or the control plane')
    # The vendor admin app is its own application with its own boundary, a hard rule never baselined (VA1): it reaches no
    # application, addon, customer contract or Odoo route, and the customer app never imports it.
    for app_dir, is_admin, message in (
        (root / 'apps' / 'vendor-admin', True, 'imports an application, an addon, the customer contracts or the control plane, leaves its folder, or names an Odoo route'),
        (web, False, 'imports the vendor admin app'),
    ):
        for path in sorted(app_dir.rglob('*')) if app_dir.is_dir() else []:
            rel = _rel(path, root)
            if GENERATED_DIRS & set(path.parts) or not path.is_file() or path.suffix not in VENDOR_ADMIN_FILES:
                continue
            if is_admin and is_vendor_admin_test(Path(rel)):
                continue
            text = _read(path)
            if (vendor_admin_violations(text, path, app_dir) if is_admin else vendor_admin_imported(text, path)):
                hard.append(f'VA1 {rel} {message}')
    return v, hard


def main(
    argv: list[str] | None = None,
    root: Path = ROOT,
    layers_file: Path = LAYERS_FILE,
    baseline_file: Path = BASELINE_FILE,
    documented_file: Path | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-baseline', action='store_true', help='record the current violations; refuses any rule total increase')
    parser.add_argument('--base', metavar='REF', help='also ratchet the baseline, arch_layers.json and the documented sudo cases against this git ref')
    args = parser.parse_args(argv)
    documented_file = documented_file or baseline_file.with_name(DOCUMENTED_SUDO_FILE.name)
    documented = documented_counts(json.loads(_read(documented_file))) if documented_file.is_file() else {}
    found, hard = collect(root, json.loads(_read(layers_file)))
    current = without_documented(found, documented)
    exists = baseline_file.is_file()
    baseline = json.loads(_read(baseline_file)) if exists else {}
    # The violations that end up on disk: today's when writing, the file itself when checking.
    written = current if args.write_baseline else baseline
    try:
        ratchet = ratchet_problems(args.base, root, layers_file, baseline_file, written, exists or args.write_baseline, documented_file) if args.base else []
    except UnknownRef as error:
        sys.stderr.write(f'{error}\n')
        return 2
    if args.write_baseline:
        # The first write records today's debt; every later write may only keep or shrink each rule total, and a
        # documented sudo case that no longer matches the code blocks the write just like the check path.
        growth = totals_growth(comparable_totals(current, baseline), rule_totals(baseline), 'existing baseline') if exists else []
        problems = hard + growth + ratchet + documented_problems(documented, found)
        if not problems:
            baseline_file.write_text(
                json.dumps({**current, 'R3': {**current.get('R3', {}), BRIDGE_LIMIT_RECORDED: 0}}, indent=2, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8',
            )
            print(f'wrote {baseline_file.name}')
    else:
        problems = hard + compare(current, baseline) + documented_problems(documented, found) + ratchet
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
