# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The approval fence: vendor support does not decide who approves the customer's work, up to what limit, or how far
other people's roles reach, unless the customer's own administrator allows it.

The three overrides of ``account_fence`` ask it for every ORM write. The addon that owns a setting declares it next to
its fields:

* ``_liwan_approval_fields``: the protected fields, or ``ALL_FIELDS`` when every row is one. Several addons may declare
  one model: the declarations add up.
* ``_liwan_approval_baseline``: the value a field takes when nobody chooses it, where that is not its default.
* ``_liwan_approval_matters``: the model's own answer, for a shared model only some of whose rows matter.
* ``_liwan_approval_company``: the company a row belongs to, where it is not ``company_id``.
* ``_liwan_approval_exempt``: why a settings model holds nothing to protect.

``liwan.access.service._liwan_support_changes_approvals`` refuses the change, or records it while the switch is on.
"""
from odoo import api, fields, models

from .account_fence import ALL_FIELDS

AUDITED_SCALARS = (bool, int, float, str)
LONG_TEXT_TYPES = frozenset({'text', 'html'})


class LiwanApprovalFence(models.AbstractModel):
    _inherit = 'base'

    _liwan_approval_fields = None
    _liwan_approval_exempt = None

    @api.model
    def _liwan_approval_declared(self):
        """What every addon declares on this model, together: a class attribute alone would keep the last one only."""
        declared = [vars(cls).get('_liwan_approval_fields') for cls in type(self).__mro__]
        if ALL_FIELDS in declared:
            return ALL_FIELDS
        return frozenset().union(*(names for names in declared if names is not None))

    def _liwan_approval_baseline(self, name):
        """The value the field NAME of this row takes when nobody chooses it: a create that carries it names nobody."""
        return self._liwan_field_default(name)

    def _liwan_approval_matters(self, changes):
        """Whether CHANGES (``{name: (before, after)}``) of this row decide an approval or widen what a role reaches."""
        return True

    def _liwan_approval_company(self):
        """The company this row belongs to, which the access log names; empty when it belongs to none."""
        if self._name == 'res.company':
            return self
        return self.company_id if 'company_id' in self._fields else self.env['res.company']

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Refuse vendor support, the caller, a change of an approval setting, or record it while the switch is on."""
        if self._liwan_approval_fields is None:
            return
        for record in self.with_context(active_test=False):
            changes = record._liwan_approval_changes(vals)
            if not changes or not record._liwan_approval_matters(changes):
                continue
            before, after = (
                {name: record._liwan_audited_value(name, change[side]) for name, change in changes.items()} for side in (0, 1)
            )
            if vals is None:
                before, after = (after, None) if deleted else (None, after)
            self.env['liwan.access.service']._liwan_support_changes_approvals(record, before, after)

    def _liwan_approval_changes(self, vals):
        """The protected fields VALS changes on this row, or that its create or delete carries: ``{name: (before, after)}``.

        Support adding or removing only itself is left out: it hands nothing to anyone else, and support never decides.
        """
        self.ensure_one()
        declared = self._liwan_approval_declared()
        changes = self._liwan_declared_changes(declared, vals, self._liwan_approval_baseline)
        if vals is None and declared is ALL_FIELDS:
            # The row is the change; the values it carries say in the access log what it decides.
            changes.update(self._liwan_declared_changes(self._liwan_entered_fields(), vals, self._liwan_approval_baseline))
        return {
            name: (before, after) for name, (before, after) in changes.items()
            if self._fields[name].comodel_name != 'res.users' or before is None
            or self._liwan_changed_records(before, after) != self.env.user
        }

    @api.model
    def _liwan_entered_fields(self):
        """The fields of a row that somebody enters; the lines of a one2many are rows of their own."""
        return frozenset(
            name for name, field in self._fields.items()
            if field.store and not field.compute and field.type != 'one2many' and name not in models.MAGIC_COLUMNS
        )

    @api.model
    def _liwan_audited_value(self, name, value):
        """VALUE of the field NAME as the access log keeps it: ids for relations, plain scalars, null for anything long."""
        field = self._fields[name]
        if isinstance(value, models.BaseModel):
            return (value.id or None) if field.type == 'many2one' else value.ids
        if field.type == 'date':
            return fields.Date.to_string(value)
        if field.type == 'datetime':
            return fields.Datetime.to_string(value)
        if field.type in LONG_TEXT_TYPES or not (field.store or field.related) or not isinstance(value, AUDITED_SCALARS):
            return None
        return value
