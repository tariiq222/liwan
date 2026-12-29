# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from uuid import uuid4

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

MODELS = ('liwan.payments.buy.link', 'liwan.payments.buy.quote', 'liwan.payments.buy.verification')


@tagged('post_install', '-at_install', 'liwan', 'liwan_access', 'liwan_buy_company_rules')
class TestBuyCompanyRules(TransactionCase):
    """Credential tables stay private, with company rules behind their service-only ACL boundary."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.companies = cls.env.company | cls.env['res.company'].create({'name': 'Other buy credential company'})
        # Unmanaged native ACL groups apply in an account's home company only. Each direction uses its own
        # homed account; membership in the other company alone must not lend the probe group authority there.
        cls.actors = {company.id: new_test_user(
            cls.env, login=f'buy_company_rule_actor_{company.id}', groups='base.group_user',
            company_id=company.id, company_ids=[Command.set(cls.companies.ids)],
        ) for company in cls.companies}
        cls.partner = cls.env['res.partner'].create({'name': 'Buy credential scope customer'})
        cls.product = cls.env['product.product'].create({'name': 'Buy credential scope service', 'type': 'service'})
        cls.links = {}
        cls.rows = {name: {} for name in MODELS}
        for company in cls.companies:
            link = cls.env[MODELS[0]].create({
                'company_id': company.id, 'product_id': cls.product.id, 'token_digest': uuid4().hex,
                'min_quantity': 1, 'max_quantity': 3, 'expires_at': fields.Datetime.now() + timedelta(days=1),
            })
            cls.links[company.id] = link
            cls.rows[MODELS[0]][company.id] = link
            cls.rows[MODELS[1]][company.id] = cls.env[MODELS[1]].create({
                'link_id': link.id, 'partner_id': cls.partner.id, 'token_digest': uuid4().hex,
                'quantity': 1, 'terms': '{}', 'expires_at': fields.Datetime.now() + timedelta(minutes=10),
            })
            cls.rows[MODELS[2]][company.id] = cls.env[MODELS[2]].create({
                'link_id': link.id, 'partner_id': cls.partner.id, 'company_id': company.id,
                'challenge_id': str(uuid4()), 'email_digest': uuid4().hex,
                'issued_at': fields.Datetime.now(), 'expires_at': fields.Datetime.now() + timedelta(minutes=5),
            })

    def test_company_rules_do_not_grant_generic_credential_access(self):
        for company in self.companies:
            for name in MODELS:
                record = self.rows[name][company.id].with_user(self.actors[company.id]).with_context(
                    allowed_company_ids=company.ids,
                )
                self.assertFalse(record.env.su)
                for mode in ('read', 'write', 'create', 'unlink'):
                    with self.subTest(company=company.id, model=name, mode=mode), self.assertRaises(AccessError):
                        record.check_access(mode)

    def test_company_rules_isolate_all_credential_operations(self):
        # Rollback-only ACLs let this test reach the record rules. No shipped ACL grants access to these tables.
        group = self.env['res.groups'].create({'name': 'Buy company rule probe'})
        self.env['ir.model.access'].create([{
            'name': f'Buy company rule probe: {name}', 'model_id': self.env['ir.model']._get_id(name),
            'group_id': group.id, 'perm_read': True, 'perm_write': True, 'perm_create': True, 'perm_unlink': True,
        } for name in MODELS])
        for actor in self.actors.values():
            actor.group_ids = [Command.link(group.id)]
        expires_at = fields.Datetime.now() + timedelta(hours=1)
        for company in self.companies:
            foreign = self.companies - company
            for name in MODELS:
                with self.subTest(company=company.id, model=name):
                    model = self.env[name].with_user(self.actors[company.id]).with_context(allowed_company_ids=company.ids)
                    self.assertFalse(model.env.su)
                    own = model.browse(self.rows[name][company.id].id)
                    other = model.browse(self.rows[name][foreign.id].id)
                    self.assertEqual(model.search([('id', 'in', (own | other).ids)]), own)
                    self.assertEqual(own.read(['company_id'])[0]['company_id'][0], company.id)
                    own.write({'expires_at': expires_at})
                    self.assertEqual(own.expires_at, expires_at)
                    for action in (lambda: other.read(['company_id']),
                                   lambda: other.write({'expires_at': expires_at}), other.unlink):
                        with self.assertRaises(AccessError), self.cr.savepoint():
                            action()
                    with self.assertRaises(AccessError), self.cr.savepoint():
                        model.create(self.values(name, foreign))
                    created = model.create(self.values(name, company))
                    self.assertEqual(created.company_id.id, company.id)
                    created.unlink()
                    self.assertFalse(created.exists())

    def values(self, name, company):
        values = {'expires_at': fields.Datetime.now() + timedelta(minutes=5)}
        if name == MODELS[0]:
            return {**values, 'company_id': company.id, 'product_id': self.product.id,
                    'token_digest': uuid4().hex, 'min_quantity': 1, 'max_quantity': 3}
        values.update(link_id=self.links[company.id].id, partner_id=self.partner.id)
        if name == MODELS[1]:
            return {**values, 'token_digest': uuid4().hex, 'quantity': 1, 'terms': '{}'}
        return {**values, 'company_id': company.id, 'challenge_id': str(uuid4()),
                'email_digest': uuid4().hex, 'issued_at': fields.Datetime.now()}
