# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .read_only_guard import assert_writable
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# Set by api_handler on a writing /api/v1 request: the text values the caller sent. An edit made in the UI is
# one name for everyone, so a translated field written with one of those texts is stored for every installed
# language. Text the server writes itself (seeded translations, presets) is not in the list and stays as written.
MIRROR_CONTEXT = 'liwan_mirror_texts'


class LiwanBase(models.AbstractModel):
    _inherit = 'base'
    # A related owner for models without a direct company field.
    _liwan_read_only_company_path = None
    _liwan_demo_credentials = False

    def write(self, vals):
        assert_writable(self, 'write', vals)
        self._liwan_fence_demo_binary_values([vals])
        self._liwan_fence_demo_accounts(vals)
        result = super().write(vals)
        self._liwan_mirror_translations(vals)
        return result

    @api.model_create_multi
    def create(self, vals_list):
        assert_writable(self.browse(), 'create', vals_list=vals_list)
        self._liwan_fence_demo_binary_values(vals_list, defaults=True)
        records = super().create(vals_list)
        records._liwan_fence_demo_accounts()
        assert_writable(records, 'create')
        for record, vals in zip(records, vals_list, strict=True):
            record._liwan_mirror_translations(vals)
        return records

    def unlink(self):
        assert_writable(self, 'unlink')
        self._liwan_fence_demo_accounts()
        return super().unlink()

    def _liwan_fence_demo_binary_values(self, values, *, defaults=False):
        """Binary fields can be inline database columns or images, without passing ir.attachment."""
        if not self.env.uid or self.env.user._is_superuser() or not self.env.registry.ready:
            return
        binary_fields = {name for name, field in self._fields.items() if field.type == 'binary'}
        supplied = any(value.get(name) for value in values for name in binary_fields)
        defaulted = defaults and any(self.env.context.get(f'default_{name}') for name in binary_fields)
        if ((supplied or defaulted)
                and not self.env['liwan.entitlement.service']._liwan_external_comms_allowed()):
            code = 'demo_operation_disabled'
            raise LiwanAccessRule(code, status=403)

    def _liwan_fence_demo_accounts(self, vals=None):
        """Apply the existing account declarations to demos, including elevated business side effects."""
        if (self._liwan_account_fields is None or not self.env.uid or self.env.user._is_superuser()
                or not self.env.registry.ready
                or self.env['liwan.entitlement.service']._liwan_external_comms_allowed()):
            return
        if self._liwan_demo_credentials:
            self.env['liwan.access.service']._liwan_require_account_administrator()
        self._liwan_fence_accounts(vals)

    def _liwan_mirror_translations(self, vals):
        """Store each translated text the caller sent under every other installed language.

        The copy goes through the stock ``write`` of the base model only (``super(LiwanBase, ...)``), so
        the overrides of the model itself (versions, tracking, side effects) run once, for the real edit.
        """
        sent = self.env.context.get(MIRROR_CONTEXT)
        if not sent or not self:
            return
        texts = {
            name: value for name, value in vals.items()
            if (field := self._fields.get(name)) is not None and field.translate is True
            and isinstance(value, str) and value.strip() in sent
        }
        if not texts:
            return
        for code, _name in self.env['res.lang'].get_installed():
            if code != self.env.lang:
                super(LiwanBase, self.with_context(lang=code, **{MIRROR_CONTEXT: ()})).write(texts)
