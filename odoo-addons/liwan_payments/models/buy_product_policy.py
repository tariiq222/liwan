# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Operator-owned product classification, without a control-plane dependency."""
import json
import os
from pathlib import Path

POLICY_ENV = 'LIWAN_BUY_LINK_PRODUCT_POLICY'
MAX_POLICY_BYTES = 1024 * 1024


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            message = 'duplicate policy key'
            raise ValueError(message)
        result[key] = value
    return result


def public_product(code):
    """Only uncoded services or an explicit ordinary operator mapping can be public.

    A missing/invalid file never turns an unknown coded product into an ordinary one.
    The file may be the existing billing source map; no application imports it.
    """
    if not code:
        return True
    path = os.environ.get(POLICY_ENV)
    if not path or not Path(path).is_absolute():
        return False
    try:
        with Path(path).open('rb') as policy_file:
            raw = policy_file.read(MAX_POLICY_BYTES + 1)
        if len(raw) > MAX_POLICY_BYTES:
            return False
        policy = json.loads(raw, object_pairs_hook=_unique_object)
        products = policy.get('products') if isinstance(policy, dict) else None
        if not isinstance(products, dict) or not all(isinstance(key, str) and key for key in products):
            return False
        shapes = {
            'ordinary': set(), 'ignored': set(), 'app': {'app'}, 'users': {'per_unit'},
            'branches': {'per_unit'}, 'storage': {'mb_per_unit'},
            'ai_pack': {'units_per_unit'}, 'storage_pack': {'mb_per_unit'},
        }
        for row in products.values():
            if not isinstance(row, dict) or not isinstance(row.get('kind'), str):
                return False
            kind = row['kind']
            if kind not in shapes or set(row) != {'kind'} | shapes[kind]:
                return False
            for key in shapes[kind]:
                value = row[key]
                if key == 'app':
                    if not isinstance(value, str) or not value:
                        return False
                elif isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    return False
        return products.get(code, {}).get('kind') in ('ordinary', 'ignored')
    except (OSError, ValueError, TypeError):
        return False
