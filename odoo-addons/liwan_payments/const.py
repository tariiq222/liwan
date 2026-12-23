# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.payment.const import SENSITIVE_KEYS as PAYMENT_SENSITIVE_KEYS

# Stock Paymob logs its token request (``api_key``) and response (``token``) through the payment
# logger, whose filter masks only these keys. Added here, the same way stock Stripe adds its own.
SENSITIVE_KEYS = {'api_key', 'token'}
PAYMENT_SENSITIVE_KEYS.update(SENSITIVE_KEYS)

# The context key under which a request authenticates with a secret key that is not stored yet (``_liwan_moyasar_check_key``).
CANDIDATE_KEY = 'liwan_moyasar_candidate_key'
# The context key that carries the stored secret key as committed now, read on a cursor of its own: a request sent from a
# transaction that began before a key change (``_liwan_charge_gateway``) must not sign with the key it still caches.
COMMITTED_KEY = 'liwan_moyasar_committed_key'
# The context key that carries a validated new secret key as a fallback: a request the gateway refuses for the stored key
# (HTTP 401 or 403) is sent once more with it (``_liwan_moyasar_call``). Used while the stored key is being replaced.
REPLACEMENT_KEY = 'liwan_moyasar_replacement_key'
