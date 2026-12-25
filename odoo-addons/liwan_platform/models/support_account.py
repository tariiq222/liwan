# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The team account: the vendor's one named support account of a workspace (XML id ``liwan_platform.support_account``).

The operator creates it with the workspace. Everything support may and may not do follows from its one group,
``liwan_core.group_vendor_support``. It has no password, email or token, and never gets one: whoever is signed in as it
is a visitor. Only the system identity changes the account or its contact; the account itself keeps its preferences.
``LiwanSupportAccountFence`` refuses the rest in one place, under the routes, the services and ``sudo()``.
"""
from odoo import api, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.models import MAGIC_COLUMNS
from odoo.tools import escape_psql, ormcache

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.account_fence import ALL_FIELDS

MODULE = 'liwan_platform'
ACCOUNT_NAME = 'support_account'
# The contact has its own XML id, so the fence knows it without reading an account the caller may not read.
CONTACT_NAME = 'support_account_contact'
# What signs an account in or receives its codes and links, among the fields its holder may write (``liwan_core``'s fence
# already refuses support every other field of its own account).
SIGN_IN_FIELDS = {
    'res.users': frozenset({'login', 'password', 'email', 'liwan_mobile', 'liwan_mobile_verified_at', 'api_key_ids'}),
    'res.partner': frozenset({'email'}),
}


def _refuse():
    msg = 'protected_user'
    raise LiwanAccessRule(msg, status=403)


class LiwanTenantProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    @api.model
    @ormcache()
    def _liwan_support_account_ids(self):
        """``(account id, contact id)`` of the team account, both false without one. Cached: every account write asks."""
        find = self.env['ir.model.data']._xmlid_to_res_id
        return tuple(find(f'{MODULE}.{name}', raise_if_not_found=False) for name in (ACCOUNT_NAME, CONTACT_NAME))

    @api.model
    def _liwan_ensure_support_account(self, name, login):
        """The team account, created on the first call (trusted operator only). A later call changes nothing.

        It is created archived and activated once it is known as support, so it takes no seat even when all are taken.
        """
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile._liwan_require_operator()
        support = self.env.ref('liwan_core.group_vendor_support')
        account = self.env.ref(f'{MODULE}.{ACCOUNT_NAME}', raise_if_not_found=False)
        if account:
            if support not in account.group_ids:
                raise ValidationError(self.env._('liwan_platform: support_account is not a vendor support account.'))
            return account
        Users = self.env['res.users']
        if Users.with_context(active_test=False).search_count([('login', '=ilike', escape_psql(login))], limit=1):
            raise ValidationError(self.env._('liwan_platform: the support account login belongs to another account.'))
        root = profile.root_company_id
        companies = root.with_context(active_test=False).search([('id', 'child_of', root.id)])
        account = Users.with_context(no_reset_password=True)._liwan_access_create({
            'name': name,
            'login': login,
            'active': False,
            'company_id': root.id,
            'company_ids': [Command.set(companies.ids)],
            'group_ids': [Command.set(support.ids)],
        })
        account._liwan_access_write({'active': True}, 'access.users.grant')
        self.env['ir.model.data'].create([
            {'module': MODULE, 'name': xmlid, 'model': record._name, 'res_id': record.id, 'noupdate': True}
            for xmlid, record in ((ACCOUNT_NAME, account), (CONTACT_NAME, account.partner_id))
        ])
        self.env.registry.clear_cache()
        return account.with_env(self.env)


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        """The team account joins every new branch: the record rules open a branch to its members only."""
        companies = super().create(vals_list)
        account_id, _contact_id = self.env['liwan.tenant.profile']._liwan_support_account_ids()
        branches = companies.filtered('parent_id')
        if account_id and branches:
            self.env['res.users'].browse(account_id).write({'company_ids': [Command.link(branch.id) for branch in branches]})
        return companies


class LiwanSupportAccountFence(models.AbstractModel):
    """The other side of ``liwan_core``'s account fence, on the same declarations: that one stops support from changing
    the customer's accounts, this one stops everyone else from changing the team account, and the team account from
    giving itself a way to sign in that would outlive the visit."""
    _inherit = 'base'

    def _liwan_fence_accounts(self, vals=None):
        super()._liwan_fence_accounts(vals)
        if not self.env.uid or self.env.user._is_superuser():
            return
        account_id, contact_id = self.env['liwan.tenant.profile']._liwan_support_account_ids()
        if not account_id:
            return
        if account_id == self.env.uid:
            refused = self._liwan_gives_own_credential(account_id, contact_id, vals)
        else:
            refused = self._liwan_concerns_support_account(account_id, contact_id, vals)
        if refused:
            _refuse()

    def _liwan_gives_own_credential(self, account_id, contact_id, vals):
        """Whether the team account, writing VALS or creating or deleting these rows, touches what signs it in."""
        if self._name in SIGN_IN_FIELDS:
            written = {name: value for name, value in (vals or {}).items() if name in SIGN_IN_FIELDS[self._name]}
            own = self.filtered(lambda record: record.id == {'res.users': account_id, 'res.partner': contact_id}[self._name])
            return any(record._liwan_account_changes(written) for record in own)
        # A row that belongs to an account whole is a credential: a key, a link, a code or a remembered device.
        return self._liwan_account_fields is ALL_FIELDS and bool(self._liwan_account_owner) and any(
            account_id in record[self._liwan_account_owner].ids for record in self
        )

    def _liwan_concerns_support_account(self, account_id, contact_id, vals):
        """Whether someone else, writing VALS or creating or deleting these rows (no VALS), touches the team account."""
        if self._name == 'res.users':
            return account_id in self.ids
        if self._name == 'res.partner' and contact_id in self.ids:
            return True
        every_field = self._liwan_account_fields is ALL_FIELDS
        links = [
            name for name, field in self._fields.items() if field.comodel_name == 'res.users' and (
                name == self._liwan_account_owner
                or (name not in MAGIC_COLUMNS and (every_field or name in self._liwan_account_fields))
            )
        ]
        # A new or deleted row counts by every account it names, a changed one by the account it belongs to.
        held = [name for name in links if vals is None or (every_field and self._fields[name].type == 'many2one')]
        written = {name: vals[name] for name in links if vals and name in vals}
        try:
            return any(
                any(account_id in record[name].ids for name in held)
                or (written and any(account_id in changed.ids for changed in record._liwan_account_changes(written).values()))
                for record in self.with_context(active_test=False)
            )
        except AccessError:
            # The caller may not read whose row this is. Its own rights decide the write; only the values it gives count.
            return any(_names_id(value, account_id) for value in written.values())


def _names_id(value, record_id):
    """Whether the relational VALUE of a write (an id, ids or commands) names RECORD_ID."""
    if isinstance(value, models.BaseModel):
        return record_id in value.ids
    if not isinstance(value, (list, tuple)):
        return value == record_id
    # A command is (number, id, values or ids): its number is no id.
    return any(
        record_id == item[1] or (isinstance(item[-1], (list, tuple)) and record_id in item[-1])
        if isinstance(item, (list, tuple)) else item == record_id
        for item in value
    )


class ResUsersApikeys(models.Model):
    _inherit = 'res.users.apikeys'

    def _generate(self, scope, name, expiration_date):
        """R9 override of a private stock method: it stores the key of the caller with raw SQL, out of the fence's reach,
        and has no public hook before it. The trusted devices of ``auth_totp`` are made here too."""
        if self.env.uid == self.env['liwan.tenant.profile']._liwan_support_account_ids()[0]:
            _refuse()
        return super()._generate(scope, name, expiration_date)


class LiwanPartnerMerge(models.TransientModel):
    _inherit = 'base.partner.merge.automatic.wizard'

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        """R9 override of a private stock method, as in ``liwan_core``: the merge repoints accounts with raw SQL, out of
        the fence's reach, and has no public hook before it."""
        partners = self.env['res.partner'].browse(partner_ids) | (dst_partner or self.env['res.partner'])
        partners._liwan_fence_accounts({})
        return super()._merge(partner_ids, dst_partner=dst_partner, extra_checks=extra_checks)
