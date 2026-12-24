# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The account fence: vendor support adds no person and changes no account, role or membership of the customer.

``LiwanAccountFence.create/write/unlink`` sit under every write surface (routes, stock side effects, background code)
instead of beside each method. A model that holds account identity declares it next to its fields, in the addon that
owns it, and the fence only reads the declaration:

* ``_liwan_account_fields``: the fields that are account identity, or ``ALL_FIELDS`` when every row is.
* ``_liwan_account_owner``: the ``res.users`` field naming the account a row belongs to, when its holder may change it.
* ``_liwan_concerns_other_account``: the model's own answer, for what the two attributes cannot say.
* ``_liwan_account_exempt``: why a model of the access or sign-in tables holds nothing to protect.

The acting identity is ``env.uid``, so ``sudo()`` changes nothing. The superuser identity (installs, upgrades,
provisioning, crons) and a request without a user are never fenced. Raw SQL is out of reach: a method that changes
identity that way calls ``liwan.access.service._liwan_require_account_administrator`` itself.
"""
from odoo import api, models
from odoo.fields import Command

ALL_FIELDS = object()


class LiwanAccountFence(models.AbstractModel):
    """Why these three stock methods are overridden on ``base`` (R9): Odoo has no hook every ORM write passes through
    that can refuse by the changed values and still sees the caller under ``sudo()`` (access rights and record rules
    are skipped there), and stock changes accounts that way from employees, applicants and companies.
    """
    _inherit = 'base'

    _liwan_account_fields = None
    _liwan_account_owner = None
    _liwan_account_exempt = None

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        # After the insert, once defaults and inverse fields are known; the caller's savepoint takes the rows back.
        if self._liwan_account_fields is not None:
            records._liwan_fence_accounts()
        return records

    def write(self, vals):
        if self._liwan_account_fields is not None:
            self._liwan_fence_accounts(vals)
        return super().write(vals)

    def unlink(self):
        if self._liwan_account_fields is not None:
            self._liwan_fence_accounts()
        return super().unlink()

    def _liwan_fence_accounts(self, vals=None):
        """Refuse vendor support a change of another account: writing VALS, or creating or deleting these rows."""
        if not self.env.uid or self.env.user._is_superuser():
            return
        service = self.env['liwan.access.service']
        if not service._liwan_is_vendor_support(self.env.user):
            return
        for record in self.with_context(active_test=False):
            changes = record._liwan_account_changes(vals)
            if changes and record._liwan_concerns_other_account(changes):
                service._liwan_require_account_administrator()

    def _liwan_concerns_other_account(self, changes):
        """Whether CHANGES (see ``_liwan_account_changes``) of this row touch an account other than the caller's own."""
        self.ensure_one()
        owner = self._liwan_account_owner
        return owner is None or bool((self[owner] | changes.get(owner, self[owner])) - self.env.user)

    def _liwan_account_changes(self, vals=None):
        """The declared fields whose value really changes on this row: ``{name: change}``.

        The change of a relational field is the records it gains and loses, of any other field its new value. Without
        VALS the row is created or deleted: what differs from the default counts, or the row itself for ``ALL_FIELDS``.
        """
        self.ensure_one()
        declared = self._liwan_account_fields
        if vals is None:
            if declared is ALL_FIELDS:
                return {'id': self.id}
            names = declared
        else:
            names = [name for name in vals if name in self._fields and (declared is ALL_FIELDS or name in declared)]
        changes = {}
        for name in names:
            field = self._fields[name]
            if vals is None:
                before = self._liwan_field_value(field, field.default(self) if field.default else None)
                after = self[name]
            elif field.compute and not field.store and not field.related:
                # Such a field does not read back what its inverse sets (a password reads empty), so it always changes.
                changes[name] = vals[name]
                continue
            else:
                before, after = self[name], self._liwan_field_value(field, vals[name])
            if field.relational:
                changed = (before | after) - (before & after)
                if changed:
                    changes[name] = changed
            elif (before or False) != (after or False):
                changes[name] = after
        return changes

    def _liwan_field_value(self, field, value):
        """What FIELD of this row holds once VALUE is written, in the record format."""
        if field.type not in ('one2many', 'many2many'):
            return field.convert_to_record(field.convert_to_cache(value, self), self)
        linked = self[field.name]
        if value is None or value is False:
            return linked.browse()
        if isinstance(value, models.BaseModel):
            return linked.browse(value.ids)
        # The same reading of ids and commands as the stock x2many write.
        if isinstance(value, tuple) or (value and not isinstance(value[0], (list, tuple))):
            return linked.browse(value)
        for command in value:
            if command[0] == Command.CREATE:
                linked |= linked.new(command[2])
            elif command[0] in (Command.DELETE, Command.UNLINK):
                linked -= linked.browse(command[1])
            elif command[0] == Command.LINK:
                linked |= linked.browse(command[1])
            elif command[0] == Command.CLEAR:
                linked = linked.browse()
            elif command[0] == Command.SET:
                linked = linked.browse(command[2])
        return linked
