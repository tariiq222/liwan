# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models
from odoo.exceptions import UserError
from odoo.fields import Domain

from . import secret_box


class LiwanOSSealedMixin(models.AbstractModel):
    _name = 'liwan.sealed.mixin'
    _description = 'LiwanOS encrypted secret fields'

    # Each owning model declares the purpose of each stored ciphertext field.
    _liwan_sealed_fields = {}


def label_legacy_secrets(model):
    """Post-upgrade only: authenticate stored secrets before labelling old Fernet tokens."""
    fields = model._liwan_sealed_fields
    domain = Domain.OR(Domain(field, '!=', False) for field in fields)
    for record in model.with_context(active_test=False).search_fetch(domain, tuple(fields)):
        labels = {}
        for field, purpose in fields.items():
            token = record[field]
            if not token:
                continue
            labelled = token if '.' in token else f'k1.{token}'
            try:
                secret_box.decrypt(record.env, purpose, labelled)
            except UserError:
                raise RuntimeError(
                    f'Cannot verify {model._name}.{field} on record {record.id}. Check the database UUID and set '
                    f'{secret_box.KEYS_ENV} to include the original master key as k1 for unlabelled secrets; '
                    f'{secret_box.KEY_ID_ENV} must name an entry in the ring.',
                ) from None
            if labelled != token:
                labels[field] = labelled
        if labels:
            record.write(labels)
