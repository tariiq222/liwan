# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every addon README renders through docutils without a message, the way Odoo renders it.

With no ``description`` in its manifest an addon is described by its README (``odoo.modules.module``
reads README.rst, README.md, README.txt, README in that order), and ``ir.module.module._get_desc``
(odoo/addons/base/models/ir_module.py) renders it as reStructuredText on every ``-u`` through
``publish_string`` with the overrides below. The docutils messages go to stderr, so they reach the
upgrade log, and ``tools/upgrade_log_guard.py`` rejects an ERROR line there. Odoo's writer drops the
messages from the HTML but still prints WARNING and above (the default ``report_level`` is 2), so
this check reports both.
"""
from __future__ import annotations

import ast
import io
import os
import re
import unittest
from pathlib import Path

try:
    from docutils.core import publish_string
    from docutils.writers.html4css1 import Writer
except ImportError:  # docutils comes with Odoo's requirements; CI installs it for this check
    publish_string = None

ADDONS = Path(__file__).resolve().parent.parent / 'odoo-addons'
README_NAMES = ('README.rst', 'README.md', 'README.txt', 'README')  # odoo.modules.module.README
OVERRIDES = {  # ir.module.module._get_desc
    'embed_stylesheet': False,
    'doctitle_xform': False,
    'output_encoding': 'unicode',
    'xml_declaration': False,
    'file_insertion_enabled': False,
}
MESSAGE = re.compile(r'^<string>:(\d*): \((WARNING|ERROR|SEVERE)/\d\) (.*)$')


def manifest_description(addon: Path) -> str:
    manifest = ast.literal_eval((addon / '__manifest__.py').read_text(encoding='utf-8'))
    return manifest.get('description', '')


def rendering_messages(source: str) -> list[tuple[int | None, str, str]]:
    """The (line or None, level, text) of every docutils message Odoo's call prints for ``source``."""
    stream = io.StringIO()
    publish_string(source=source, settings_overrides={**OVERRIDES, 'warning_stream': stream}, writer=Writer())
    return [(int(m[1]) if m[1] else None, m[2], m[3]) for line in stream.getvalue().splitlines() if (m := MESSAGE.match(line))]


@unittest.skipIf(publish_string is None and not os.environ.get('GITHUB_ACTIONS'), 'docutils is not installed')
class AddonReadmeRstTests(unittest.TestCase):
    def test_docutils_is_available(self):
        self.assertIsNotNone(publish_string, 'install docutils==0.23.1 (the pin in deploy/odoo/requirements-python312-linux.txt)')

    def test_messages_are_reported_with_their_line(self):
        self.assertEqual(rendering_messages('| x |\n|---|\n'), [
            (2, 'WARNING', 'Line block ends without a blank line.'),
            (2, 'ERROR', 'Undefined substitution referenced: "---".'),
        ])
        self.assertEqual(rendering_messages('- x\n- y\n'), [])
        self.assertEqual(rendering_messages('a__ b__\n\n__ http://x\n'),
                         [(None, 'ERROR', 'Anonymous hyperlink mismatch: 2 references but 1 targets.')])

    def test_every_addon_readme_renders_cleanly(self):
        problems = []
        for addon in sorted(p.parent for p in ADDONS.glob('*/__manifest__.py')):
            if manifest_description(addon) or (addon / 'static/description/index.html').is_file():
                continue
            readme = next((addon / name for name in README_NAMES if (addon / name).is_file()), None)
            if readme is None:
                continue
            text = readme.read_text(encoding='utf-8')
            problems.extend(f'{readme.relative_to(ADDONS)}:{line or "?"}: {level} {message}'
                            for line, level, message in rendering_messages(text))
        self.assertEqual(problems, [])


if __name__ == '__main__':
    unittest.main()
