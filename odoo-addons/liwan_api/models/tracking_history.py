# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one elevated read of tracked changes. ``mail`` declares ``mail.message.tracking_value_ids`` for
``base.group_system`` only, so an application's history or timeline route reads it here, never through its own ``sudo()``.

The foundation does not depend on ``mail``: this service only looks the model up in the registry. A record that has a
message thread proves ``mail`` is installed, and every other record is refused with an explicit error."""
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain

NEWEST_FIRST = 'date desc NULLS LAST, id desc'


def _display(tracking, new):
    return tracking._format_display_value(tracking.field_id.ttype, new=new)[0]


def _change(tracking):
    return {
        'field': tracking.field_id.name,
        'label': tracking.field_id.field_description,
        'old': _display(tracking, new=False),
        'new': _display(tracking, new=True),
    }


def _refuse_elevated(records):
    """Under sudo every record and every field is readable, so a check on ``records`` would prove nothing about the caller."""
    if records.env.su:
        msg = 'tracked changes must be read as a real user'
        raise AccessError(msg)


class LiwanTrackingHistory(models.AbstractModel):
    _name = 'liwan.tracking.history'
    _description = 'LiwanOS tracked changes reader'
    _liwan_scope = 'global'

    def _liwan_elevated_messages(self):
        return self.env['mail.message'].sudo()

    @api.model
    def _liwan_messages(self, records, narrowing_domain, limit, offset):
        """One page of the messages of ``records``, newest first, in the caller's environment, plus the total.

        The caller must be able to read every record. ``narrowing_domain`` may test ``tracking_value_ids``; it only
        narrows the messages of ``records`` and cannot reach another record's."""
        _refuse_elevated(records)
        if 'mail.message' not in self.env or 'message_ids' not in records._fields:
            msg = f'{records._name} has no message thread'
            raise ValueError(msg)
        records.check_access('read')
        domain = Domain('model', '=', records._name) & Domain('res_id', 'in', records.ids) & Domain(narrowing_domain)
        Message = self._liwan_elevated_messages()
        page = Message.search(domain, order=NEWEST_FIRST, limit=limit, offset=offset)
        return records.env['mail.message'].browse(page.ids), Message.search_count(domain)

    def _liwan_tracked_values(self, message):
        """The elevated tracking values of ``message`` whose field the user may read."""
        _refuse_elevated(message)
        elevated = self._liwan_elevated_messages().browse(message.id).with_prefetch(message._prefetch_ids)
        return elevated.tracking_value_ids._filter_has_field_access(message.env)

    @api.model
    def _liwan_changes(self, message):
        """The tracked changes of ``message``, one the caller already reads (from ``_liwan_messages`` or just posted), as
        ``{field, label, old, new}``: those of the fields the user may read."""
        return [_change(tracking) for tracking in self._liwan_tracked_values(message)]
