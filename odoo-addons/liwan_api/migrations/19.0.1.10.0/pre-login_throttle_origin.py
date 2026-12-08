# Part of Odoo. See LICENSE file for full copyright and licensing details.


def migrate(cr, version):
    """The sign-in counter is now one per account and origin. A counter lives a day at most, so the per-account rows
    are dropped instead of being given a made-up origin, and the one-per-account constraint goes with them."""
    if not version:
        return
    cr.execute('DELETE FROM liwan_login_throttle')
    cr.execute('ALTER TABLE liwan_login_throttle DROP CONSTRAINT IF EXISTS liwan_login_throttle_key_unique')
