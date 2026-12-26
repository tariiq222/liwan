# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What a subscription says about the workspace to be founded for it: its administrator, the address the seller chose and
the customer's logo.

The control plane founds the workspace from the snapshot. Here an address is judged by its shape alone; whether a name is
reserved or taken is the control plane's to say, and it answers with a delivery reason.
"""
import base64
import logging
import re

from odoo import api, fields, models
from odoo.tools.image import FILETYPE_BASE64_MAGICWORD, ImageProcess, image_apply_opt

from .errors import invalid
from .subscription import NAME_MAX, clean_login, clean_text

# The shape of ``workspace-slug.ts`` in packages/commercial-contracts, which becomes a host name: keep them equal.
SLUG_MIN, SLUG_MAX = 3, 30
SLUG_SHAPE = re.compile(r'[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]')
SLUG_DIGITS = re.compile(r'[0-9]+')

LOGO_PATH = '/api/v1/integration/subscriptions/%s/logo'
# The most the control plane reads.
LOGO_MAX_BYTES = 512 * 1024
# The longest sides tried until the logo fits; the last one fits whatever the picture shows.
LOGO_SIDES = (1024, 768, 512, 384, 256)
# The image types a logo may have, by the type word of Odoo, with how each is written: Pillow copies a PNG's colour profile and a
# JPEG's comment unless told not to. Never SVG: it can carry script.
LOGO_FORMATS = {'png': 'PNG', 'jpg': 'JPEG'}
LOGO_OPTIONS = {'PNG': {'optimize': True, 'icc_profile': None}, 'JPEG': {'optimize': True, 'quality': 95, 'comment': b''}}

_logger = logging.getLogger(__name__)


def clean_workspace_slug(value):
    """The chosen address, trimmed and in lower case, None when there is none, or 422 on ``workspace_slug``."""
    if value is not None and value is not False and not isinstance(value, str):
        invalid('workspace_slug', 'workspace_slug must be text')
    slug = (value or '').strip().lower()
    if not slug:
        return None
    if not SLUG_MIN <= len(slug) <= SLUG_MAX or not SLUG_SHAPE.fullmatch(slug) or SLUG_DIGITS.fullmatch(slug):
        invalid(
            'workspace_slug', f'workspace_slug has {SLUG_MIN} to {SLUG_MAX} English letters, digits and single hyphens between them, not digits alone',
        )
    return slug


def encode_logo(source, image_format):
    """The image ``source`` written again as ``image_format``, scaled down until it fits, or None when it cannot be read."""
    try:
        image = ImageProcess(source, verify_resolution=True)
        for side in LOGO_SIDES:
            content = image_apply_opt(image.resize(side, side).image, image_format, **LOGO_OPTIONS[image_format])
            if len(content) <= LOGO_MAX_BYTES:
                return content
    except Exception as error:  # noqa: BLE001 - the image library answers an odd file with any exception
        _logger.warning('subscription logo not readable (%s)', type(error).__name__)
    return None


class LiwanSubscriptionWorkspace(models.Model):
    _inherit = 'liwan.subscription'

    # The address the seller chose for the workspace; empty means that the control plane generates one.
    workspace_slug = fields.Char()

    @api.model
    def _liwan_clean_workspace_terms(self, values):
        """``{admin_name, admin_login, workspace_slug}`` of ``values`` as a new subscription keeps them, or 422 on the bad one."""
        return {
            'admin_name': clean_text(values.get('admin_name'), 'admin_name', NAME_MAX, required=True),
            'admin_login': clean_login(values.get('admin_login')),
            'workspace_slug': clean_workspace_slug(values.get('workspace_slug')),
        }

    def _liwan_logo_format(self):
        """``PNG`` or ``JPEG`` when the customer has such an image, else None. The smallest stored size tells: it has the type of
        the original, and a snapshot never loads that one."""
        self.ensure_one()
        thumbnail = self.partner_id.with_context(bin_size=False).image_128
        return LOGO_FORMATS.get(FILETYPE_BASE64_MAGICWORD.get(thumbnail[:1])) if thumbnail else None

    def _liwan_logo_url(self):
        """The address of the logo route for this subscription, None without a logo or a public address of this site. An
        image whose type is right and whose content is broken still has one; the route then answers its 404."""
        if not self._liwan_logo_format():
            return None
        base = self.env['liwan.outbound.mail']._liwan_base_url()
        return f'{base}{LOGO_PATH % self.id}' if base else None

    def _liwan_logo(self):
        """``(content type, bytes)`` of the customer's logo, always written again and at most ``LOGO_MAX_BYTES``, or None."""
        image_format = self._liwan_logo_format()
        if not image_format:
            return None
        source = base64.b64decode(self.partner_id.with_context(bin_size=False).image_1024)
        content = encode_logo(source, image_format)
        return (f'image/{image_format.lower()}', content) if content else None
