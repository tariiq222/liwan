# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The payment reminder part of the Finance settings wire shape (``payment_reminders_enabled``, ``payment_reminder_offsets``)."""
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.payment_reminder import (
    DEFAULT_OFFSETS,
    ENABLED_KEY,
    MAX_STEPS,
    OFFSET_MAX,
    OFFSET_MIN,
    OFFSETS_KEY,
    stored_offsets,
)

REMINDER_KEYS = (ENABLED_KEY, OFFSETS_KEY)


def dump_payment_reminders(row):
    """The schedule of settings ``row``; the defaults for a company without a record."""
    if not row:
        return {ENABLED_KEY: False, OFFSETS_KEY: list(DEFAULT_OFFSETS)}
    return {ENABLED_KEY: row[ENABLED_KEY], OFFSETS_KEY: stored_offsets(row)}


def _parse_offsets(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        raise ApiError(422, 'invalid', f'{OFFSETS_KEY} must list 1 to {MAX_STEPS} days', field=OFFSETS_KEY)
    for value in raw:
        if type(value) is not int or not OFFSET_MIN <= value <= OFFSET_MAX:
            raise ApiError(
                422, 'invalid', f'{OFFSETS_KEY} holds whole days from {OFFSET_MIN} to {OFFSET_MAX}', field=OFFSETS_KEY,
            )
    if len(set(raw)) != len(raw):
        raise ApiError(422, 'invalid', f'{OFFSETS_KEY} lists each day once', field=OFFSETS_KEY)
    return sorted(raw)


def parse_payment_reminders(payload):
    """``{key: value}`` of the reminder keys present in ``payload``, validated; offsets come back sorted."""
    reminders = {}
    if ENABLED_KEY in payload:
        if not isinstance(payload[ENABLED_KEY], bool):
            raise ApiError(422, 'invalid', f'{ENABLED_KEY} must be true or false', field=ENABLED_KEY)
        reminders[ENABLED_KEY] = payload[ENABLED_KEY]
    if OFFSETS_KEY in payload:
        reminders[OFFSETS_KEY] = _parse_offsets(payload[OFFSETS_KEY])
    return reminders
