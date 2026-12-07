# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A keyword becomes unique per company whatever its kind: refuse the upgrade while a word is in both kinds.

Odoo only logs a unique constraint it cannot add and runs without it, so the clash is named here instead.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        '''
        SELECT company_id, normalized, array_agg(id ORDER BY id)
          FROM liwan_inbox_opt_keyword
         GROUP BY company_id, normalized
        HAVING count(*) > 1
         ORDER BY company_id, normalized
        ''',
    )
    clashes = cr.fetchall()
    if clashes:
        rows = '; '.join(f'company {company} "{word}" (ids {ids})' for company, word, ids in clashes)
        message = (
            'liwan_inbox 19.0.1.31.0: these keywords both stop and resume marketing messages. '
            f'Delete one row of each pair from liwan_inbox_opt_keyword, then upgrade again: {rows}'
        )
        raise ValueError(message)
