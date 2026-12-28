# Part of Odoo. See LICENSE file for full copyright and licensing details.
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

SUBJECT_FIELD = 'liwan_platform_actor_subject'


def _reject_subject_input(values):
    if SUBJECT_FIELD in values:
        msg = 'platform_actor_subject_is_server_assigned_and_immutable'
        raise ValidationError(msg)


class LiwanPlatformResUsers(models.Model):
    _inherit = 'res.users'

    # No field default: Odoo initializes a new column with one default for ALL existing rows.
    # default_get assigns new accounts individually; init assigns the existing accounts before NOT NULL is enforced.
    liwan_platform_actor_subject = fields.Char(
        required=True, readonly=True, copy=False, groups='base.group_system',
    )

    _platform_actor_subject_unique = models.Constraint(
        'UNIQUE(liwan_platform_actor_subject)', 'platform_actor_subject_must_be_unique',
    )

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + [SUBJECT_FIELD]

    @api.model
    def default_get(self, fields_list):
        # Neither context defaults nor ir.default may choose the identity, including through protected account creation.
        values = super().default_get([name for name in fields_list if name != SUBJECT_FIELD])
        if SUBJECT_FIELD in fields_list:
            values[SUBJECT_FIELD] = str(uuid4())
        return values

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            _reject_subject_input(values)
        return super().create(vals_list)

    def write(self, vals):
        _reject_subject_input(vals)
        return super().write(vals)

    @api.model
    def _liwan_access_create(self, vals, capability='access.users.grant'):
        # The foundation's protected helper starts super() below this extension's create override.
        _reject_subject_input(vals)
        return super()._liwan_access_create(vals, capability=capability)

    def _liwan_access_write(self, vals, capability):
        _reject_subject_input(vals)
        return super()._liwan_access_write(vals, capability)

    @api.private
    def init(self):
        super().init()
        self._liwan_initialize_platform_subjects()

    @api.model
    def _liwan_initialize_platform_subjects(self):
        # Registry initialization and migrations already run as the superuser. No user-callable context flag elevates it.
        if not self.env.is_superuser():
            msg = 'platform_actor_subject_initialization_requires_superuser'
            raise AccessError(msg)
        for user in self.with_context(active_test=False).search([(SUBJECT_FIELD, '=', False)]):
            # Assign only uninitialized records; later upgrades and restored databases retain their original subjects.
            super(LiwanPlatformResUsers, user).write({SUBJECT_FIELD: str(uuid4())})
