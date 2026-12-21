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
    """Walk the parties by id: a party whose reference collides with one already kept (same company, or either shared)
    gets a free ``<ref>-<id>``; any other keeps its reference. Answers the renamed ids."""
    cr.execute("""
        SELECT id, ref, company_id FROM res_partner
         WHERE liwan_party AND ref IS NOT NULL AND ref <> ''
         ORDER BY id
    """)
    kept = {}
    renamed_ids = []
    for partner_id, ref, company_id in cr.fetchall():
        holders = kept.setdefault(ref, [])
        if not any(holder is None or company_id is None or holder == company_id for holder in holders):
            holders.append(company_id)
            continue
        renamed = _free_ref(cr, ref, partner_id)
        cr.execute('UPDATE res_partner SET ref = %s WHERE id = %s', (renamed, partner_id))
        _logger.info('liwan_customers: party %s external reference %r renamed to %r', partner_id, ref, renamed)
        kept.setdefault(renamed, []).append(company_id)
        renamed_ids.append(partner_id)
    return renamed_ids


def migrate(cr, version):
    if not version:
        return
    clear_blank_party_refs(cr)
    dedupe_party_refs(cr)
