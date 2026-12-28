# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import math

from odoo import SUPERUSER_ID, api
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_document_service.tests.common import CommittedDocumentFixtures
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestFileConcurrency(CommittedDocumentFixtures, TransactionCase):
    def test_two_uploads_cannot_overrun_storage_quota(self):
        fixture = self.fixture()
        second_id = None
        mebibyte = 1024 * 1024
        upload = {
            'name': 'capacity.txt',
            'data': base64.b64encode(b'x' * mebibyte).decode(),
        }
        try:
            with self.registry.cursor() as setup:
                env = api.Environment(setup, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
                profile = env.ref('liwan_platform.tenant_profile')
                usage = env['liwan.entitlement.service']._liwan_count_storage_bytes()
                profile.write(
                    {
                        'features': {
                            **profile.features,
                            'storage.limit_mb': math.ceil(usage / mebibyte) + 1,
                        },
                    },
                )
                second = (
                    env['liwan.document']
                    .with_user(fixture[1])
                    .create({'name': 'Second capacity'})
                )
                second_id = second.id
                setup.commit()
            with self.registry.cursor() as stale:
                # A wait on the first upload's locks would never end in one thread: fail instead.
                stale.execute("SET LOCAL lock_timeout = '5s'")
                stale_env = self.actor(stale, fixture)
                second = stale_env['liwan.document'].browse(second_id)
                self.assertTrue(second._liwan_can('write'))
                with self.registry.cursor() as first:
                    first_env = self.actor(first, fixture)
                    first_env['liwan.document.files']._liwan_upload(
                        first_env['liwan.document'].browse(fixture[0]), upload, 1,
                    )
                    # The first upload is still open: only its reservation can refuse the second.
                    with self.assertRaises(LiwanAccessRule) as caught:
                        stale_env['liwan.document.files']._liwan_upload(second, upload, 1)
                    self.assertEqual(caught.exception.status, 403)
                    stale.rollback()
                    first.commit()
            with self.registry.cursor() as check:
                check_env = self.actor(check, fixture)
                self.assertEqual(
                    check_env['liwan.document'].browse(second_id).revision, 1,
                )
                service = check_env['liwan.entitlement.service']
                self.assertEqual(service._liwan_storage_used(), usage + mebibyte)
                self.assertEqual(service._liwan_count_storage_bytes(), usage + mebibyte)
        finally:
            if second_id:
                with self.registry.cursor() as cleanup:
                    env = api.Environment(cleanup, SUPERUSER_ID, {})
                    env['liwan.document'].browse(second_id).unlink()
                    cleanup.commit()
            self.cleanup(fixture)
