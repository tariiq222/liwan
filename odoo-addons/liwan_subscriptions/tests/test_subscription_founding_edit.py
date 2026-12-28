# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The seller edits the founding contact and address at the revision they reviewed."""
from odoo.tests import tagged

from .common import SUBSCRIPTIONS, SubscriptionEventsCase


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionFoundingEdit(SubscriptionEventsCase):

    def test_contact_and_address_edit_is_one_revision_event_and_log(self):
        subscription = self.make(workspace_slug='before')
        before = subscription.revision
        body = self.call(self.manage_only, 'PATCH', f'{SUBSCRIPTIONS}/{subscription.id}', {
            'expected_revision': before, 'reason': 'correct before delivery',
            'admin_login': 'correct@example.sa', 'workspace_slug': 'correct-address',
        })
        self.assertEqual((body['admin']['login'], body['workspace_slug'], body['revision']), ('correct@example.sa', 'correct-address', before + 1))
        subscription.invalidate_recordset()
        changed = self.events(subscription)[-1]
        self.assertEqual((changed['type'], changed['data']['revision']), ('subscription.updated', before + 1))
        self.assertEqual(len(self.events(subscription)), 2)
        edits = subscription.log_ids.filtered(lambda row: row.kind == 'edit')
        self.assertEqual(len(edits), 1)
        self.assertNotIn('correct@example.sa', edits.detail)
        self.assertNotIn('correct-address', edits.detail)

    def test_stale_contact_edit_writes_no_revision_event_or_log(self):
        subscription = self.make()
        initial = subscription.revision
        subscription._liwan_edit({'admin_login': 'first@example.sa'}, 'first editor')
        before = (subscription.admin_login, subscription.workspace_slug, subscription.revision, len(self.events(subscription)), len(subscription.log_ids))
        body = self.call(self.manage_only, 'PATCH', f'{SUBSCRIPTIONS}/{subscription.id}', {
            'expected_revision': initial, 'reason': 'stale editor', 'admin_login': 'stale@example.sa', 'workspace_slug': 'stale-address',
        }, expect=409)
        self.assertEqual((body['code'], body['details']['reason']), ('conflict', 'revision_changed'))
        subscription.invalidate_recordset()
        self.assertEqual((subscription.admin_login, subscription.workspace_slug, subscription.revision, len(self.events(subscription)), len(subscription.log_ids)), before)

    def test_contact_edit_requires_positive_expected_revision(self):
        subscription = self.make()
        url = f'{SUBSCRIPTIONS}/{subscription.id}'
        for extra in ({}, {'expected_revision': 0}, {'expected_revision': True}, {'expected_revision': '1'}):
            with self.subTest(extra=extra):
                body = self.call(self.manage_only, 'PATCH', url, {'reason': 'correct', 'admin_login': 'correct@example.sa', **extra}, expect=422)
                self.assertEqual((body['code'], body['field']), ('invalid', 'expected_revision'))

    def test_delivered_and_ended_refusals_preserve_contact_and_address(self):
        for state in ('delivered', 'ended'):
            subscription = self.make(workspace_slug='before')
            if state == 'delivered':
                subscription._liwan_write({'delivery_state': 'delivered'})
            else:
                subscription._liwan_end('finished')
            before = (subscription.admin_login, subscription.workspace_slug, subscription.revision, len(self.events(subscription)), len(subscription.log_ids))
            body = self.call(self.manage_only, 'PATCH', f'{SUBSCRIPTIONS}/{subscription.id}', {
                'expected_revision': subscription.revision, 'reason': 'too late', 'admin_login': 'late@example.sa', 'workspace_slug': 'late-address',
            }, expect=409)
            self.assertEqual(body['details']['reason'], 'frozen' if state == 'delivered' else 'ended')
            subscription.invalidate_recordset()
            self.assertEqual((subscription.admin_login, subscription.workspace_slug, subscription.revision, len(self.events(subscription)), len(subscription.log_ids)), before)
