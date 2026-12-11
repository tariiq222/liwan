# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""R9 gate: the stock Odoo signatures behind our private-method overrides, pinned to the Odoo commit.

A LiwanOS class that extends a stock model (`_inherit` of a stock model and no `_name` of its own, or a `_name` that is
also in `_inherit`) and defines a private method (leading single underscore) overrides the stock method of that name.
Those overrides sit on the authentication and access path (`_check_credentials`, `_search`, `_check_access`, ...), and
nothing noticed when a stock signature or body changed under them. `tools/odoo_override_signatures.json` records, for
every such override, the stock definition it overrides at the Odoo commit pinned in `deploy/odoo/ODOO_COMMIT`;
`tools/test_odoo_override_signatures.py` compares the record with the checkout and the tree.

Usage (run from the repository root; ODOO_ROOT names the Odoo checkout, as for `tools/odoo_test.py`):
    python3 -B tools/odoo_override_signatures.py            check the record, list the incompatible overrides
    python3 -B tools/odoo_override_signatures.py --write    refresh the record; the diff is the review

How the stock definition is resolved
- The stock modules are the ones a release installs, not the `depends` of one addon: the closure of the release
  modules (`tools/catalog_check.py --release-modules`) over `depends` (through stock manifests; OCA manifests are not
  available to the tool, so an OCA module's own dependencies are not followed), then every stock module with
  `auto_install` to a fixed point. Only addons of that closure are scanned: the release modules and the vendored
  `base_tier_validation`, which `liwan_approval_service` depends on. An override in another addon of `odoo-addons`
  (`liwan_registry_probe`, `liwan_shared_dbselect`) is printed as outside the release set and not recorded. One with
  `auto_install: True` joins when all its `depends` are installed, one with a list when all the listed modules are
  (Odoo's `must_install`); a module that lists `countries` joins only for a country in COMPANY_COUNTRIES (Saudi
  Arabia), and an `installable: False` module never. The module joins with its own dependencies. This is how
  `auth_totp`, `auth_passkey` and `sale_project` reach the record.
- A model is stock when a class of those modules defines it. The definitions recorded for one override are every
  `def <method>` in the stock classes of that model, in the classes they inherit from through their `_inherit` lists
  (mixins such as `mail.thread`), in the stock extensions of the `base` model (`_inherit = 'base'`, which every model
  inherits) and in `BaseModel` (`odoo/orm/models.py`). When several stock modules define it, each of them is recorded.
  `TransientModel` is not followed. A private method with no stock definition is not an override (it is a helper of
  ours on a stock model); the tool counts those as unresolved (`--unresolved` lists them) and does not record them. A
  class with private methods that extends a model neither the stock modules nor our addons define (an OCA model) is
  counted and listed the same way, since the tool cannot resolve it.
- Per stock definition: the module, file, line, class, decorators, parameters (`name ~ source` is a default and its source, `*`, `/`,
  `*args`, `**kwargs` as written) and a hash of the body. The hash is SHA-256 (first 16 hex digits) of a canonical
  dump of the body's syntax tree without its docstring; comments, whitespace, line breaks, quote style and the
  parameter list do not change it, any other change to the statements does. The dump does not depend on the Python
  version that parses the file.
- The recorded `line` of an override is informational and is not compared, so an unrelated edit above it needs no
  refresh; an override is identified by its file, class and method.

An override whose own parameters cannot accept every call the stock signature accepts is listed as incompatible. The
check does not fail on them; they are findings for follow-up.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import catalog_check
from arch_policy import (
    _addon_files,
    _class_strings,
    _read,
    _rel,
    depends_closure,
)

ROOT = Path(__file__).resolve().parent.parent
RECORD_FILE = Path(__file__).resolve().with_name('odoo_override_signatures.json')
PIN_FILE = Path('deploy/odoo/ODOO_COMMIT')
ODOO_ROOT_VARIABLE = 'ODOO_ROOT'
DEFAULT_ODOO_ROOT = '/Users/tariq/code/odoo'
STOCK_MODULE_DIRS = ('odoo/addons', 'addons')
BASE_MODEL_FILE = 'odoo/orm/models.py'
BASE_MODEL_CLASS = 'BaseModel'
BASE_MODEL_MODULE = 'odoo.orm'
BASE_MODULE = 'base'
# Odoo 19 uses syntax that older interpreters reject, so its sources cannot be read below this version.
MIN_PYTHON = (3, 10)
# The country codes of the companies of a tenant: a stock module that lists `countries` is auto-installed only for these.
COMPANY_COUNTRIES = frozenset({'sa'})
HASH_LENGTH = 16
REFRESH_COMMAND = 'python3 -B tools/odoo_override_signatures.py --write'


class OdooSourceError(RuntimeError):
    """The Odoo checkout cannot be read as the pinned source."""


@dataclass
class StockClass:
    module: str
    file: str
    name: str
    model: str
    parents: list[str]
    methods: dict[str, ast.AST]


@dataclass
class Scan:
    record: dict
    incompatible: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    foreign: list[str] = field(default_factory=list)
    outside_release: list[str] = field(default_factory=list)


def pinned_commit(root: Path = ROOT) -> str:
    return _read(root / PIN_FILE).strip()


def checkout_commit(odoo_root: Path) -> str:
    result = subprocess.run(['git', '-C', str(odoo_root), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise OdooSourceError(f'cannot read the Odoo commit in {odoo_root}: {result.stderr.strip()}')
    return result.stdout.strip()


def default_odoo_root() -> Path:
    return Path(os.environ.get(ODOO_ROOT_VARIABLE, DEFAULT_ODOO_ROOT))


def checkout_problem(odoo_root: Path, root: Path = ROOT) -> str | None:
    """Why `odoo_root` cannot serve as the pinned Odoo source, or None when it can."""
    if sys.version_info < MIN_PYTHON:
        return f'Odoo 19 sources need Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer to be read, this is {sys.version_info[0]}.{sys.version_info[1]}'
    if not (odoo_root / 'odoo').is_dir():
        return f'{ODOO_ROOT_VARIABLE}={odoo_root} is not an Odoo source checkout'
    try:
        head = checkout_commit(odoo_root)
    except OdooSourceError as error:
        return str(error)
    pin = pinned_commit(root)
    if head != pin:
        return f'the Odoo checkout {odoo_root} is at {head}, not at the pinned commit {pin} (deploy/odoo/ODOO_COMMIT)'
    return checkout_changes(odoo_root)


def git_status(odoo_root: Path, *arguments: str) -> list[str]:
    result = subprocess.run(['git', '-C', str(odoo_root), 'status', '--porcelain', *arguments], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise OdooSourceError(f'cannot read the state of the Odoo checkout {odoo_root}: {result.stderr.strip()}')
    return result.stdout.splitlines()


def checkout_changes(odoo_root: Path) -> str | None:
    """Why the files the tool reads are not the pinned commit's: a changed tracked file or a Python file git does not track."""
    try:
        if git_status(odoo_root, '--untracked-files=no'):
            return f'the Odoo checkout {odoo_root} has uncommitted changes to tracked files, so its sources are not the pinned commit'
        stray = [line[3:] for line in git_status(odoo_root, '--untracked-files=all', '--', *STOCK_MODULE_DIRS) if line.startswith('?? ') and line.endswith('.py')]
    except OdooSourceError as error:
        return str(error)
    if stray:
        return f'the Odoo checkout {odoo_root} has untracked Python files that the tool would read, such as {stray[0]}'
    return None


def canonical(node: object) -> str:
    """A text that equals another one exactly when the two syntax trees do, for any Python version that parses them."""
    if isinstance(node, ast.AST):
        parts = []
        for name in node._fields:
            value = getattr(node, name, None)
            if value is None or (isinstance(value, list) and not value):
                continue
            parts.append(f'{name}={canonical(value)}')
        return f'{type(node).__name__}({",".join(parts)})'
    if isinstance(node, list):
        return '[' + ','.join(canonical(item) for item in node) + ']'
    return repr(node)


def body_hash(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    return hashlib.sha256(canonical(body).encode('utf-8')).hexdigest()[:HASH_LENGTH]


def parameters(args: ast.arguments) -> list[str]:
    """The parameter list as written, a default as `name ~ source`: ['self', 'domain', 'limit ~ None', '*', 'flag', '**kwargs'].

    The marker is not `=` so that a default such as `access_token` does not read as an assignment to the secret guard.
    """
    found = []
    positional = args.posonlyargs + args.args
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for index, (arg, default) in enumerate(zip(positional, defaults)):
        found.append(parameter(arg, default))
        if args.posonlyargs and index == len(args.posonlyargs) - 1:
            found.append('/')
    if args.vararg:
        found.append('*' + args.vararg.arg)
    elif args.kwonlyargs:
        found.append('*')
    found += [parameter(arg, default) for arg, default in zip(args.kwonlyargs, args.kw_defaults)]
    if args.kwarg:
        found.append('**' + args.kwarg.arg)
    return found


def parameter(arg: ast.arg, default: ast.expr | None) -> str:
    return arg.arg if default is None else f'{arg.arg} ~ {ast.unparse(default)}'


def class_model(node: ast.ClassDef) -> tuple[str | None, list[str], bool]:
    """(model, parents, extends): the model a class contributes to, the models it inherits from, whether it extends one.

    A class without `_name` extends the first `_inherit` entry; a `_name` that is also in `_inherit` extends that
    model; any other `_name` is a new model (it inherits from every `_inherit` entry).
    """
    names, inherit = _class_strings(node, '_name'), _class_strings(node, '_inherit')
    if names:
        model = names[0]
        return model, [name for name in inherit if name != model], model in inherit
    if inherit:
        return inherit[0], inherit[1:], True
    return None, [], False


def is_private(name: str) -> bool:
    return name.startswith('_') and not name.startswith('__')


def private_methods(node: ast.ClassDef) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {stmt.name: stmt for stmt in node.body if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and is_private(stmt.name)}


def parse(path: Path, root: Path) -> ast.Module:
    try:
        return ast.parse(_read(path))
    except SyntaxError as error:
        raise OdooSourceError(f'cannot parse {_rel(path, root)}: {error.msg} (line {error.lineno}); Odoo 19 needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer') from error


class StockSource:
    """The Odoo checkout: its module manifests, and the model classes of a module parsed on first use."""

    def __init__(self, odoo_root: Path) -> None:
        self.root = odoo_root
        self.dirs = {
            manifest.parent.name: manifest.parent
            for base in STOCK_MODULE_DIRS for manifest in sorted((odoo_root / base).glob('*/__manifest__.py'))
        }
        self.manifests = {module: ast.literal_eval(_read(path / '__manifest__.py')) for module, path in self.dirs.items()}
        self.depends = {module: list(manifest.get('depends', [])) for module, manifest in self.manifests.items()}
        self._classes: dict[str, list[StockClass]] = {}
        self._base_model: StockClass | None = None

    def classes(self, module: str) -> list[StockClass]:
        if module not in self._classes:
            found = []
            for path in _addon_files(self.dirs[module], ('.py',), self.root):
                if 'migrations' in path.parts:
                    continue
                for node in ast.walk(parse(path, self.root)):
                    if isinstance(node, ast.ClassDef):
                        model, parents, _ = class_model(node)
                        if model:
                            found.append(StockClass(module, _rel(path, self.root), node.name, model, parents, private_methods(node)))
            self._classes[module] = found
        return self._classes[module]

    def base_model(self) -> StockClass:
        if self._base_model is None:
            path = self.root / BASE_MODEL_FILE
            for node in parse(path, self.root).body:
                if isinstance(node, ast.ClassDef) and node.name == BASE_MODEL_CLASS:
                    self._base_model = StockClass(BASE_MODEL_MODULE, BASE_MODEL_FILE, node.name, BASE_MODEL_CLASS, [], private_methods(node))
                    break
            else:
                raise OdooSourceError(f'{BASE_MODEL_FILE} defines no class {BASE_MODEL_CLASS}')
        return self._base_model

    def index(self, modules: set[str]) -> dict[str, list[StockClass]]:
        found: dict[str, list[StockClass]] = {}
        for module in sorted(modules & set(self.dirs)):
            for cls in self.classes(module):
                found.setdefault(cls.model, []).append(cls)
        return found


def stock_definitions(index: dict[str, list[StockClass]], base_model: StockClass, model: str, method: str) -> list[tuple[StockClass, ast.AST]]:
    """Every stock `def method` that the stock classes of `model`, the models they inherit from, the stock extensions of the
    `base` model (every model inherits them) and BaseModel contribute."""
    found: list[tuple[StockClass, ast.AST]] = []
    seen: set[str] = set()
    pending = [model, 'base']
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        for cls in index.get(current, []):
            if method in cls.methods:
                found.append((cls, cls.methods[method]))
            pending.extend(cls.parents)
    if method in base_model.methods:
        found.append((base_model, base_model.methods[method]))
    return sorted(found, key=lambda pair: (pair[0].file, pair[1].lineno, pair[0].name))


def describe(cls: StockClass, node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict:
    return {
        'module': cls.module,
        'file': cls.file,
        'line': node.lineno,
        'class': cls.name,
        'decorators': [ast.unparse(decorator) for decorator in node.decorator_list],
        'params': ', '.join(parameters(node.args)),
        'body_sha256': body_hash(node),
    }


def incompatibilities(own: ast.arguments, stock: ast.arguments) -> list[str]:
    """What a call that the stock signature accepts cannot pass to the override's parameters, one phrase each."""
    own_positional = [arg.arg for arg in own.posonlyargs + own.args][1:]
    stock_positional = [arg.arg for arg in stock.posonlyargs + stock.args][1:]
    own_names = set(own_positional) | {arg.arg for arg in own.kwonlyargs}
    stock_names = set(stock_positional) | {arg.arg for arg in stock.kwonlyargs}
    own_defaulted = set(own_positional[len(own_positional) - len(own.defaults):] if own.defaults else []) | {
        arg.arg for arg, default in zip(own.kwonlyargs, own.kw_defaults) if default is not None
    }
    stock_defaulted = set(stock_positional[len(stock_positional) - len(stock.defaults):] if stock.defaults else []) | {
        arg.arg for arg, default in zip(stock.kwonlyargs, stock.kw_defaults) if default is not None
    }
    problems = []
    for name in stock_positional + [arg.arg for arg in stock.kwonlyargs]:
        if name not in own_names:
            positional = name in stock_positional
            if not own.kwarg or (positional and not own.vararg):
                problems.append(f'missing parameter {name}')
        elif name in stock_defaulted and name not in own_defaulted:
            problems.append(f'parameter {name} has no default')
    for index, name in enumerate(stock_positional):
        if index < len(own_positional) and own_positional[index] != name and name in own_names:
            problems.append(f'parameter {name} moved from position {index + 1} to {own_positional.index(name) + 1}')
    if stock.vararg and not own.vararg:
        problems.append(f'no *{stock.vararg.arg}')
    if stock.kwarg and not own.kwarg:
        problems.append(f'no **{stock.kwarg.arg}')
    problems += [f'required parameter {name} is not in stock' for name in own_positional if name not in stock_names and name not in own_defaulted]
    problems += [f'required parameter {arg.arg} is not in stock' for arg, default in zip(own.kwonlyargs, own.kw_defaults)
                 if default is None and arg.arg not in stock_names]
    return problems


def auto_install_triggers(manifest: dict) -> set[str]:
    """The modules whose presence installs this one by itself: its `depends` for `auto_install: True`, the list otherwise."""
    value = manifest.get('auto_install', False)
    if value is True:
        return set(manifest.get('depends', []))
    return set(value) if value else set()


def installed_modules(manifests: dict[str, dict], seeds: set[str]) -> set[str]:
    """The modules a release installs: the closure of `seeds` over `depends`, then every auto-install module to a fixed point.

    A stock module with `auto_install` joins, with its own dependencies, once all its triggers are installed (Odoo's
    `must_install` in `button_install`). A module with `countries` joins only if one of COMPANY_COUNTRIES is listed; an
    `installable: False` module never does. OCA modules have no manifest here, so their own dependencies are not followed.
    """
    closure = depends_closure({module: list(manifest.get('depends', [])) for module, manifest in manifests.items()})
    installed: set[str] = set()

    def add(module: str) -> None:
        installed.add(module)
        installed.update(closure.get(module, ()))

    for seed in seeds:
        add(seed)
    changed = True
    while changed:
        changed = False
        for module, manifest in sorted(manifests.items()):
            triggers = auto_install_triggers(manifest)
            countries = {country.lower() for country in manifest.get('countries', [])}
            if (module not in installed and triggers and triggers <= installed and manifest.get('installable', True)
                    and (not countries or countries & COMPANY_COUNTRIES)):
                add(module)
                changed = True
    return installed


def release_modules(root: Path) -> set[str]:
    """The LiwanOS modules of the current release: what `tools/catalog_check.py --release-modules` prints."""
    try:
        current = catalog_check.current_release(root)
    except catalog_check.ClosureError as error:
        raise OdooSourceError(f'the release solution names the module {error} that has no readable manifest under {root / catalog_check.ADDONS_DIR}') from error
    if current is None:
        raise OdooSourceError(f'no release solution under {root / catalog_check.CATALOG_DIR}/solutions')
    return set(current[1])


def scan(root: Path, odoo_root: Path) -> Scan:
    """The record of every private-method override of a stock model in the addons of a release, plus the findings.

    An addon is in the release when it is a release module or is reached through the `depends` of one (the vendored
    `base_tier_validation`, which `liwan_approval_service` depends on, is). An override in any other addon of
    `odoo-addons` (`liwan_registry_probe`, `liwan_shared_dbselect`) is listed as outside the release set, not recorded.
    """
    stock = StockSource(odoo_root)
    addons_root = root / 'odoo-addons'
    addons = sorted(path.parent.name for path in addons_root.glob('*/__manifest__.py'))
    liwan_manifests = {addon: ast.literal_eval(_read(addons_root / addon / '__manifest__.py')) for addon in addons}
    installed = installed_modules({**stock.manifests, **liwan_manifests}, release_modules(root) & set(addons))
    index = stock.index(installed)
    base_model = stock.base_model()
    trees = [(addon, _rel(path, root), ast.parse(_read(path)))
             for addon in addons for path in _addon_files(addons_root / addon, ('.py',), root) if 'migrations' not in path.parts]
    own_models = {name for _, _, tree in trees for node in ast.walk(tree) if isinstance(node, ast.ClassDef) for name in _class_strings(node, '_name')}
    result = Scan({'odoo_commit': pinned_commit(root), 'overrides': []})
    for addon, rel, tree in trees:
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            model, _, extends = class_model(node)
            methods = private_methods(node)
            if not extends or not methods:
                continue
            if model not in index:
                if model not in own_models:
                    result.foreign.append(f'{rel}:{node.lineno} {node.name} extends {model}')
                continue
            for name, method in methods.items():
                definitions = stock_definitions(index, base_model, model, name)
                where = f'{rel}:{method.lineno} {node.name}.{name} ({model})'
                if not definitions:
                    result.unresolved.append(where)
                    continue
                if addon not in installed:
                    result.outside_release.append(where)
                    continue
                result.record['overrides'].append({
                    'addon': addon, 'file': rel, 'line': method.lineno, 'class': node.name, 'model': model, 'method': name,
                    'stock': [describe(cls, definition) for cls, definition in definitions],
                })
                for cls, definition in definitions:
                    issues = incompatibilities(method.args, definition.args)
                    if issues:
                        result.incompatible.append(f'{where} vs stock {cls.file}:{definition.lineno}: {"; ".join(issues)}')
    result.record['overrides'].sort(key=lambda entry: (entry['file'], entry['line'], entry['method']))
    for stock_entry in result.record['overrides']:
        stock_entry['stock'].sort(key=lambda definition: (definition['file'], definition['class']))
    result.incompatible.sort()
    result.unresolved.sort()
    result.foreign.sort()
    result.outside_release.sort()
    return result


def override_key(entry: dict) -> tuple[str, str, str]:
    return entry['file'], entry['class'], entry['method']


def stock_key(definition: dict) -> tuple[str, str]:
    return definition['file'], definition['class']


def stock_changes(old: dict, new: dict) -> list[str]:
    changes = []
    if old['params'] != new['params']:
        changes.append(f'parameters ({old["params"]}) -> ({new["params"]})')
    if old['decorators'] != new['decorators']:
        changes.append(f'decorators {old["decorators"]} -> {new["decorators"]}')
    if old['body_sha256'] != new['body_sha256']:
        changes.append(f'body hash {old["body_sha256"]} -> {new["body_sha256"]}')
    return changes


def compare(recorded: dict, current: dict) -> list[str]:
    """What differs between the record and the current scan, each problem naming file:line on the override and the stock side."""
    problems = []
    if recorded.get('odoo_commit') != current['odoo_commit']:
        problems.append(f'the record was taken at Odoo {recorded.get("odoo_commit")}, the pin is {current["odoo_commit"]}')
    old = {override_key(entry): entry for entry in recorded.get('overrides', [])}
    new = {override_key(entry): entry for entry in current['overrides']}
    for key in sorted(new.keys() - old.keys()):
        entry = new[key]
        problems.append(f'{entry["file"]}:{entry["line"]} {entry["class"]}.{entry["method"]} overrides {entry["model"]}: not in the record')
    for key in sorted(old.keys() - new.keys()):
        entry = old[key]
        problems.append(f'{entry["file"]}:{entry["line"]} {entry["class"]}.{entry["method"]}: stale record entry, no such override in the tree')
    for key in sorted(old.keys() & new.keys()):
        problems += entry_problems(old[key], new[key])
    return problems


def entry_problems(old: dict, new: dict) -> list[str]:
    head = f'{new["file"]}:{new["line"]} {new["class"]}.{new["method"]} overrides {new["model"]}'
    problems = []
    if old['model'] != new['model']:
        problems.append(f'{head}: recorded for model {old["model"]}')
    old_stock = {stock_key(definition): definition for definition in old['stock']}
    new_stock = {stock_key(definition): definition for definition in new['stock']}
    for key in sorted(new_stock.keys() - old_stock.keys()):
        problems.append(f'{head}: stock {new_stock[key]["file"]}:{new_stock[key]["line"]} ({key[1]}) is a definition the record lacks')
    for key in sorted(old_stock.keys() - new_stock.keys()):
        problems.append(f'{head}: recorded stock {old_stock[key]["file"]}:{old_stock[key]["line"]} ({key[1]}) no longer defines it')
    for key in sorted(old_stock.keys() & new_stock.keys()):
        changes = stock_changes(old_stock[key], new_stock[key])
        if changes:
            before, after = old_stock[key], new_stock[key]
            problems.append(f'{head}: stock {before["file"]}:{before["line"]} is now {after["file"]}:{after["line"]}: {"; ".join(changes)}')
    return problems


def render(record: dict) -> str:
    return json.dumps(record, indent=2, ensure_ascii=False) + '\n'


def main(argv: list[str] | None = None, root: Path = ROOT, record_file: Path = RECORD_FILE) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--write', action='store_true', help='refresh the record from the pinned Odoo checkout and the current tree')
    parser.add_argument('--unresolved', action='store_true', help='also list the private methods that have no stock definition')
    parser.add_argument('--odoo-root', type=Path, default=None, help=f'the Odoo checkout (default: ${ODOO_ROOT_VARIABLE}, then {DEFAULT_ODOO_ROOT})')
    args = parser.parse_args(argv)
    odoo_root = args.odoo_root or default_odoo_root()
    reason = checkout_problem(odoo_root, root)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    try:
        found = scan(root, odoo_root)
    except OdooSourceError as error:
        print(error, file=sys.stderr)
        return 2
    print(f'{len(found.unresolved)} private methods on stock models have no stock definition (helpers of ours, not recorded)')
    print(f'{len(found.foreign)} classes with private methods extend a model that neither the installed stock modules nor our addons define')
    for line in found.unresolved if args.unresolved else []:
        print(f'no stock definition: {line}')
    for line in found.foreign if args.unresolved else []:
        print(f'model not in the index: {line}')
    for line in found.outside_release:
        print(f'outside the release set (not recorded, checked by no CI run): {line}')
    for line in found.incompatible:
        print(f'incompatible override: {line}')
    if args.write:
        record_file.write_text(render(found.record), encoding='utf-8')
        print(f'wrote {record_file.name}: {len(found.record["overrides"])} overrides at Odoo {found.record["odoo_commit"]}')
        return 0
    recorded = json.loads(_read(record_file)) if record_file.is_file() else {}
    problems = compare(recorded, found.record)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f'review the change, then refresh the record: {REFRESH_COMMAND}', file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
