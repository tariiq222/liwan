# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_payments.models.payments_settings import set_sale_parameters
from odoo.addons.payment import reset_payment_provider, setup_provider


def post_init_hook(env):
    set_sale_parameters(env)
    setup_provider(env, 'moyasar')


def uninstall_hook(env):
    reset_payment_provider(env, 'moyasar')
