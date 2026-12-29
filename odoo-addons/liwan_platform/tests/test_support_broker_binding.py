# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The model adapter reads operator configuration, never request context."""
import json
import os
from unittest.mock import patch
from uuid import uuid4

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_platform.models import support_broker_client
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

WORKSPACE = '6f1c3d8e-0b52-4a7e-9d34-2c8f5e7a1b90'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportBrokerBinding(TransactionCase):
    def test_local_database_and_worker_are_not_taken_from_context(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        self.assertEqual(profile.commercial_mode, 'saas', 'authorized SaaS scratch fixture required')
        worker = profile._liwan_ensure_support_account('Support team', 'support_binding@vendor.example')
        entry_id = str(uuid4())
        body = {'entry_id': entry_id, 'workspace_id': WORKSPACE, 'issuer': 'staff', 'subject': '44444444-4444-4444-8444-444444444444',
                'grant_id': str(uuid4()), 'employee_id': 7, 'employee_name': 'Sara', 'reason': 'Customer request'}
        settings = {'LIWAN_SUPPORT_WORKSPACES': json.dumps({self.env.cr.dbname: WORKSPACE}),
                    'LIWAN_SUPPORT_BROKER_SOCKET': '/run/liwan/test.sock', 'LIWAN_SUPPORT_ENTRY_PEERS': '["127.0.0.1"]'}
        visits = self.env['liwan.support.visit'].with_context(workspace_id=str(uuid4()), worker_user_id=1,
                                                            LIWAN_SUPPORT_WORKSPACES=json.dumps({self.env.cr.dbname: str(uuid4())}))
        with patch.dict(os.environ, settings), patch.object(support_broker_client, 'check_authority', return_value=body):
            self.assertEqual(visits._liwan_local_workspace_id(), WORKSPACE)
            proof = visits._liwan_live_authority(entry_id)
            self.assertEqual((proof.worker_user_id, proof.employee_id, proof.subject), (worker.id, 7, '44444444-4444-4444-8444-444444444444'))
        with patch.dict(os.environ, {'LIWAN_SUPPORT_WORKSPACES': '{}'}):
            self.assertIsNone(visits._liwan_live_authority(entry_id))
            self.assertIsNone(visits._liwan_local_workspace_id())
