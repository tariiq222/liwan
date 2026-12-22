# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Gate: a test helper must not shadow an attribute of the test base classes.

A test class that defines `run`, `patch`, `session`, `authenticate`, `invoice` ... replaces the
attribute of that name on `unittest.TestCase`, Odoo's `BaseCase`/`TransactionCase`/`HttpCase` or the
shared `LiwanApiCase`/`LiwanPmoCase` fixtures. Python raises nothing: the helper simply wins, the
framework (or a sibling fixture) calls it with other arguments or never reaches the real attribute,
and the tests silently stop doing what they claim. A `run` helper in `liwan_finance` hid
`TestCase.run`, so the tests of that class did not execute while the suite stayed green. This gate
reports every such name by `file:line` so the collision is renamed before it hides a test.

What is scanned: every `*.py` under a `tests/` folder of `odoo-addons/` (and `vendor/odoo-addons/`
when it exists). A class is a test class when one of its bases, or one of the bases of those bases
(followed by simple class name through the scanned tests), ends with `Case`
(`TestCase`, `TransactionCase`, `HttpCase`, `LiwanApiCase`, ...), or is an unscanned `*Common` class (compared
with every owner). A scanned class with no such base is a mixin: its definitions are checked once for every
test class that inherits it, reported at the mixin's own `file:line` with the test classes named.

What a class defines: methods, class-level assignments (also inside `if`/`try`/`with` blocks), nested
classes, and the attributes assigned on the first argument inside any method (`self.x = ...`, `cls.x = ...`).

What it is compared with (the base API):
  a. `dir(unittest.TestCase)` at runtime plus `UNITTEST_VERSION_DEPENDENT` (names that exist only in
     some Python versions, so the result does not depend on the interpreter that runs the gate);
  b. the names of Odoo 19 `odoo.tests.case.TestCase`, `BaseCase`, `TransactionCase`,
     `SingleTransactionCase` and `HttpCase`, frozen below because CI does not have the Odoo source;
  c. the names defined by `LiwanApiCase` (`liwan_api/tests/common.py`) and `LiwanPmoCase`
     (`liwan_pmo/tests/common.py`) and by the classes they inherit, read from the repo by AST, applied
     to a test class that has one of them among its ancestors.

Never reported: dunder names; assigning a data attribute (not a method) of a Liwan helper base, in a
class body or in any method, which is fixture rebinding; `cls.env = cls.env(...)` and
`cls.env = cls.env.with_user/with_context/with_company/sudo(...)` (`cls.env.ref(...)` is not one); `self.opener = Opener(self)` / `cls.opener = Opener(cls)`, Odoo's own
idiom (any other assignment to `opener` reports);
a lifecycle hook (`LIFECYCLE_HOOKS`); a method whose own body uses
`super().<its own name>`, because it extends the base instead of hiding it (a `super()` call to another
method, or inside a nested function, does not count); a class-level assignment of an Odoo
configuration attribute (`CONFIGURATION_ATTRIBUTES`). A `test*` method is reported only when its name is a base name (`def test_tags`).
When in doubt a name is reported.

The frozen lists come from the Odoo source with a one-off AST pass over the four classes in
`odoo/tests/common.py` and `TestCase` in `odoo/tests/case.py`: every method, property, nested class and
class-level assignment, plus every `self.x`/`cls.x` assigned in `setUp`, `setUpClass` and `__init__`.
Refresh them the same way when Odoo moves to a new version.

`tools/test_helper_shadow_baseline.json` records the findings that predate the gate as
`{"<path>": ["name", ...]}` (a name repeated once per class that hides it). It only shrinks: a finding
beyond the baseline fails by `file:line`, and a baseline entry that no longer occurs fails as stale, so
the entry is removed together with the fix. `--write-baseline` refuses to add any (path, name) beyond a non-empty baseline
(swapping one entry for another is a growth too, and `{}` counts as a baseline); only a missing file
makes the first write free.

Usage: `python3 -B tools/test_helper_shadow_gate.py [--list | --json | --write-baseline]`.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE_FILE = Path(__file__).resolve().with_name('test_helper_shadow_baseline.json')
SCAN_DIRS = ('odoo-addons', 'vendor/odoo-addons')

# The shared fixtures: helper file under a scan directory -> classes to read (None: every class).
HELPER_FILES = {
    'liwan_api/tests/common.py': None,
    'liwan_pmo/tests/common.py': ('LiwanPmoCase',),
}
# The helper classes whose names count as base API for the test classes that inherit them, most
# specific last (LiwanPmoCase inherits LiwanApiCase).
HELPER_ROOTS = ('LiwanApiCase', 'LiwanPmoCase')

# Hooks a test class overrides on purpose; defining one as a method is never a collision.
LIFECYCLE_HOOKS = frozenset({'setUp', 'tearDown', 'setUpClass', 'tearDownClass', 'setUpTestData'})
# Attributes Odoo reads as per-class configuration (BaseCase, TransactionCase, HttpCase). Setting one at
# class level is the documented way to use it, so that is not a collision. Assigning one in setUp, or
# defining a method of the same name, is still reported.
CONFIGURATION_ATTRIBUTES = frozenset({
    'allow_inherited_tests_method',  # lets a subclass re-run the inherited test methods
    'test_tags',                     # tags that select the test (at_install, post_install, ...)
    'longMessage',                   # unittest: verbose assertion messages
    'maxDiff',                       # unittest: diff length of a failed assertion
    '_logger',                       # HttpCase: the logger of the class
    'registry_test_mode',            # HttpCase: run requests in registry test mode
    'browser_size',                  # HttpCase: the headless browser viewport
    'touch_enabled',                 # HttpCase: emulate a touch device
    'freeze_time',                   # TransactionCase: freezer started for the class
    'test_cursor_lock_timeout',      # BaseCase: seconds a test cursor waits for a lock
})

# Frozen from Odoo 19 (see the module docstring).
UNITTEST_VERSION_DEPENDENT = (
    '_addDuration', '_addSkip', '_assertNotWarns', '_classSetupFailed', '_class_cleanups', '_deprecate',
    '_feedErrorsToResult', '_tail_type_check', 'assertAlmostEquals', 'assertDictContainsSubset',
    'assertEndsWith', 'assertEquals', 'assertHasAttr', 'assertIsSubclass', 'assertNoLogs',
    'assertNotAlmostEquals', 'assertNotEndsWith', 'assertNotEquals', 'assertNotHasAttr',
    'assertNotIsSubclass', 'assertNotRegexpMatches', 'assertNotStartsWith', 'assertRaisesRegexp',
    'assertRegexpMatches', 'assertStartsWith', 'assert_', 'enterClassContext', 'enterContext', 'failIf',
    'failIfAlmostEqual', 'failIfEqual', 'failUnless', 'failUnlessAlmostEqual', 'failUnlessEqual',
    'failUnlessRaises',
)

ODOO_TEST_CASE_NAMES = (
    '_addError', '_callCleanup', '_callSetUp', '_callTearDown', '_callTestMethod', '_class_cleanups',
    '_cleanups', '_get_canonical_tags_params', '_make_canonical_tag', '_moduleSetUpFailed', '_outcome',
    '_subtest', '_testMethodName', '_type_equality_funcs', 'addClassCleanup', 'addCleanup', 'canonical_tag',
    'doClassCleanups', 'doCleanups', 'get_canonical_tag', 'get_log_metadata', 'run', 'shortDescription',
    'subTest',
)

BASE_CASE_NAMES = (
    '_assertRaises', '_assertXMLEqual', '_patchExecute', '_python_version', '_registry_patched',
    '_registry_readonly_enabled', '_registry_test_mode_patches', '_request_handler',
    'assertCanOpenTestCursor', 'assertHTMLEqual', 'assertItemsEqual', 'assertQueries',
    'assertQueriesContain', 'assertQueryCount', 'assertRaises', 'assertRecordValues', 'assertTreesEqual',
    'assertXMLEqual', 'browse_ref', 'classPatch', 'cr', 'cursor', 'debug_mode', 'enterClassContext',
    'enterContext', 'env', 'get_method_additional_tags', 'http_request_allow_all', 'http_request_key',
    'longMessage', 'patch', 'profile', 'ref', 'registry', 'registry_enter_test_mode',
    'registry_enter_test_mode_cls', 'registry_leave_test_mode', 'setUp', 'setUpClass',
    'set_registry_readonly_mode', 'startClassPatcher', 'startPatcher', 'test_cursor_lock_timeout',
    'test_tags', 'uid', 'warm', 'with_user',
)

TRANSACTION_CASE_NAMES = (
    '_crypt_context_patcher', '_gc_filestore', '_signal_changes_patcher', 'allow_pdf_render',
    'close_patcher', 'commit_patcher', 'cr', 'enter_registry_test_mode', 'env', 'freeze_time',
    'muted_registry_logger', 'registry', 'registry_cache_sequences', 'registry_start_invalidated',
    'registry_start_sequence', 'rollback_patcher', 'setUp', 'setUpClass',
)

SINGLE_TRANSACTION_CASE_NAMES = (
    'cr', 'env', 'registry', 'setUp', 'setUpClass',
)

HTTP_CASE_NAMES = (
    '_logger', '_wait_remaining_requests', 'allow_pdf_render', 'allow_requests', 'assertURLEqual',
    'authenticate', 'base_url', 'browser', 'browser_js', 'browser_size', 'build_rpc_payload',
    'enter_registry_test_mode', 'fetch_proxy', 'get_method_additional_tags', 'http_key_sequence',
    'http_port', 'logout', 'make_fetch_proxy_response', 'make_jsonrpc_request', 'opener',
    'parse_http_location', 'profile', 'registry_test_mode', 'session', 'setUp', 'setUpClass', 'start_tour',
    'touch_enabled', 'url_open', 'xmlrpc_common', 'xmlrpc_db', 'xmlrpc_object', 'xmlrpc_url',
)
# (owner, names) from the most specific framework class to the most general one; the first owner that
# has the name is the one the message names.
FRAMEWORK_OWNERS = (
    ('HttpCase', HTTP_CASE_NAMES),
    ('TransactionCase', TRANSACTION_CASE_NAMES),
    ('SingleTransactionCase', SINGLE_TRANSACTION_CASE_NAMES),
    ('BaseCase', BASE_CASE_NAMES),
    ('odoo.tests.case.TestCase', ODOO_TEST_CASE_NAMES),
)

# Which framework owners apply to a class, by the framework root among its ancestors. A class whose
# ancestry reaches no root listed here is compared with all of them (when in doubt, report).
_ODOO_BASE = ('BaseCase', 'odoo.tests.case.TestCase', 'unittest.TestCase')
FRAMEWORK_CHAINS = {
    'HttpCase': ('HttpCase', 'TransactionCase', *_ODOO_BASE),
    'TransactionCase': ('TransactionCase', *_ODOO_BASE),
    'SingleTransactionCase': ('SingleTransactionCase', *_ODOO_BASE),
    'BaseCase': _ODOO_BASE,
    'TestCase': ('odoo.tests.case.TestCase', 'unittest.TestCase'),
}


def _is_dunder(name: str) -> bool:
    return name.startswith('__') and name.endswith('__')


def framework_api(reached: set[str] | None = None) -> list[tuple[str, frozenset[str]]]:
    """(owner, names) of the framework base classes that a class with these ancestors inherits, most specific first."""
    unittest_names = {n for n in dir(unittest.TestCase) if not _is_dunder(n)} | set(UNITTEST_VERSION_DEPENDENT)
    owners = [(owner, frozenset(names)) for owner, names in FRAMEWORK_OWNERS] + [('unittest.TestCase', frozenset(unittest_names))]
    roots = [name for name in FRAMEWORK_CHAINS if name in (reached or ())]
    if not roots:
        return owners
    applicable = {owner for root in roots for owner in FRAMEWORK_CHAINS[root]}
    return [(owner, names) for owner, names in owners if owner in applicable]


class Definition:
    """One name a class defines. `kind`: method, class, attribute (class level) or instance (`self.x`/`cls.x` in a method)."""

    __slots__ = ('name', 'line', 'kind', 'calls_super', 'idiom')

    def __init__(self, name: str, line: int, kind: str, calls_super: bool = False, idiom: bool = False) -> None:
        self.name, self.line, self.kind, self.calls_super, self.idiom = name, line, kind, calls_super, idiom


class ClassInfo:
    __slots__ = ('path', 'name', 'line', 'bases', 'definitions')

    def __init__(self, path: str, name: str, line: int, bases: tuple[str, ...], definitions: list[Definition]) -> None:
        self.path, self.name, self.line, self.bases, self.definitions = path, name, line, bases, definitions


def _base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _target_names(node: ast.expr):
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for item in node.elts:
            yield from _target_names(item)
    elif isinstance(node, ast.Starred):
        yield from _target_names(node.value)


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(function: ast.AST):
    """Every node of the function's own body: nested defs, lambdas and classes are not entered."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, _SCOPES):
            stack.extend(ast.iter_child_nodes(node))


def _calls_super(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True when the function's own body uses `super().<its own name>` / `super(...).<its own name>`.

    Calling another method through `super()` (`def run(self): super().assertTrue(1)`) does not extend the
    base `run`, so it does not count; neither does a `super()` call inside a nested function or lambda.
    """
    for node in _own_nodes(function):
        if (
            isinstance(node, ast.Attribute) and node.attr == function.name
            and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and node.value.func.id == 'super'
        ):
            return True
    return False


ENV_METHODS = frozenset({'with_user', 'with_context', 'with_company', 'sudo'})


def _is_owner_env(node: ast.AST, owner: str) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == 'env' and isinstance(node.value, ast.Name) and node.value.id == owner


def _rebinds_env(value: ast.AST | None, owner: str) -> bool:
    """True for `owner.env(...)` and for `owner.env.with_user/with_context/with_company/sudo(...)` (chains allowed).

    `cls.env.ref(...)` or `cls.env['model']` is a record, not an environment, so it is not a rebinding.
    """
    node = value
    while isinstance(node, ast.Call):
        func = node.func
        if _is_owner_env(func, owner):
            return True
        if not (isinstance(func, ast.Attribute) and func.attr in ENV_METHODS):
            return False
        node = func.value
        if _is_owner_env(node, owner):
            return True
    return False


def _is_opener_idiom(value: ast.AST | None, owner: str) -> bool:
    """True for `Opener(<owner>)`, the session object Odoo's `HttpCase.authenticate` binds to `self.opener`."""
    return (
        isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == 'Opener'
        and len(value.args) == 1 and not value.keywords and isinstance(value.args[0], ast.Name) and value.args[0].id == owner
    )


def _assigned_attributes(node: ast.AST, owner: str):
    """(name, line, idiom) of every `<owner>.name` an assignment statement binds."""
    value = None
    if isinstance(node, ast.Assign):
        stack, value = list(node.targets), node.value
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        stack, value = [node.target], node.value
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        stack = [item.optional_vars for item in node.items if item.optional_vars is not None]
    elif isinstance(node, (ast.For, ast.AsyncFor)):
        stack = [node.target]
    else:
        return
    while stack:
        target = stack.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            stack.extend(target.elts)
        elif isinstance(target, ast.Starred):
            stack.append(target.value)
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == owner:
            idiom = (target.attr == 'env' and _rebinds_env(value, owner)) or (target.attr == 'opener' and _is_opener_idiom(value, owner))
            yield target.attr, target.lineno, idiom


def class_definitions(body: list[ast.stmt]) -> list[Definition]:
    found: list[Definition] = []

    def visit(statements: list[ast.stmt]) -> None:
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append(Definition(node.name, node.lineno, 'method', _calls_super(node)))
                if node.args.posonlyargs + node.args.args and not any(isinstance(d, ast.Name) and d.id == 'staticmethod' for d in node.decorator_list):
                    # Any method may bind `self.x` / `cls.x`, not only the setUp hooks.
                    owner = (node.args.posonlyargs + node.args.args)[0].arg
                    for child in ast.walk(node):
                        found.extend(Definition(name, line, 'instance', idiom=idiom) for name, line, idiom in _assigned_attributes(child, owner))
            elif isinstance(node, ast.ClassDef):
                found.append(Definition(node.name, node.lineno, 'class'))
            elif isinstance(node, ast.Assign):
                found.extend(Definition(n, node.lineno, 'attribute') for t in node.targets for n in _target_names(t))
            elif isinstance(node, ast.AnnAssign):
                if node.value is not None:
                    found.extend(Definition(n, node.lineno, 'attribute') for n in _target_names(node.target))
            else:
                # if / try / with / for / while at class level: what they define counts too.
                if isinstance(node, (ast.For, ast.AsyncFor)):
                    found.extend(Definition(n, node.lineno, 'attribute') for n in _target_names(node.target))
                for item in getattr(node, 'items', None) or []:
                    if item.optional_vars is not None:
                        found.extend(Definition(n, node.lineno, 'attribute') for n in _target_names(item.optional_vars))
                for field in ('body', 'orelse', 'finalbody'):
                    visit(getattr(node, field, None) or [])
                for handler in getattr(node, 'handlers', None) or []:
                    visit(handler.body)

    visit(body)
    return found


def parse_file(path: Path, rel: str) -> list[ClassInfo]:
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=rel)
    return [
        ClassInfo(rel, node.name, node.lineno, tuple(n for n in map(_base_name, node.bases) if n), class_definitions(node.body))
        for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    ]


def test_files(root: Path):
    """(path relative to root, absolute path, scan dir) of every `.py` under a `tests/` folder of an addon."""
    for scan in SCAN_DIRS:
        base = root / scan
        if not base.is_dir():
            continue
        for directory, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d != '__pycache__')
            for name in sorted(files):
                path = Path(directory) / name
                if name.endswith('.py') and 'tests' in path.relative_to(base).parts[1:-1]:
                    yield path.relative_to(root).as_posix(), path, scan


def ancestors(info: ClassInfo, index: dict[str, list[ClassInfo]]) -> set[str]:
    """Simple names of every base of `info`, followed through the scanned classes."""
    seen: set[str] = set()
    stack = list(info.bases)
    while stack:
        name = stack.pop()
        if name not in seen:
            seen.add(name)
            for parent in index.get(name, ()):
                stack.extend(parent.bases)
    return seen


def helper_api(root: Path) -> dict[str, tuple[frozenset[str], frozenset[str]]]:
    """(names, data names) each helper root defines, together with those of the helper classes it inherits.

    A data name is bound only by assignment (`employee = ...`, `cls.employee = ...`), never by a `def` or a
    nested class: a subclass may rebind it, because the base meant it as a fixture to replace.
    """
    classes: dict[str, ClassInfo] = {}
    for scan in SCAN_DIRS:
        for relative, only in HELPER_FILES.items():
            path = root / scan / relative
            if path.is_file():
                for info in parse_file(path, path.relative_to(root).as_posix()):
                    if only is None or info.name in only:
                        classes.setdefault(info.name, info)
    api: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
    for name in HELPER_ROOTS:
        names: set[str] = set()
        callable_names: set[str] = set()
        stack, seen = [name], set()
        while stack:
            current = stack.pop()
            info = classes.get(current)
            if info is not None and current not in seen:
                seen.add(current)
                names.update(d.name for d in info.definitions if not _is_dunder(d.name))
                callable_names.update(d.name for d in info.definitions if d.kind in ('method', 'class'))
                # Another helper root contributes its own names through the ancestry of the test class.
                stack.extend(b for b in info.bases if b not in HELPER_ROOTS)
        if names:
            api[name] = (frozenset(names), frozenset(names - callable_names))
    return api


def class_findings(info: ClassInfo, owners: list[tuple[str, frozenset[str]]], rebindable: dict[str, frozenset[str]] | None = None) -> list[dict]:
    """One finding per name the class hides, at the first line that defines it.

    Two rebindings are intentional and never reported: assigning a data name of a Liwan helper base
    (`rebindable`: owner -> data names; only an assignment, a `def` of that name still reports), and
    `cls.env = cls.env(...)` / `self.env = self.env(...)`, the Odoo idiom to change the context or user, and
    `self.opener = Opener(self)`, the one Odoo's own `HttpCase.authenticate` uses.
    """
    reported: dict[str, dict] = {}
    for definition in sorted(info.definitions, key=lambda d: d.line):
        name = definition.name
        if name in reported or _is_dunder(name):
            continue
        if definition.kind == 'method' and (name in LIFECYCLE_HOOKS or definition.calls_super):
            continue
        if definition.kind == 'attribute' and name in CONFIGURATION_ATTRIBUTES:
            continue
        if definition.idiom:
            continue
        owner = next((owner for owner, names in owners if name in names), None)
        if owner and definition.kind in ('attribute', 'instance') and name in (rebindable or {}).get(owner, ()):
            continue
        if owner:
            reported[name] = {'path': info.path, 'line': definition.line, 'class': info.name, 'name': name, 'shadows': f'{owner}.{name}'}
    return list(reported.values())


def is_test_class(info: ClassInfo, index: dict[str, list[ClassInfo]]) -> bool:
    """A base ending in `Case`, or an unscanned base ending in `Common` (a shared fixture module), makes a test class."""
    return any(name.endswith('Case') or (name.endswith('Common') and name not in index) for name in ancestors(info, index))


def mixins_of(info: ClassInfo, index: dict[str, list[ClassInfo]], tests: set[int]) -> list[ClassInfo]:
    """The scanned bases of `info` that are not test classes themselves, and their own such bases.

    A test class that is a base is checked on its own, so the search does not pass through it.
    """
    found: list[ClassInfo] = []
    stack, seen = list(info.bases), set()
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        for parent in index.get(name, ()):
            if id(parent) not in tests:
                found.append(parent)
                stack.extend(parent.bases)
    return found


def collect(root: Path = ROOT) -> list[dict]:
    """Every shadowing finding under `root`, ordered by path and line.

    A mixin (a scanned class with no test base) is checked once for every test class that inherits it, and
    reported at the mixin's own line with the test classes named in `mixin_of`.
    """
    classes: list[ClassInfo] = []
    for relative, path, _scan in test_files(root):
        classes.extend(parse_file(path, relative))
    index: dict[str, list[ClassInfo]] = {}
    for info in classes:
        index.setdefault(info.name, []).append(info)
    tests = {id(info) for info in classes if is_test_class(info, index)}
    helpers = helper_api(root)
    findings: list[dict] = []
    mixin_findings: dict[tuple[str, int, str], dict] = {}
    used: set[int] = set()
    for info in classes:
        if id(info) not in tests:
            continue
        reached = ancestors(info, index)
        # The most specific helper first: LiwanPmoCase before LiwanApiCase.
        roots = [name for name in reversed(HELPER_ROOTS) if name in reached and name in helpers]
        # An unscanned `*Common` base hides what the class inherits, so it is compared with every owner.
        unresolved = any(name.endswith('Common') and name not in index for name in reached)
        owners = [(name, helpers[name][0]) for name in roots] + framework_api(None if unresolved else reached)
        rebindable = {name: helpers[name][1] for name in roots}
        findings.extend(class_findings(info, owners, rebindable))
        for mixin in mixins_of(info, index, tests):
            used.add(id(mixin))
            for finding in class_findings(mixin, owners, rebindable):
                kept = mixin_findings.setdefault((finding['path'], finding['line'], finding['name']), {**finding, 'mixin_of': []})
                if info.name not in kept['mixin_of']:
                    kept['mixin_of'].append(info.name)
    findings.extend(mixin_findings.values())
    # A class with test methods or lifecycle hooks that no scanned test class inherits is built at runtime
    # (`type(name, bases, ns)`), so its real bases are unknown: it is compared with every owner.
    for info in classes:
        if id(info) not in tests and id(info) not in used and any(
            d.kind == 'method' and (d.name.startswith('test') or d.name in LIFECYCLE_HOOKS) for d in info.definitions
        ):
            findings.extend(class_findings(info, framework_api(None)))
    return sorted(findings, key=lambda f: (f['path'], f['line'], f['name']))


def format_finding(finding: dict) -> str:
    mixin = f" (mixin of {', '.join(finding['mixin_of'])})" if finding.get('mixin_of') else ''
    return f"{finding['path']}:{finding['line']}: class {finding['class']}{mixin} defines '{finding['name']}' which shadows {finding['shadows']}"


def counts(findings: list[dict]) -> dict[str, Counter]:
    result: dict[str, Counter] = {}
    for finding in findings:
        result.setdefault(finding['path'], Counter())[finding['name']] += 1
    return result


def load_baseline(baseline_file: Path) -> dict[str, Counter]:
    if not baseline_file.is_file():
        return {}
    data = json.loads(baseline_file.read_text(encoding='utf-8'))
    return {path: Counter(names) for path, names in data.items()}


def compare(findings: list[dict], baseline: dict[str, Counter]) -> tuple[list[dict], list[tuple[str, str]]]:
    """(findings beyond the baseline, baseline entries that no longer occur)."""
    current = counts(findings)
    new: list[dict] = []
    for path, names in current.items():
        extra = names - baseline.get(path, Counter())
        for name, number in extra.items():
            # The allowance holds counts, not lines: report the last sites of the name in the file.
            sites = [f for f in findings if f['path'] == path and f['name'] == name]
            new.extend(sites[-number:])
    stale = [
        (path, name)
        for path, names in sorted(baseline.items())
        for name, number in sorted((names - current.get(path, Counter())).items())
        for _ in range(number)
    ]
    return sorted(new, key=lambda f: (f['path'], f['line'], f['name'])), stale


def write_baseline(findings: list[dict], baseline_file: Path) -> list[str]:
    """Write the current findings as the baseline; returns the problems that refuse it.

    Only a missing file makes the first write free. Once the file exists, even as `{}`, no (path, name)
    count may exceed the existing one: a swap of one entry for another is a growth too.
    """
    existing = load_baseline(baseline_file)
    current = counts(findings)
    grown = [
        f'{path}: {name} x{number}'
        for path, names in sorted(current.items())
        for name, number in sorted((names - existing.get(path, Counter())).items())
    ] if baseline_file.is_file() else []
    if grown:
        return ['refusing to write: findings beyond the existing baseline, fix them instead: ' + '; '.join(grown)]
    payload = {path: sorted(names.elements()) for path, names in sorted(current.items())}
    baseline_file.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')
    return []


def main(argv: list[str] | None = None, root: Path = ROOT, baseline_file: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--json', action='store_true', help='print the result as a JSON list of objects')
    parser.add_argument('--list', action='store_true', help='print every finding, ignoring the baseline')
    parser.add_argument('--write-baseline', action='store_true', help='record the current findings; refuses any (path, name) beyond a non-empty baseline')
    args = parser.parse_args(argv)
    baseline_file = baseline_file or BASELINE_FILE
    findings = collect(root)
    if args.write_baseline:
        problems = write_baseline(findings, baseline_file)
        for problem in problems:
            print(problem, file=sys.stderr)
        if not problems:
            print(f'wrote {baseline_file.name}: {len(findings)} findings')
        return 1 if problems else 0
    if args.list:
        if args.json:
            print(json.dumps([{**f, 'kind': 'shadow'} for f in findings], ensure_ascii=False, indent=2))
        else:
            for finding in findings:
                print(format_finding(finding))
        return 0
    new, stale = compare(findings, load_baseline(baseline_file))
    if args.json:
        print(json.dumps(
            [{**f, 'kind': 'shadow'} for f in new] + [{'kind': 'stale', 'path': p, 'name': n} for p, n in stale],
            ensure_ascii=False, indent=2,
        ))
    else:
        for finding in new:
            print(format_finding(finding), file=sys.stderr)
        for path, name in stale:
            print(f"{path}: baseline entry '{name}' no longer occurs: stale, remove it (--write-baseline)", file=sys.stderr)
    return 1 if new or stale else 0


if __name__ == '__main__':
    raise SystemExit(main())
