# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase

MODES = {'saas': 'control_plane', 'non_saas': 'local_policy'}


class LiwanPurchaseCase(LiwanApiCase):
    """The shared liwan_api fixture plus Purchasing users in the root company and one of its branches.

    Users homed in the root company: a buyer, a receiver and a manager (the three built-in roles), an approver and a
    reader (custom roles of one capability each besides the read). The branch has a buyer and a manager.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Purchase branch', 'parent_id': cls.company.id})
        cls.buyer = cls._member('purchase_buyer', cls.company, 'liwan_purchase.role_purchase_buyer')
        cls.receiver = cls._member('purchase_receiver', cls.company, 'liwan_purchase.role_purchase_receiver')
        cls.manager = cls._member('purchase_manager', cls.company, 'liwan_purchase.role_purchase_manager')
        cls.approver = cls.custom_user('purchase_approver', ['purchase.orders.read', 'purchase.orders.approve'])
        cls.reader = cls.custom_user('purchase_reader', ['purchase.orders.read'])
        cls.branch_buyer = cls._member('purchase_b_buyer', cls.branch, 'liwan_purchase.role_purchase_buyer')
        cls.branch_manager = cls._member('purchase_b_manager', cls.branch, 'liwan_purchase.role_purchase_manager')
        cls.outsider = new_test_user(
            cls.env, login='purchase_outsider', password='purchase_outsider_pass_123',
            name='No Purchasing access', groups='liwan_core.group_employee',
        )

    @classmethod
    def _member(cls, login, company, role_xmlid):
        """A user homed in ``company`` who holds ``role_xmlid`` there and nowhere else."""
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set([company.id])],
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': cls.env.ref(role_xmlid).id, 'company_id': company.id,
        })
        return user

    @classmethod
    def custom_user(cls, login, capability_keys, company=None):
        """A user homed in ``company`` (default: the root) whose only role is a custom one of ``capability_keys``."""
        company = company or cls.company
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set([company.id])],
        )
        role = cls._custom_role(user, capability_keys, company)
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': company.id}])
        return user

    @classmethod
    def join_branch(cls, user, capability_keys, branch):
        """Make ``user`` a member of ``branch`` holding ``capability_keys`` there, keeping what they hold elsewhere."""
        user.write({'company_ids': [Command.link(branch.id)]})
        role = cls._custom_role(user, capability_keys, branch)
        cls.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': branch.id})

    @classmethod
    def manage_every_branch(cls, *users):
        """Let ``users`` switch order approval on: they manage the settings in the branch too, and it has a process."""
        for user in users:
            cls.join_branch(user, ['purchase.orders.read', 'purchase.settings.manage'], cls.branch)
        cls.seed_approval_process(company=cls.branch)

    @classmethod
    def _custom_role(cls, user, capability_keys, company):
        label = f'{user.login} {" ".join(sorted(capability_keys))} {company.id}'
        return cls.env['liwan.access.role'].with_company(company).create({
            'key': label.replace(' ', '_'), 'name_ar': label, 'name_en': label, 'type': 'custom', 'assignable': True,
            'permission_ids': [Command.set(
                cls.env['liwan.access.permission'].search([('key', 'in', sorted(capability_keys))]).ids,
            )],
        })

    @classmethod
    def purchase_order(cls, company=None, **values):
        """A draft purchase order of one service line for a vendor, created as the superuser in ``company``."""
        company = company or cls.company
        vendor = cls.env['res.partner'].with_company(company).create({'name': f'Vendor of {company.name}'})
        product = cls.env['product.product'].with_company(company).create({
            'name': 'Purchase test item', 'type': 'service', 'purchase_ok': True, 'standard_price': 10.0,
        })
        return cls.env['purchase.order'].with_company(company).create({
            'partner_id': vendor.id, 'company_id': company.id,
            'order_line': [Command.create({'product_id': product.id, 'product_qty': 2.0, 'price_unit': 10.0})],
            **values,
        })

    def as_user(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self

    def api_as(self, user, method, path, json=None):
        return self.as_user(user).api(method, path, json=json)

    def set_mode(self, mode):
        """Fixture-only conversion of the tenant between the two commercial modes."""
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, MODES[mode], profile.id],
        )
        profile.invalidate_recordset()

    @classmethod
    def seed_approval_process(cls, *stages, company=None):
        """Publish the purchase approval process of ``company`` (default: the root) as the installer would.

        Each stage is a list of named reviewers; no stage means one stage of the ``purchase_approvers`` resolver.
        """
        company = company or cls.company
        steps = [
            {'name': f'Stage {number}', 'reviewer_ids': [user.id for user in users], 'resolver': None}
            for number, users in enumerate(stages, 1)
        ] or [{'name': 'Approvers', 'reviewer_ids': [], 'resolver': 'purchase_approvers'}]
        values = {'name': 'Purchase approval', 'execution_kind': 'purchase_order', 'purpose': 'work'}
        return cls.env['liwan.operation.process']._operations_seed(company, values, steps)

    @classmethod
    def settings(cls):
        return cls.env['liwan.purchase.settings']._liwan_current()
