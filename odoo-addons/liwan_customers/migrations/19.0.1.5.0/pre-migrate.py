# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

_logger = logging.getLogger(__name__)


def clear_blank_party_refs(cr):
    """A whitespace-only reference of a party is no reference."""
    cr.execute("UPDATE res_partner SET ref = NULL WHERE liwan_party AND ref IS NOT NULL AND btrim(ref) = ''")


def _free_ref(cr, ref, partner_id):
    """``<ref>-<id>``, with a further ``-<n>`` while a party already carries it."""
    candidate, suffix = f'{ref}-{partner_id}', 1
    while True:
        cr.execute('SELECT 1 FROM res_partner WHERE liwan_party AND ref = %s LIMIT 1', (candidate,))
        if not cr.fetchone():
            return candidate
        suffix += 1
        candidate = f'{ref}-{partner_id}-{suffix}'


def dedupe_party_refs(cr):
    """Keep a shared reference on the oldest party and rename every later one that collides with an older one (same
    company, or either shared) to a free ``<ref>-<id>``. Answers the renamed ids."""
    cr.execute("""
        SELECT p.id, p.ref FROM res_partner p
         WHERE p.liwan_party AND p.ref IS NOT NULL AND p.ref <> ''
           AND EXISTS (
               SELECT 1 FROM res_partner q
                WHERE q.liwan_party AND q.ref = p.ref AND q.id < p.id
                  AND (q.company_id IS NULL OR p.company_id IS NULL OR q.company_id = p.company_id))
         ORDER BY p.id
    """)
    duplicates = cr.fetchall()
    for partner_id, ref in duplicates:
        renamed = _free_ref(cr, ref, partner_id)
        cr.execute('UPDATE res_partner SET ref = %s WHERE id = %s', (renamed, partner_id))
        _logger.info('liwan_customers: party %s external reference %r renamed to %r', partner_id, ref, renamed)
    return [partner_id for partner_id, _ref in duplicates]


def migrate(cr, version):
    if not version:
        return
    clear_blank_party_refs(cr)
    dedupe_party_refs(cr)
