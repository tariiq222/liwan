# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Give the sales journals of each establishment codes that never make one number twice, before the unique index is created.

A branch used to get a sales journal with the code of its root's. A journal is known by its code and by the code of each series
it has issued, because stock goes on with the last number of a journal under any code (``models/sale_codes.py``).

- An active journal that has issued numbers and clashes with one of the root company, or with another active one that has issued
  numbers, stops the upgrade, by name: what happens to it is a decision. docs/migrations.md holds a query to run before the release.
- An archived journal issues nothing, so it never stops the upgrade. One that has issued numbers changes its code only when another
  journal has the same one, for the index; its numbers stay.
- A journal without numbers that clashes takes the next free code. Active journals keep their code before archived ones, then
  those of the root company, then those with numbers, then the oldest; but no journal starts a series that another has issued.

A second run finds nothing to change.
"""
from collections import defaultdict

from odoo.exceptions import UserError

from odoo.addons.liwan_finance.models.sale_codes import (
    clashes,
    issued_code,
    next_free_code,
)


def migrate(cr, version):
    if not version:
        return
    establishments = _establishments(cr)
    stopping = [journal for journals in establishments for journal in _stopping(journals)]
    if stopping:
        names = '\n'.join(map(_line, stopping))
        msg = (
            'liwan_finance: first settle the sales journals below, then upgrade again. Do it on the release and the database from '
            'before this upgrade (docs/migrations.md). Each is active and has issued numbers that another active sales journal of the '
            'same establishment takes too, or would take. Archive it and create another sales journal for its next documents, linked '
            'to ZATCA again if this one was. Another code alone does not help, because Odoo continues the old numbers in a journal '
            'that has issued any; it helps only on a journal of the root company that has issued none, when that is the one it '
            f'clashes with:\n{names}'
        )
        raise UserError(msg)
    cr.execute("SELECT company_id, code FROM account_journal")
    company_codes = defaultdict(set)
    for company_id, code in cr.fetchall():
        company_codes[company_id].add(code)
    for journals in establishments:
        _recode(cr, journals, company_codes)


def _establishments(cr):
    """The sales journals of each establishment, each with the codes of the series it has issued."""
    cr.execute("""
        SELECT move.journal_id, move.sequence_prefix, move.move_type, move.debit_origin_id IS NOT NULL
          FROM account_move move
          JOIN account_journal journal ON journal.id = move.journal_id AND journal.type = 'sale'
         WHERE COALESCE(move.name, '') NOT IN ('', '/')
         GROUP BY 1, 2, 3, 4
    """)
    issued = defaultdict(set)
    for journal_id, *series in cr.fetchall():
        issued[journal_id].add(issued_code(*series))
    cr.execute("""
        SELECT split_part(company.parent_path, '/', 1)::int AS root_id,
               journal.id, journal.code, journal.active, journal.name ->> 'en_US' AS name,
               company.id AS company_id, company.name AS company_name, company.active AS company_active
          FROM account_journal journal
          JOIN res_company company ON company.id = journal.company_id
         WHERE journal.type = 'sale'
    """)
    establishments = defaultdict(list)
    for journal in cr.dictfetchall():
        establishments[journal['root_id']].append({
            **journal, 'is_root': journal['company_id'] == journal['root_id'], 'issued': issued[journal['id']],
        })
    for journals in establishments.values():
        journals.sort(key=lambda journal: (not journal['active'], not journal['is_root'], not journal['issued'], journal['id']))
    return list(establishments.values())


def _stopping(journals):
    """The active journals with numbers that clash with one of the root company or with an active one with numbers before them."""
    stopping, kept = [], set()
    for journal in journals:
        if not journal['active'] or not (journal['is_root'] or journal['issued']):
            continue
        codes = {journal['code'], *journal['issued']}
        if not any(clashes(code, kept) for code in codes):
            kept |= codes
        elif journal['issued']:
            stopping.append(journal)
    return stopping


def _line(journal):
    company = f"{journal['company_name']} (company {journal['company_id']}{'' if journal['company_active'] else ', archived'})"
    issued = ', '.join(sorted(journal['issued']))
    return f"{company}: {journal['name']} (journal {journal['id']}), code {journal['code']}, numbers issued under {issued}"


def _recode(cr, journals, company_codes):
    """Give each of ``journals``, sorted by who keeps its code, a free code when it cannot keep its own."""
    issued = set().union(*(journal['issued'] for journal in journals))
    sale_codes = {*issued, *(journal['code'] for journal in journals)}
    kept = set()
    for journal in journals:
        code = journal['code']
        taken = code in kept if journal['issued'] else clashes(code, kept | issued)
        if taken:
            code = next_free_code(code, sale_codes, company_codes[journal['company_id']])
            cr.execute('UPDATE account_journal SET code = %s WHERE id = %s', [code, journal['id']])
            sale_codes.add(code)
            company_codes[journal['company_id']].add(code)
        kept.add(code)
