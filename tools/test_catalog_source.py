# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Per-version catalog source resolution by sha256 (no Odoo, DB or network)."""
import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from liwan_cli import catalog_source, operator
from liwan_cli.managed_policy import _catalog_compositions

ROOT = Path(__file__).resolve().parents[1]
SOLUTIONS = ROOT / 'deploy/catalog/solutions'


def digest(name):
    return hashlib.sha256((SOLUTIONS / name).read_bytes()).hexdigest()


class CatalogSourceTests(unittest.TestCase):
    def test_current_catalog_resolves_with_and_without_prefix(self):
        for prefix in ('', 'sha256:'):
            self.assertEqual(catalog_source.resolve_catalog_path(prefix + digest('platform_v5.json')).name,
                             'platform_v5.json')

    def test_scratch_operator_accepts_current_catalog_composition(self):
        catalog = json.loads(operator.CATALOG_PATH.read_bytes())
        for modules, features in _catalog_compositions(catalog):
            self.assertEqual(operator._catalog_composition({'modules': modules, 'features': features}), modules)

    def test_zero_match_and_malformed_digest_are_unavailable(self):
        for value in ('0' * 64, 'xyz', None):
            with self.assertRaises(catalog_source.CatalogSourceError) as caught:
                catalog_source.resolve_catalog_path(value)
            self.assertEqual(caught.exception.code, 'catalog_source_unavailable')

    def test_duplicate_bytes_are_ambiguous(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw) / 'deploy/catalog/solutions'
            base.mkdir(parents=True)
            shutil.copy(SOLUTIONS / 'platform_v5.json', base / 'platform_v5.json')
            shutil.copy(SOLUTIONS / 'platform_v5.json', base / 'duplicate.json')
            with patch.object(catalog_source, 'KNOWN_SOURCES', ('platform_v5.json', 'duplicate.json')):
                with self.assertRaises(catalog_source.CatalogSourceError) as caught:
                    catalog_source.resolve_catalog_path(digest('platform_v5.json'), Path(raw))
            self.assertEqual(caught.exception.code, 'catalog_source_ambiguous')

    def test_registry_matches_the_solution_files_and_the_control_plane_copy(self):
        # KNOWN_SOURCES stays an explicit registry (a published row pins a file's digest);
        # a new platform*.json must be registered in Python and TypeScript together.
        on_disk = sorted(path.name for path in SOLUTIONS.glob('platform*.json'))
        self.assertEqual(list(catalog_source.KNOWN_SOURCES), on_disk)
        ts = (Path(__file__).resolve().parents[1] / 'apps/control-plane/src/shared/catalog-source.ts').read_text()
        listed = re.search(r'KNOWN_SOURCES = \[([^\]]*)\]', ts)
        self.assertIsNotNone(listed)
        self.assertEqual(re.findall(r"'([^']+)'", listed.group(1)), list(catalog_source.KNOWN_SOURCES))


if __name__ == '__main__':
    unittest.main()
