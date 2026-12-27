# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The first reference of a lead against the privacy erase of its customer, in two real database transactions."""
from contextlib import contextmanager
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.exceptions import ConcurrencyError
from odoo.models import Model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_crm.serializers.reference import parse_reference_body
from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER

STATUSES = ('pending', 'lost')


@tagged('post_install', '-at_install', 'liwan')
class TestCrmLeadReferenceRace(TransactionCase):
    """``retrying`` replays both a serialization failure and a ``ConcurrencyError``; each test replays by hand."""

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def committed_lead(self, status):
        """Commit a customer and its lead, made by an intake; yield their ids and remove what was committed."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            intake = env['crm.lead.intake'].create({
                'name': f'Reference race {tag}', 'mode': 'server', 'source_id': env.ref('liwan_crm.source_website').id,
            })
            customer = env['res.partner'].create({'name': f'Reference race {tag}', 'liwan_party': True})
            lead = env['crm.lead'].create({
                'name': f'Reference race {tag}', 'type': 'opportunity', 'company_id': env.company.id, 'user_id': False,
                'partner_id': customer.id, 'liwan_intake_id': intake.id,
            })
            if status == 'lost':
                # Below the CRM layer: a lost lead otherwise counts in the committed scoring frequencies.
                Model.write(lead, {'active': False, 'probability': 0})
            self.assertEqual(lead.won_status, status)
            ids = {'intake': intake.id, 'customer': customer.id, 'lead': lead.id}
            cursor.commit()
        try:
            yield ids
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                env['crm.lead'].browse(ids['lead']).unlink()
                env['res.partner'].browse(ids['customer']).unlink()
                env['crm.lead.intake'].browse(ids['intake']).unlink()
                cursor.commit()

    def report(self, cursor, ids):
        """What the route does as the key's identity: False when the key does not reach the lead."""
        env = self._env(cursor)
        machine = env['crm.lead.intake'].with_user(env.ref(INTEGRATION_USER)).browse(ids['intake'])
        lead = machine._liwan_touched_lead(ids['lead'])
        return bool(lead) and machine.env['liwan.crm.lead.reference']._liwan_report(lead, parse_reference_body({
            'kind': 'trial', 'id': '1', 'title': 'Workspace of the person', 'state': 'active',
            'reported_at': '2026-10-18T08:00:00Z',
        }))

    def erase(self, cursor, ids):
        env = self._env(cursor)
        return env['liwan.customers.privacy.hooks']._liwan_subject_erase(env['res.partner'].browse(ids['customer']))

    def open_snapshot(self, cursor, ids):
        self.assertFalse(self._env(cursor)['liwan.crm.lead.reference'].search([('lead_id', '=', ids['lead'])]))

    def assertErased(self, ids):  # noqa: N802
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            self.assertTrue(is_erased(env['res.partner'].browse(ids['customer'])))
            self.assertFalse(env['liwan.crm.lead.reference'].search([('lead_id', '=', ids['lead'])]))

    def test_an_erase_that_cannot_see_a_committed_reference_is_replayed_and_deletes_it(self):
        for status in STATUSES:
            with self.subTest(status=status), self.committed_lead(status) as ids:
                with self.registry.cursor() as reporting, self.registry.cursor() as erasing:
                    self.open_snapshot(erasing, ids)
                    self.assertTrue(self.report(reporting, ids))
                    reporting.commit()
                    with self.assertRaises(ConcurrencyError):
                        self.erase(erasing, ids)
                    erasing.rollback()
                    self.assertEqual(self.erase(erasing, ids)['crm_lead_references'], 1)
                    erasing.commit()
                self.assertErased(ids)

    def test_a_first_reference_after_a_committed_erase_fails_to_serialize_and_its_replay_stores_nothing(self):
        for status in STATUSES:
            with self.subTest(status=status), self.committed_lead(status) as ids:
                with self.registry.cursor() as reporting, self.registry.cursor() as erasing:
                    self.open_snapshot(reporting, ids)
                    self.erase(erasing, ids)
                    erasing.commit()
                    with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                        self.report(reporting, ids)
                    reporting.rollback()
                    self.assertFalse(self.report(reporting, ids))
                    reporting.commit()
                self.assertErased(ids)

    def test_a_first_reference_during_an_erase_is_replayed(self):
        with self.committed_lead('lost') as ids:
            with self.registry.cursor() as reporting, self.registry.cursor() as erasing:
                self.erase(erasing, ids)
                with self.assertRaises(ConcurrencyError):
                    self.report(reporting, ids)
                reporting.rollback()
                erasing.commit()
                self.assertFalse(self.report(reporting, ids))
            self.assertErased(ids)
