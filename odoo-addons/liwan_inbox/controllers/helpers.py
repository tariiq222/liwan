# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Request parsing shared by the inbox controllers."""
import re
from contextlib import contextmanager

from psycopg2.errors import UniqueViolation
from werkzeug.exceptions import abort

from odoo.exceptions import LockError, MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    error_response,
    parse_positive_int,
)
from odoo.addons.liwan_api.serializers.attachment import MAX_ENCODED_CHARS
from odoo.addons.liwan_inbox.models.access_service import REPLY
from odoo.addons.liwan_inbox.models.constants import TEAM_FEATURE

PROVIDER_ID = re.compile(r'^\d{5,32}$')
CONVERSATION_STATES = ('open', 'pending', 'resolved', 'closed')
# The JSON beside the base64 file of an upload body: its name and its other short fields.
UPLOAD_ENVELOPE_BYTES = 64 * 1024
# `media_rules` allows no file larger than the attachment maximum.
MAX_UPLOAD_BODY_BYTES = MAX_ENCODED_CHARS + UPLOAD_ENVELOPE_BYTES


def reject(message, field=None, reason=None):
    """Answer 422 `invalid` naming `field`; `reason` is the locale key the UI shows instead of the English text."""
    raise ApiError(422, 'invalid', message, field=field, details={'reason': reason} if reason else None)


def refuse_larger_body(maximum, message):
    """The body of an upload route's `max_content_length` callable; returns `maximum`.

    Odoo reads a JSON body before any handler runs, so a larger declared body is refused here, unread.
    """
    if (request.httprequest.content_length or 0) > maximum:
        abort(error_response(413, 'payload_too_large', message))
    return maximum


def media_upload_body_limit(_controller):
    return refuse_larger_body(MAX_UPLOAD_BODY_BYTES, 'the file is too large for WhatsApp')


def check_fields(payload, allowed, required=()):
    """Reject unknown and missing keys of a JSON body with a 422 naming the field."""
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        reject(f'field {unknown[0]!r} is not accepted', unknown[0])
    missing = [key for key in required if key not in payload]
    if missing:
        reject(f'field {missing[0]!r} is required', missing[0])
    if not payload:
        reject('no fields to update')


def parse_text(payload, key, maximum, minimum=1):
    value = payload[key].strip() if isinstance(payload[key], str) else None
    if value is None or not minimum <= len(value) <= maximum:
        reject(f'{key} must be a string of {minimum} to {maximum} characters', key)
    return value


def parse_provider_id(payload, key):
    value = payload[key]
    if not isinstance(value, str) or not PROVIDER_ID.match(value):
        reject(f'{key} must be 5 to 32 digits', key)
    return value


def parse_ids(value, field):
    if not isinstance(value, list):
        reject(f'{field} must be a list of ids', field)
    return sorted({parse_positive_int(item, field) for item in value})


def find_ids(model, ids, field, company=None):
    """The records of `model` with `ids` that the caller sees (of `company` only, when given); 422 when any is missing."""
    records = request.env[model].search([('id', 'in', ids), *([('company_id', '=', company.id)] if company else [])])
    if len(records) != len(ids):
        reject(f'{field} names a record that does not exist', field)
    return records


def find_one(model, record_id, field, company=None):
    return find_ids(model, [parse_positive_int(record_id, field)], field, company)


def find_agent(user_id, field, company=None):
    """The id of an active user who can reply in `company` (default: the current one); 422 otherwise."""
    user = find_one('res.users', user_id, field)
    service = request.env['liwan.access.service']
    if not user.active or not service._liwan_has_capability(user, REPLY, company=company or request.env.company):
        reject(f'{field} must be an active agent who can reply', field)
    return user.id


def require_team_module(linked_id, current_id):
    """403 `feature_not_included` when a request names a team, or the assignee of a rule, other than the stored one while the
    team module is off.

    Clearing the link, or sending the stored one back, never needs the module.
    """
    if linked_id and linked_id != current_id:
        request.env['liwan.entitlement.service'].require(TEAM_FEATURE)


def not_found():
    return MissingError(request.env._('Record does not exist'))


@contextmanager
def unique_as_invalid(field, message, reason):
    """Turn a unique-constraint violation raised by the writes inside the block into a 422."""
    try:
        with request.env.cr.savepoint():
            yield
            request.env.flush_all()
    except UniqueViolation:
        reject(message, field, reason)


def visible_conversation(conversation_id):
    conversation = request.env['liwan.inbox.conversation']._liwan_search_visible(
        [('id', '=', conversation_id)], limit=1,
    )
    if not conversation:
        raise not_found()
    return conversation


def lock_conversation(conversation, busy_code):
    """The row lock of a conversation a request is about to change; 409 `busy_code` when another request holds it.

    A row another transaction holds is skipped, never waited for. The caller's cached copy of the row is dropped, so
    whatever it reads next is the row as the lock left it."""
    try:
        conversation.lock_for_update(allow_referencing=True)
    except LockError:
        raise ApiError(409, busy_code, 'the conversation is being updated') from None
    conversation.invalidate_recordset()


def require_kind(channel, kind):
    """422 `inbox_channel_kind_unsupported` when a route serves one provider and `channel` is another."""
    if channel.kind != kind:
        reject(f'this route serves {kind} channels only', reason='inbox_channel_kind_unsupported')


def get_channel(channel_id, *capabilities):
    """A channel of a company where the caller holds one of `capabilities`; any other channel is a plain 404.

    Channels bypass liwan_core's company fence (they carry `owner_company_id`), so the capability is
    checked here against the channel's own company, not the pinned request company set.
    """
    channel = request.env['liwan.inbox.channel'].search([('id', '=', channel_id)], limit=1)
    if not channel or not any(holds(capability, channel.owner_company_id) for capability in capabilities):
        raise not_found()
    return channel


def holds(capability, company):
    return request.env['liwan.access.service']._liwan_has_capability(request.env.user, capability, company=company)


def visible_message(message_id):
    message = request.env['liwan.inbox.message'].search([('id', '=', message_id)], limit=1)
    if not message:
        raise not_found()
    visible_conversation(message.conversation_id.id)
    return message


def require_in_working_company(*capabilities):
    """403 unless the caller holds one of `capabilities` in the working company, whose settings the route serves.

    The route gate admits a session whose grant is in a branch only.
    """
    if not any(holds(capability, request.env.company) for capability in capabilities):
        raise ApiError(403, 'forbidden', f'{" or ".join(capabilities)} capability is required in the current company')


def no_content():
    return request.make_json_response('', status=204)


def whatsapp_channel(channel_id, *capabilities):
    """The channel the caller reaches with one of `capabilities`; 422 when it is not a WhatsApp one.

    A catalog, a catalog item and an order are WhatsApp commerce: none of them can be reached through a TikTok channel.
    """
    channel = get_channel(channel_id, *capabilities)
    require_kind(channel, 'whatsapp')
    return channel


def whatsapp_conversation(conversation_id):
    """The conversation the caller may see; 422 when its channel is not a WhatsApp one."""
    conversation = visible_conversation(conversation_id)
    require_kind(conversation.channel_id, 'whatsapp')
    return conversation


def require_whatsapp_catalog(catalog):
    """Refuse a catalog whose WhatsApp account resolves to a channel of another kind."""
    for channel in catalog._liwan_channels():
        require_kind(channel, 'whatsapp')
    return catalog
