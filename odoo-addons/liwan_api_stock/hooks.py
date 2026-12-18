# Part of Odoo. See LICENSE file for full copyright and licensing details.


def post_init_hook(env):
    """Give every existing company, archived ones and branches included, the warehouse it lacks.

    Stock has already given the first company its own while loading its data, so that company is skipped, and a
    second run changes nothing.
    """
    companies = env['res.company'].with_context(active_test=False).search([])
    # Back to the hook's own context: the archived-company search must not reach the warehouse creation.
    companies.with_env(env)._liwan_ensure_warehouse()
