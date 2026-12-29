#!/usr/bin/env python3
"""Generate apps/ai-service/tests/evals/catalog.json, the agents and tools the evaluation harness scores against.

The descriptors are the ones the Odoo addons register: every module under ``odoo-addons/*/models`` that extends
``liwan.ai.agent.registry`` or ``liwan.ai.tool.registry`` is executed with Odoo stubbed out, the registry methods are
composed through ``super()`` as Odoo composes them, and the result is written in the wire shape of
``liwan_ai/serializers/tool.py``. A file that defines a registry method but contributes no class fails the build, and
so does a name the build could not resolve that ends up in the output. A module those import is not executed: only the constants they take from it are
evaluated from its source, so no Odoo, server library or newer Python is needed. Everything is offered, as for a
tenant with every application and module enabled.

Usage::

    python3 tools/ai_eval_catalog.py            # regenerate the snapshot
    python3 tools/ai_eval_catalog.py --check    # exit 1 when the committed file is stale
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import importlib.abc
import importlib.util
import json
import re
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ADDONS = REPO / 'odoo-addons'
OUTPUT = REPO / 'apps/ai-service/tests/evals/catalog.json'
SOURCE = 'snapshot of the Odoo AI registries, written by tools/ai_eval_catalog.py'
ADDONS_PACKAGE = 'odoo.addons'
WIRE_MODULE = f'{ADDONS_PACKAGE}.liwan_ai.serializers.tool'
# How a stubbed name prints: text built from one would carry it into the snapshot.
STUB_MARKER = '<unresolved odoo name>'
REGISTRIES = {
    'liwan.ai.agent.registry': '_liwan_ai_agent_definitions',
    'liwan.ai.tool.registry': '_liwan_ai_tool_definitions',
}


class _AnyMeta(type):
    """Stands for whatever a module reads from Odoo while it is imported: any attribute, any call, any base class."""

    def __getattr__(cls, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return _Any

    def __repr__(cls):
        return STUB_MARKER

    def __call__(cls, *args, **kwargs):
        # A decorator hands the function or class back.
        if len(args) == 1 and not kwargs and isinstance(args[0], (types.FunctionType, type)):
            return args[0]
        return _Any


class _Any(metaclass=_AnyMeta):
    pass


class _Model:
    """``models.Model`` and its kin: a plain class, so the composed registry can be instantiated."""


class _Entitlements:
    """The descriptor's HR read gate, enabled like every application in the catalog."""

    def _liwan_feature_read(self, key):
        if key != 'hr.enabled':
            raise RuntimeError(f'the catalog has no entitlement stub for feature: {key}')
        return True


def _constant(module, tree, name):
    """The value the source of an unexecuted ``module`` gives ``name``: an assignment or an import; anything else is stubbed."""
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if (alias.asname or alias.name) == name:
                    source = importlib.util.resolve_name('.' * node.level + (node.module or ''), module.__package__)
                    return getattr(importlib.import_module(source), alias.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == name for target in targets):
                used = {item.id for item in ast.walk(node.value) if isinstance(item, ast.Name)}
                scope = {other: getattr(module, other) for other in used if other in _bound_names(tree)}
                return eval(compile(ast.Expression(node.value), module.__file__, 'eval'), scope)  # our own addon source
    return _Any


def _bound_names(tree):
    """The names the module itself binds at top level; the rest of an expression is builtins and its own variables."""
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.update(target.id for target in targets if isinstance(target, ast.Name))
    return names


class _OdooFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """``odoo.addons.*`` from the addon sources, without running any package ``__init__``; the rest of ``odoo`` is stubbed."""

    def __init__(self, executed):
        self.executed = executed

    def find_spec(self, fullname, path=None, target=None):
        if fullname != 'odoo' and not fullname.startswith('odoo.'):
            return None
        location = ADDONS.joinpath(*fullname.split('.')[2:]) if fullname.startswith(f'{ADDONS_PACKAGE}.') else None
        if location is None or location.is_dir():
            spec = importlib.util.spec_from_loader(fullname, self, is_package=True)
            spec.submodule_search_locations = [str(location)] if location else []
            return spec
        source = location.with_suffix('.py')
        if fullname in self.executed:
            return importlib.util.spec_from_file_location(fullname, source)
        return importlib.util.spec_from_file_location(fullname, source, loader=self)

    def exec_module(self, module):
        name = module.__name__
        if module.__spec__.has_location:
            tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
            module.__getattr__ = lambda attribute: _constant(module, tree, attribute)
        elif not name.startswith(f'{ADDONS_PACKAGE}.'):
            module.__getattr__ = lambda attribute: _Any
            if name == 'odoo':
                module.models = types.SimpleNamespace(AbstractModel=_Model, Model=_Model, TransientModel=_Model)


@contextlib.contextmanager
def _stubbed_odoo(executed):
    finder = _OdooFinder(executed)
    before = set(sys.modules)
    sys.meta_path.insert(0, finder)
    try:
        yield
    finally:
        sys.meta_path.remove(finder)
        for name in set(sys.modules) - before:
            if name == 'odoo' or name.startswith('odoo.'):
                del sys.modules[name]


def _defines(path, method):
    return re.search(rf'\bdef {method}\(', Path(path).read_text(encoding='utf-8')) is not None


def _inherited(value):
    inherit = vars(value).get('_inherit') or []
    return [inherit] if isinstance(inherit, str) else list(inherit)


def _registry_modules():
    """The dotted names of the addon modules that declare agents or tools."""
    return [
        '.'.join([ADDONS_PACKAGE, *path.relative_to(ADDONS).with_suffix('').parts])
        for path in sorted(ADDONS.glob('*/models/**/*.py'))
        if any(_defines(path, method) for method in REGISTRIES.values())
    ]


def _definitions(modules, registry):
    """What the registry's definitions method returns once every extension is composed, the base declaring it first."""
    method = REGISTRIES[registry]
    classes = [
        value for module in modules for value in vars(module).values()
        if isinstance(value, type) and value.__module__ == module.__name__ and method in vars(value)
        and registry in (vars(value).get('_name'), *_inherited(value))
    ]
    missed = sorted(
        module.__name__ for module in modules
        if _defines(module.__file__, method) and module.__name__ not in {value.__module__ for value in classes}
    )
    if missed:
        raise RuntimeError(f'{", ".join(missed)}: defines {method} but no class of it extends {registry}')
    classes.sort(key=lambda value: registry not in _inherited(value))  # the base is last in the method resolution order
    composed = type('Composed', tuple(classes), {})()
    composed.env = {'liwan.entitlement.service': _Entitlements()}
    return getattr(composed, method)()


def snapshot():
    declaring = _registry_modules()
    with _stubbed_odoo({*declaring, WIRE_MODULE}):
        modules = [importlib.import_module(name) for name in declaring]
        wire = importlib.import_module(WIRE_MODULE)
        agents = [
            wire.dump_agent({**item, 'memory': item.get('memory', True)})
            for item in sorted(_definitions(modules, 'liwan.ai.agent.registry'), key=lambda item: item['key'])
        ]
        tools = [
            wire.dump_tool(item)
            for item in sorted(_definitions(modules, 'liwan.ai.tool.registry'), key=lambda item: item['name'])
        ]
    return {'source': SOURCE, 'agents': agents, 'tools': tools}


def render():
    text = json.dumps(snapshot(), ensure_ascii=False, indent=2) + '\n'
    if STUB_MARKER in text:
        line = next(line.strip() for line in text.splitlines() if STUB_MARKER in line)
        raise RuntimeError(f'the snapshot holds a name the build could not resolve: {line}')
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail when the committed snapshot is stale')
    args = parser.parse_args(argv)
    text = render()
    if not args.check:
        OUTPUT.write_text(text, encoding='utf-8')
        return 0
    if OUTPUT.is_file() and OUTPUT.read_text(encoding='utf-8') == text:
        return 0
    print(f'{OUTPUT} is stale: run python3 tools/ai_eval_catalog.py', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
