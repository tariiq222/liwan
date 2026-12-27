# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stop the upgrade, by name, at a branch that cannot take the VAT number and the country of its root company.

``end-branch-identity.py`` gives both to every branch. Two cases need an operator first:

* The branch holds another number or country. It may be a second legal entity, which needs a workspace of its own.
* The branch has no country and its currency or price mode differs from its parent's, with journal items booked. Stock compares
  these settings with the parent's when it writes the country, and lets none of them change any more. A parent that is about to
  change its own settings is checked with the journal items of every branch below it.

The check runs before the module loads: Odoo stores the new version before the ``end-`` scripts, so the next upgrade would
never repeat a refusal made there. docs/migrations.md holds the same query, to run before the release.
"""
from odoo.exceptions import ValidationError
from odoo.tools.sql import column_exists, table_exists

BRANCHES = """
    SELECT branch.id, own.name, main.name,
           COALESCE(own.vat, '') <> '' AND own.vat IS DISTINCT FROM main.vat,
           own.country_id IS NOT NULL AND own.country_id IS DISTINCT FROM main.country_id,
           own.country_id IS NULL AND main.country_id IS NOT NULL AND (%s)
      FROM res_company branch
      JOIN res_partner own ON own.id = branch.partner_id
      JOIN res_company parent ON parent.id = branch.parent_id
      JOIN res_company root ON root.id = split_part(branch.parent_path, '/', 1)::int
      JOIN res_partner main ON main.id = root.partner_id
     WHERE branch.parent_id IS NOT NULL
     ORDER BY branch.id
"""
# Stock refuses a new currency once the establishment has a journal item, and a new price mode once the branch has one.
LOCKED_SETTINGS = """
    branch.currency_id <> parent.currency_id AND EXISTS (
        SELECT 1 FROM account_move_line line JOIN res_company booked ON booked.id = line.company_id
         WHERE booked.parent_path LIKE root.parent_path || '%'
    ) OR branch.account_price_include IS DISTINCT FROM parent.account_price_include AND EXISTS (
        SELECT 1 FROM account_move_line line JOIN res_company booked ON booked.id = line.company_id
         WHERE booked.parent_path LIKE branch.parent_path || '%'
    )
"""
PROBLEMS = (
    'its own VAT number', 'its own country', 'no country, and a currency or price mode other than its parent company, with journal items booked',
)


def migrate(cr, version):
    if not version:
        return
    with_accounting = table_exists(cr, 'account_move_line') and column_exists(cr, 'res_company', 'account_price_include')
    cr.execute(BRANCHES % (LOCKED_SETTINGS if with_accounting else 'FALSE'))
    refused = [
        f'{name} (company {branch_id}, branch of {root}): {problem}'
        for branch_id, name, root, *found in cr.fetchall()
        for problem, present in zip(PROBLEMS, found, strict=True)
        if present
    ]
    if refused:
        raise ValidationError(
            'Cannot upgrade this database: every branch takes the VAT number and the country of its root company, and these '
            'cannot:\n%s\nCorrect them on the release the workspace runs now, as docs/migrations.md says, then upgrade again. '
            'A second legal entity needs its own workspace.' % '\n'.join(refused),
        )
