# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_record,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inbox.controllers.helpers import (
    check_fields,
    find_ids,
    holds,
    no_content,
    parse_ids,
    parse_text,
    reject,
    unique_as_invalid,
)
from odoo.addons.liwan_inbox.models.access_service import (
    CAMPAIGNS,
    MANAGE_AUTOMATION,
    MANAGE_CHANNELS,
    MANAGE_FLOWS,
    MANAGE_SETTINGS,
    READ,
)
from odoo.addons.liwan_inbox.models.constants import AUTOMATION_FEATURE, FLOWS_FEATURE
from odoo.addons.liwan_inbox.models.presets import PRESETS
from odoo.addons.liwan_inbox.models.settings import (
    ALERT_OFF_MINUTES,
    ASSIGNMENT_POLICIES,
    MANUAL_ASSIGNMENT,
    MAX_ALERT_MINUTES,
    MAX_AUTO_CLOSE_HOURS,
    MAX_RETENTION_MONTHS,
    MIN_REPORT_RETENTION_MONTHS,
    UNAVAILABLE_RELEASES,
    VISIBILITY_POLICIES,
)
from odoo.addons.liwan_inbox.serializers.settings import (
    dump_canned_reply,
    dump_department,
    dump_preset_preview,
    dump_settings,
    dump_tag,
)

SETTINGS_FIELDS = {
    'visibility_policy', 'auto_close_hours', 'retention_months', 'assignment_policy', 'first_response_alert_minutes',
    'report_retention_months', 'agent_shifts_enabled', 'unavailable_release',
}
# These two settings only act while the automation feature is writable (the assignment and first-response crons);
# turning one off (the value each takes at its model default) stays possible without the feature.
AUTOMATION_SETTINGS = {'assignment_policy': MANUAL_ASSIGNMENT, 'first_response_alert_minutes': ALERT_OFF_MINUTES}


def list_page(model, dump):
    limit, offset = parse_page(request.httprequest.args)
    Model = request.env[model]
    return {'items': [dump(r) for r in Model.search([], limit=limit, offset=offset)], 'total': Model.search_count([])}


def parse_settings(payload):
    check_fields(payload, SETTINGS_FIELDS)
    values = dict(payload)
    policy = values.get('visibility_policy')
    if 'visibility_policy' in values and policy not in dict(VISIBILITY_POLICIES):
        reject(f'visibility_policy must be one of {[key for key, _ in VISIBILITY_POLICIES]}', 'visibility_policy')
    if 'assignment_policy' in values and values['assignment_policy'] not in dict(ASSIGNMENT_POLICIES):
        reject(f'assignment_policy must be one of {[key for key, _ in ASSIGNMENT_POLICIES]}', 'assignment_policy')
    if 'unavailable_release' in values and values['unavailable_release'] not in dict(UNAVAILABLE_RELEASES):
        reject(f'unavailable_release must be one of {[key for key, _ in UNAVAILABLE_RELEASES]}', 'unavailable_release')
    if 'agent_shifts_enabled' in values and not isinstance(values['agent_shifts_enabled'], bool):
        reject('agent_shifts_enabled must be true or false', 'agent_shifts_enabled')
    for key, low, high in (
        ('auto_close_hours', 0, MAX_AUTO_CLOSE_HOURS), ('retention_months', 1, MAX_RETENTION_MONTHS),
        ('first_response_alert_minutes', 0, MAX_ALERT_MINUTES), ('report_retention_months', MIN_REPORT_RETENTION_MONTHS, MAX_RETENTION_MONTHS),
    ):
        if key in values and not (
            isinstance(values[key], int) and not isinstance(values[key], bool) and low <= values[key] <= high
        ):
            reject(f'{key} must be an integer between {low} and {high}', key)
    return values


def parse_department(payload, partial=False):
    check_fields(
        payload,
        {'name', 'member_ids', 'assignment_policy'},
        required=() if partial else ('name', 'member_ids', 'assignment_policy'),
    )
    values = {}
    if 'name' in payload:
        values['name'] = parse_text(payload, 'name', 128)
    if 'member_ids' in payload:
        members = find_ids('res.users', parse_ids(payload['member_ids'], 'member_ids'), 'member_ids')
        if not all(members.mapped('active')):
            reject('member_ids must name active users', 'member_ids')
        values['member_ids'] = [(6, 0, members.ids)]
    if 'assignment_policy' in payload:
        policy = payload['assignment_policy']
        if policy is None:
            values['assignment_policy'] = False
        elif isinstance(policy, str) and policy in dict(ASSIGNMENT_POLICIES):
            values['assignment_policy'] = policy
        else:
            reject(f'assignment_policy must be one of {[key for key, _ in ASSIGNMENT_POLICIES]} or null', 'assignment_policy')
    return values


class SettingsController(http.Controller):

    @http.route('/api/v1/settings/inbox', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_SETTINGS)
    def get_settings(self, **_):
        return dump_settings(request.env['liwan.inbox.settings']._liwan_read_for_company())

    @http.route('/api/v1/settings/inbox', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def patch_settings(self, **payload):
        settings = request.env['liwan.inbox.settings']._get_for_company()
        values = parse_settings(payload)
        if any(key in values and values[key] not in (settings[key], off) for key, off in AUTOMATION_SETTINGS.items()):
            request.env['liwan.entitlement.service'].require(AUTOMATION_FEATURE)
        settings.write(values)
        return dump_settings(settings)

    @http.route('/api/v1/settings/inbox/presets/<string:key>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_SETTINGS)
    def preview_preset(self, key, **_):
        if key not in PRESETS:
            raise ApiError(404, 'not_found', 'preset does not exist')
        return dump_preset_preview(key, request.env['liwan.inbox.settings']._liwan_read_for_company()._liwan_preset_preview(key))

    @http.route('/api/v1/settings/inbox/presets/<string:key>', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def apply_preset(self, key, **_):
        if key not in PRESETS:
            raise ApiError(404, 'not_found', 'preset does not exist')
        settings = request.env['liwan.inbox.settings']._get_for_company()
        automation = holds(MANAGE_AUTOMATION, request.env.company)
        flows = holds(MANAGE_FLOWS, request.env.company) and request.env['liwan.entitlement.service']._liwan_feature_write(FLOWS_FEATURE)
        return dump_settings(settings._liwan_apply_preset(key, automation=automation, flows=flows))

    # departments

    @http.route('/api/v1/inbox/departments', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(READ, MANAGE_SETTINGS, MANAGE_AUTOMATION, MANAGE_CHANNELS, match='any')
    def list_departments(self, **_):
        """The departments to pick from; a channel manager reads them for the channel form and writes none.

        A channel-only role needs the id and name, not the staff list: the member references are returned only to a
        reader with a settings, automation or conversation right.
        """
        include_members = any(
            holds(capability, request.env.company) for capability in (READ, MANAGE_SETTINGS, MANAGE_AUTOMATION)
        )
        return list_page(
            'liwan.inbox.department', lambda department: dump_department(department, members=include_members),
        )

    @http.route('/api/v1/inbox/departments', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def create_department(self, **payload):
        values = parse_department(payload)
        if values.get('assignment_policy') not in (None, False, MANUAL_ASSIGNMENT):
            request.env['liwan.entitlement.service'].require(AUTOMATION_FEATURE)
        with unique_as_invalid('name', 'a department with this name exists', 'inbox_department_name_taken'):
            department = request.env['liwan.inbox.department'].create(values)
        return dump_department(department)

    @http.route('/api/v1/inbox/departments/<int:department_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def patch_department(self, department_id, **payload):
        department = get_record('liwan.inbox.department', department_id)
        values = parse_department(payload, partial=True)
        if 'assignment_policy' in values and values['assignment_policy'] not in (department.assignment_policy, False, MANUAL_ASSIGNMENT):
            request.env['liwan.entitlement.service'].require(AUTOMATION_FEATURE)
        with unique_as_invalid('name', 'a department with this name exists', 'inbox_department_name_taken'):
            department.write(values)
        return dump_department(department)

    @http.route('/api/v1/inbox/departments/<int:department_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def delete_department(self, department_id, **_):
        get_record('liwan.inbox.department', department_id).unlink()
        return no_content()

    # tags

    @http.route('/api/v1/inbox/tags', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(READ, MANAGE_SETTINGS, MANAGE_AUTOMATION, CAMPAIGNS, match='any')
    def list_tags(self, **_):
        return list_page('liwan.inbox.tag', dump_tag)

    @http.route('/api/v1/inbox/tags', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def create_tag(self, **payload):
        check_fields(payload, {'name'}, required=('name',))
        with unique_as_invalid('name', 'a tag with this name exists', 'inbox_tag_name_taken'):
            tag = request.env['liwan.inbox.tag'].create({'name': parse_text(payload, 'name', 64)})
        return dump_tag(tag)

    @http.route('/api/v1/inbox/tags/<int:tag_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def patch_tag(self, tag_id, **payload):
        tag = get_record('liwan.inbox.tag', tag_id)
        check_fields(payload, {'name'}, required=('name',))
        with unique_as_invalid('name', 'a tag with this name exists', 'inbox_tag_name_taken'):
            tag.write({'name': parse_text(payload, 'name', 64)})
        return dump_tag(tag)

    @http.route('/api/v1/inbox/tags/<int:tag_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def delete_tag(self, tag_id, **_):
        get_record('liwan.inbox.tag', tag_id).unlink()
        return no_content()

    # canned replies (the read side is in conversations.py)

    @http.route('/api/v1/inbox/canned-replies', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def create_canned_reply(self, **payload):
        values = self._parse_canned(payload, required=True)
        with unique_as_invalid('shortcut', 'a canned reply with this shortcut exists', 'inbox_shortcut_taken'):
            reply = request.env['liwan.inbox.canned.reply'].create(values)
        return dump_canned_reply(reply)

    @http.route('/api/v1/inbox/canned-replies/<int:reply_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def patch_canned_reply(self, reply_id, **payload):
        reply = get_record('liwan.inbox.canned.reply', reply_id)
        values = self._parse_canned(payload, required=False)
        with unique_as_invalid('shortcut', 'a canned reply with this shortcut exists', 'inbox_shortcut_taken'):
            reply.write(values)
        return dump_canned_reply(reply)

    @http.route('/api/v1/inbox/canned-replies/<int:reply_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_SETTINGS)
    def delete_canned_reply(self, reply_id, **_):
        get_record('liwan.inbox.canned.reply', reply_id).unlink()
        return no_content()

    @staticmethod
    def _parse_canned(payload, required):
        check_fields(payload, {'shortcut', 'body'}, required=('shortcut', 'body') if required else ())
        limits = {'shortcut': 32, 'body': 4096}
        return {key: parse_text(payload, key, limits[key]) for key in payload}
