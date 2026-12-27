# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError, ValidationError

from .protected_write import is_marked_write

PARTNER_GRANT_MARKER = 'liwan_core.access_grant_partner_ids'
PARTNER_GRANT_FIELDS = {
    'active', 'company_id', 'email', 'image_1920', 'name', 'properties',
}
# liwan.access.service._liwan_create_invitee marks the caller's uid for the one contact it creates; the
# access-grant capability holds no general res.partner create right.
PARTNER_CREATE_MARKER = 'liwan_core.access_grant_partner_create'
PARTNER_BRANDING_MARKER = 'liwan_core.branding_partner_ids'
PARTNER_BRANDING_FIELDS = {'image_1920', 'name'}
PARTNER_COMPANY_MARKER = 'liwan_core.company_profile_partner_ids'
# The partner side of the generic company profile: identity, address and contact. Applications add their own
# fields through ``res.company._liwan_company_profile_extensions``.
PARTNER_COMPANY_FIELDS = {
    'image_1920', 'name', 'company_registry', 'vat', 'email', 'phone', 'website',
    'street', 'street2', 'city', 'zip', 'state_id',
}
# The identity of a legal establishment, held by its root company alone, and the refusal each branch write of it meets.
ROOT_IDENTITY_REFUSALS = {'vat': 'vat_is_set_on_the_root', 'country_id': 'country_is_set_on_the_root'}
# An application's marker never reaches these: the users of a partner are account identity, which only the protected
# account operations of liwan.access.service change.
EXTENSION_BLOCKED_FIELDS = frozenset({'user_ids'})


class LiwanResPartner(models.Model):
    _inherit = 'res.partner'
    # Stock changes a contact's email through sudo() (from a job applicant, from an employee), and an account whose login
    # is no email address gets its sign-in codes and links there (``res.users._liwan_account_address``).
    _liwan_account_fields = frozenset({'email', 'user_ids'})
    # The same stock paths write these, and they are how the people of the customer know whom they choose.
    _liwan_approval_fields = frozenset({'name', 'phone'})
    _liwan_approval_open = {
        'company_id': 'The company of a contact places no approval: who the person is stays the same.',
        'active': 'An archived contact keeps its name, and stock archives none of an active account.',
    }

    def check_access(self, operation):
        if operation == 'create' and self.env.uid in self.env.cr.precommit.data.get(PARTNER_CREATE_MARKER, set()):
            return None
        return super().check_access(operation)

    @api.model
    def _liwan_marked_write_fields(self):
        """Extension point: ``{marker: fields}`` an addon's own guarded operation may write.

        Each owner extends it with its own marker and writes through ``marked``; the guard below lets a protected
        actor's marked write of exactly those fields through, never on a user's or a company's partner.
        """
        return {}

    @api.model
    def _liwan_application_write_fields(self):
        """The addons' marked fields, refused when one names a structural field."""
        declared = self._liwan_marked_write_fields()
        for marker, names in declared.items():
            if EXTENSION_BLOCKED_FIELDS.intersection(names):
                msg = 'partner write marker %s names a structural field' % marker
                raise ValueError(msg)
        return declared

    def _liwan_application_write_allowed(self, vals):
        """Whether one addon marker covers every partner and every field, none of them an account's or a company's."""
        if not any(
            is_marked_write(self, marker, fields, vals) for marker, fields in self._liwan_application_write_fields().items()
        ):
            return False
        return not (self._liwan_has_account() or self.env['res.company']._liwan_has_company_partner(self.ids))

    def _liwan_has_account(self):
        """Whether any of these partners is the partner of a user, active or archived, in any company (a boolean only).

        Elevated: rule_access_users_company hides the users homed in other companies from an access reader.
        """
        users = self.env['res.users'].sudo().with_context(active_test=False)
        return bool(users.search_count([('partner_id', 'in', self.ids)], limit=1))

    def _liwan_concerns_other_account(self, changes):
        user = self.env.user
        return bool(changes.get('user_ids', user) - user) or (self - user.partner_id)._liwan_has_account()

    def _liwan_approval_matters(self, changes):
        return (self - self.env.user.partner_id)._liwan_has_account()

    def _liwan_fence_merge(self, destination):
        """Extension point: these contacts are about to be merged into DESTINATION, which repoints with raw SQL every row that
        links to them. An addon that protects such a link asks the fence about its rows, as if they were written.

        A company keeps its partner: the merge would give it another contact's VAT number and country past every check. Its
        partner also takes in no contact that has a parent: stock hands the parent on and swallows the refusal of
        ``_check_company_has_no_parent_contact``, with the value already written.
        """
        company = self.env['res.company']
        if company._liwan_has_company_partner(self.ids):
            raise ValidationError(self.env._('The contact of a company cannot be merged into another contact.'))
        if self.parent_id and company._liwan_has_company_partner(destination.ids):
            raise ValidationError(self.env._('A contact that belongs to another contact cannot be merged into the contact of a company.'))

    @api.constrains('vat')
    def _check_root_vat(self):
        self._liwan_check_root_identity('vat')

    @api.constrains('country_id')
    def _check_root_country(self):
        self._liwan_check_root_identity('country_id')

    def _liwan_check_root_identity(self, name):
        """Refuse a branch's partner another ``vat`` or ``country_id`` than its root's, whoever writes it.

        The company side of both fields is read from and written through the partner, so this one check covers a write on
        either record. Each field is checked by its own write, so a branch that lacks both can take them one at a time. Odoo runs
        constraints elevated: the caller never needs to read the root.
        """
        branches = self.env['res.company'].with_context(active_test=False).search([
            ('partner_id', 'in', self.ids), ('parent_id', '!=', False),
        ])
        branches._liwan_check_root_identity(name)

    @api.constrains('parent_id')
    def _check_company_has_no_parent_contact(self):
        """The partner of a company stands alone: stock copies a parent contact's address, country included, down to it with
        ``super().write`` (``_update_address``), which the copy to the branches in ``write`` never sees."""
        if self.env['res.company']._liwan_has_company_partner(self.filtered('parent_id').ids):
            raise ValidationError(self.env._('The contact of a company cannot belong to another contact.'))

    def write(self, vals):
        self._liwan_require_write(vals)
        result = super().write(vals)
        if not ROOT_IDENTITY_REFUSALS.keys().isdisjoint(vals):
            self.env['res.company']._liwan_copy_root_identity(self)
        return result

    def _liwan_require_write(self, vals):
        """Refuse a write of an institution's identity, or a protected actor's write outside its marked operations."""
        if self.env.is_superuser() or self.env.user.has_group('base.group_system'):
            return
        company = self.env['res.company']
        company_profile_allowed = is_marked_write(
            self, PARTNER_COMPANY_MARKER,
            PARTNER_COMPANY_FIELDS | company._liwan_company_profile_extension_fields(), vals,
        )
        identity_fields = {'name', 'image_1920', 'image_1024', 'image_512', 'image_256', 'image_128'}
        if (
            not company_profile_allowed
            and identity_fields.intersection(vals)
            and company._liwan_has_company_partner(self.ids)
        ):
            raise AccessError(self.env._('Only Odoo system administrators can change institution name and logo.'))
        service = self.env['liwan.access.service']
        protected_actor = (
            self.env.user._liwan_is_customer_actor()
            or service._liwan_has_capability(self.env.user, 'settings.branding.manage')
            or service._liwan_has_capability(self.env.user, 'settings.company.manage')
        )
        if protected_actor:
            marker = self.env.cr.precommit.data
            grant_allowed = (
                bool(self.ids)
                and set(self.ids) <= marker.get(PARTNER_GRANT_MARKER, set())
                and set(vals) <= PARTNER_GRANT_FIELDS
            )
            branding_allowed = is_marked_write(self, PARTNER_BRANDING_MARKER, PARTNER_BRANDING_FIELDS, vals)
            if not (
                grant_allowed or branding_allowed or company_profile_allowed
                or self._liwan_application_write_allowed(vals)
            ):
                fields = ','.join(sorted(vals))
                msg = f'use_protected_liwan_access_operation:res_partner_write:{fields}'
                raise AccessError(msg)


class LiwanPartnerMerge(models.TransientModel):
    _inherit = 'base.partner.merge.automatic.wizard'

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        """R9 override of a private stock method: the merge repoints ``res.users.partner_id`` with raw SQL.

        That gives an account another contact, and with it another email, where the account fence cannot see it, and the
        merge has no public hook before the write. The other links it repoints are asked about in ``_liwan_fence_merge``.
        """
        partners = self.env['res.partner'].browse(partner_ids)
        merged = partners.exists()
        # The contact stock keeps when the caller names none of them.
        destination = dst_partner if dst_partner and dst_partner in merged else self._get_ordered_partner(merged.ids)[-1:]
        if dst_partner:
            partners |= dst_partner
        if partners._liwan_has_account():
            self.env['liwan.access.service']._liwan_require_account_administrator()
        (merged - destination)._liwan_fence_merge(destination)
        return super()._merge(partner_ids, dst_partner=dst_partner, extra_checks=extra_checks)
