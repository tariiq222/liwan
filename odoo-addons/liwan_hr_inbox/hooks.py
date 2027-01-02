# Part of Odoo. See LICENSE file for full copyright and licensing details.


def post_init_hook(env):
    """The agents HR owns from now on lose the shifts the inbox stored for them."""
    env['liwan.inbox.agent']._liwan_purge_hr_owned_shifts()
