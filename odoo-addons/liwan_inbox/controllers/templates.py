# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inbox.adapters import errors, media_rules
from odoo.addons.liwan_inbox.controllers.conversation_files import parse_upload
from odoo.addons.liwan_inbox.controllers.helpers import (
    get_channel,
    media_upload_body_limit,
    no_content,
    not_found,
    reject,
    require_kind,
    unique_as_invalid,
)
from odoo.addons.liwan_inbox.controllers.template_parsing import parse_template_write
from odoo.addons.liwan_inbox.models.access_service import (
    CAMPAIGNS,
    MANAGE_CHANNELS,
    MANAGE_FLOWS,
    MANAGE_TEMPLATES,
    READ,
)
from odoo.addons.liwan_inbox.models.constants import WHATSAPP_FEATURE
from odoo.addons.liwan_inbox.models.template import CATEGORIES, STATUSES
from odoo.addons.liwan_inbox.serializers.conversation import dump_attachment, dump_ref
from odoo.addons.liwan_inbox.serializers.settings import dump_template

READ_CAPABILITIES = (READ, MANAGE_TEMPLATES, MANAGE_CHANNELS, CAMPAIGNS)
# Meta accepts one sample file per header kind: a PNG or JPEG image, an MP4 video, a PDF document.
SAMPLE_MIMETYPES = {'image': {'image/png', 'image/jpeg'}, 'video': {'video/mp4'}, 'document': {'application/pdf'}}
MAX_SEARCH = 128


def get_template(template_id, *capabilities):
    """A template whose channel the caller may use with one of `capabilities`; anything else is a plain 404."""
    template = request.env['liwan.inbox.template'].search([('id', '=', template_id)], limit=1)
    if not template:
        raise not_found()
    get_channel(template.channel_id.id, *capabilities)
    require_kind(template.channel_id, 'whatsapp')
    return template


def parse_choice(args, key, choices):
    value = args.get(key)
    if value is not None and value not in dict(choices):
        reject(f'{key} must be one of {sorted(dict(choices))}', key)
    return value


def list_domain(channel, args):
    domain = [('channel_id', '=', channel.id)]
    for key, choices in (('status', STATUSES), ('category', CATEGORIES)):
        value = parse_choice(args, key, choices)
        if value:
            domain.append((key, '=', value))
    query = (args.get('q') or '').strip()
    if len(query) > MAX_SEARCH:
        reject(f'q must be at most {MAX_SEARCH} characters', 'q')
    if query:
        domain.append(('name', 'ilike', query))
    return domain


def parse_sample_upload(payload):
    """(name, bytes, mimetype) of a header sample: an image, an MP4 video or a PDF."""
    name, raw, mimetype = parse_upload(payload)
    kind = media_rules.kind_of(mimetype)
    if mimetype not in SAMPLE_MIMETYPES.get(kind, ()):
        reject('a header sample must be an image, an MP4 video or a PDF document', 'data')
    return name, raw, mimetype


class TemplateController(http.Controller):

    @http.route('/api/v1/inbox/channels/<int:channel_id>/ref', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='read')
    @requires_capability(MANAGE_TEMPLATES, MANAGE_CHANNELS, CAMPAIGNS, MANAGE_FLOWS, match='any')
    def read_channel_ref(self, channel_id, **_):
        """The id and name of a channel, for the pages of a user who works on its templates, campaigns or forms
        but does not administer the channel itself."""
        channel = get_channel(channel_id, MANAGE_TEMPLATES, MANAGE_CHANNELS, CAMPAIGNS, MANAGE_FLOWS)
        require_kind(channel, 'whatsapp')
        ref = dump_ref(channel)
        if channel._liwan_is_twilio():
            ref.update(provider='twilio', has_meta=channel._liwan_has_meta())
        return ref

    @http.route('/api/v1/inbox/channels/<int:channel_id>/templates', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def list_templates(self, channel_id, **_):
        channel = get_channel(channel_id, *READ_CAPABILITIES)
        require_kind(channel, 'whatsapp')
        domain = list_domain(channel, request.httprequest.args)
        limit, offset = parse_page(request.httprequest.args)
        Template = request.env['liwan.inbox.template']
        return {
            'items': [dump_template(t) for t in Template.search(domain, limit=limit, offset=offset)],
            'total': Template.search_count(domain),
        }

    @http.route('/api/v1/inbox/templates/<int:template_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='read')
    @requires_capability(*READ_CAPABILITIES, match='any')
    def read_template(self, template_id, **_):
        return dump_template(get_template(template_id, *READ_CAPABILITIES))

    @http.route('/api/v1/inbox/channels/<int:channel_id>/templates/sync', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='write')
    @requires_capability(MANAGE_TEMPLATES)
    def sync_templates(self, channel_id, **_):
        channel = get_channel(channel_id, MANAGE_TEMPLATES)
        require_kind(channel, 'whatsapp')
        try:
            templates = request.env['liwan.inbox.template']._liwan_sync(channel)
        except errors.ProviderError as error:
            reject(str(error))
        return {'items': [dump_template(t) for t in templates], 'total': len(templates)}

    @http.route('/api/v1/inbox/channels/<int:channel_id>/templates', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='write')
    @requires_capability(MANAGE_TEMPLATES)
    def create_template(self, channel_id, **payload):
        channel = get_channel(channel_id, MANAGE_TEMPLATES)
        require_kind(channel, 'whatsapp')
        parsed = parse_template_write(channel, payload)
        Template = request.env['liwan.inbox.template']
        if Template.search_count([
            ('channel_id', '=', channel.id), ('name', '=', parsed.values['name']), ('language', '=', parsed.values['language']),
        ]):
            reject('a template with this name and language already exists on the channel', 'name', 'inbox_template_name_taken')
        try:
            with unique_as_invalid('name', 'a template with this name and language already exists on the channel', 'inbox_template_name_taken'):
                template = Template._liwan_create_remote(channel, parsed.values, parsed.allow_category_change)
        except errors.ProviderError as error:
            reject(str(error))
        return request.make_json_response(dump_template(template), status=201)

    @http.route('/api/v1/inbox/templates/<int:template_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='write')
    @requires_capability(MANAGE_TEMPLATES)
    def edit_template(self, template_id, **payload):
        template = get_template(template_id, MANAGE_TEMPLATES)
        if template.channel_id._liwan_is_twilio():
            reject('Twilio templates cannot be edited here after creation')
        parsed = parse_template_write(template.channel_id, payload, template)
        try:
            template._liwan_edit_remote(parsed.values)
        except errors.ProviderError as error:
            reject(str(error))
        return dump_template(template)

    @http.route('/api/v1/inbox/templates/<int:template_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='write')
    @requires_capability(MANAGE_TEMPLATES)
    def delete_template(self, template_id, **_):
        template = get_template(template_id, MANAGE_TEMPLATES)
        try:
            template._liwan_delete_remote()
        except errors.ProviderError as error:
            reject(str(error))
        return no_content()

    @http.route(
        '/api/v1/inbox/channels/<int:channel_id>/templates/uploads', type='json2', auth='user', methods=['POST'], readonly=False,
        max_content_length=media_upload_body_limit,
    )
    @api_handler
    @requires_feature('inbox.enabled', WHATSAPP_FEATURE, operation='write')
    @requires_capability(MANAGE_TEMPLATES)
    def upload_sample(self, channel_id, **payload):
        """Store the sample file of a media header; it is the uploader's own until a template uses it or a day passes."""
        channel = get_channel(channel_id, MANAGE_TEMPLATES)
        require_kind(channel, 'whatsapp')
        if channel._liwan_is_twilio():
            reject('Twilio templates support text only', 'header')
        name, raw, mimetype = parse_sample_upload(payload)
        attachment = request.env['ir.attachment'].create({
            'name': name, 'raw': raw, 'mimetype': mimetype, 'type': 'binary',
            'res_model': 'liwan.inbox.template', 'res_id': 0,
        })
        return request.make_json_response(dump_attachment(attachment), status=201)
