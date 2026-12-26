# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Give the sales journals of each establishment codes that never make one number twice, before the unique index is created.

A branch used to get a sales journal with the code of its root's. Of the journals that clash (``models/sale_codes.py``) the root's
keeps its code, then a branch journal that has numbered a document, then the oldest; archived ones count. A journal that must change
and has numbered nothing takes the next free code. One that has numbered documents stops the upgrade, by name: its numbers are
issued, and stock goes on with them under any code, so what happens to it is a decision. docs/migrations.md holds a query to run
before the release. A second run finds nothing to change.
"""
from collections import defaultdict

from odoo.exceptions import UserError

from odoo.addons.liwan_finance.models.sale_codes import clashes, next_free_code


def migrate(cr, version):
    if not version:
        return
    cr.execute("SELECT company_id, code FROM account_journal")
    company_codes = defaultdict(set)
    for company_id, code in cr.fetchall():
        company_codes[company_id].add(code)
    cr.execute("""
        SELECT split_part(company.parent_path, '/', 1)::int AS root_id,
               journal.id, journal.code, journal.name ->> 'en_US' AS name,
               company.id AS company_id, company.name AS company_name,
               EXISTS (
                   SELECT 1 FROM account_move move WHERE move.journal_id = journal.id AND COALESCE(move.name, '') NOT IN ('', '/')
               ) AS numbered
          FROM account_journal journal
          JOIN res_company company ON company.id = journal.company_id
         WHERE journal.type = 'sale'
    """)
    establishments = defaultdict(list)
    for journal in cr.dictfetchall():
        establishments[journal['root_id']].append(journal)
    numbered = []
    for root_id, journals in establishments.items():
        journals.sort(key=lambda journal: (journal['company_id'] != root_id, not journal['numbered'], journal['id']))
        sale_codes = {journal['code'] for journal in journals}
        kept = set()
        for journal in journals:
            code = journal['code']
            if clashes(code, kept):
                if journal['numbered']:
                    numbered.append(journal)
                    continue
                code = next_free_code(code, sale_codes, company_codes[journal['company_id']])
                cr.execute('UPDATE account_journal SET code = %s WHERE id = %s', [code, journal['id']])
                sale_codes.add(code)
                company_codes[journal['company_id']].add(code)
            kept.add(code)
    if numbered:
        names = '\n'.join(
            '{company_name} (company {company_id}): {name} (journal {id}), code {code}'.format(**journal) for journal in numbered
        )
        msg = (
            'liwan_finance: first settle the sales journals below, then upgrade again. Do it on the release and the database from '
            'before this upgrade (docs/migrations.md). Each has numbered documents under a code whose numbers another sales journal of '
            'the same establishment takes too. Give it a code that no sales journal of the establishment uses, archive it and create '
            f'another sales journal for its next documents, because Odoo continues the old numbers in a journal that has issued any:\n{names}'
        )
        raise UserError(msg)
