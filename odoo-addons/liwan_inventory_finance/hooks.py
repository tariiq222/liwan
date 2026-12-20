# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .models.res_company import COMPANY_FIELDS


def post_init_hook(env):
    """Pin every company to the manual stock closing, give each branch its parent's valuation and cost method, and give
    every category the values of its company, so that the establishment starts from one answer."""
    companies = env['res.company'].with_context(active_test=False).search([], order='parent_path')
    companies.filtered(lambda company: company.inventory_period != 'manual').write({'inventory_period': 'manual'})
    for branch in companies.filtered('parent_id'):
        differing = {field: branch.parent_id[field] for field in COMPANY_FIELDS if branch[field] != branch.parent_id[field]}
        if differing:
            branch.write(differing)
    companies._liwan_align_categories()
