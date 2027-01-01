# Part of Odoo. See LICENSE file for full copyright and licensing details.


def migrate(cr, version):
    """A sector applied before the upgrade counts as having its automation, so none of it is created again."""
    if not version:
        return
    cr.execute('UPDATE liwan_inbox_applied_preset SET automation_created = TRUE WHERE automation_created IS NULL')
