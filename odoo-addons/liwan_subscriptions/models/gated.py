# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api

from . import gate
from .errors import forbidden


class GatedMixin:
    """Rows of a child model are created, changed and deleted only inside ``gate.opened`` by the methods of this addon."""

    # Without it the instances of a model that uses this class have another layout than those of a model class that extends
    # the model, and the registry cannot combine the two.
    __slots__ = ()

    @api.model_create_multi
    def create(self, vals_list):
        if not gate.is_open_for_create(self._name):
            forbidden(f'{self._description} rows are written by the subscription actions only')
        return super().create(vals_list)

    def write(self, vals):
        if not gate.is_open(self):
            forbidden(f'{self._description} rows are written by the subscription actions only')
        return super().write(vals)

    def unlink(self):
        if not gate.is_open(self):
            forbidden(f'{self._description} rows are written by the subscription actions only')
        return super().unlink()
