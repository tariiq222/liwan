# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Sales suites and the goods flows when nothing is delivered (see ``sales_modes.py``)."""
from .sales_modes import generate

GENERATED = generate(globals(), 'none', 'ordered')
