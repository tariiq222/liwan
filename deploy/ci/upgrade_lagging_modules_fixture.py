# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Piped into `odoo-bin shell` on the baseline database: leave one stock and one OCA module behind their manifest version.

Neither module ships a `migrations/` directory, so only `-u base` (every installed module) raises them; the upgrade smoke
then fails if the release upgrade left either one behind, the way a tenant that the cron schema gate would skip looks."""
import os
import sys

from odoo.modules.module import get_module_path

LAGGING_VERSION = '0.0.1'
AUTHORS = {'stock': 'Odoo S.A.', 'oca': 'Odoo Community Association (OCA)'}


def first_without_migrations(env, author):
    """The first installed module of ``author`` (base excluded) whose directory holds no `migrations/` folder."""
    modules = env['ir.module.module'].search(
        [('state', '=', 'installed'), ('name', '!=', 'base'), ('author', 'ilike', author)], order='name')
    for module in modules:
        path = get_module_path(module.name)
        if path and not os.path.isdir(os.path.join(path, 'migrations')):
            return module
    message = f'no installed module by {author} without migrations to leave behind'
    raise AssertionError(message)


env = globals()['env']  # Odoo shell injects the operator environment.
if not env.su or env.cr.dbname != 'liwan_ci_upgrade_scratch':
    message = 'The lagging-modules fixture requires the isolated CI upgrade database'
    raise RuntimeError(message)
names = {}
for kind, author in AUTHORS.items():
    module = first_without_migrations(env, author)
    module.write({'latest_version': LAGGING_VERSION})
    names[kind] = module.name
env.cr.commit()
sys.stdout.write(f'UPGRADE_LAGGING_MODULES_OK stock={names["stock"]} oca={names["oca"]}\n')
