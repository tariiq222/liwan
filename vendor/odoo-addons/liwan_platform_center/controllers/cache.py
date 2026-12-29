# Part of Odoo. See LICENSE file for full copyright and licensing details.
from functools import wraps

from odoo.http import request


def no_store(func):
    """Do not retain staff identity or grants, including handled authorization refusals."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        request.future_response.headers['Cache-Control'] = 'no-store'
        return func(*args, **kwargs)
    return wrapper
