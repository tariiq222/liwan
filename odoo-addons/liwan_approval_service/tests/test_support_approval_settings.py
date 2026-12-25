# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user

from .common import ApprovalCase
from odoo.addons.liwan_api.tests.support_settings import (
    SupportApprovalAsserts,
    allow_support_approvals,
)

# liwan_operations links these capability groups to vendor support; the test gives them so the ACL lets the calls
# through to the fence in an install without that application.
SUPPORT_GROUPS = (
    'liwan_core.group_vendor_support',
    'liwan_approval_service.group_cap_operations_requests_read',
    'liwan_approval_service.group_cap_operations_requests_create',
    'liwan_approval_service.group_cap_operations_monitoring_read',
    'liwan_approval_service.group_cap_operations_processes_manage',
)


class TestProcessSupportApprovalSettings(SupportApprovalAsserts, ApprovalCase):
    """A process, its stages and its published definitions say who approves, whichever application owns them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(
            cls.env, login='apr_process_support', groups=','.join(SUPPORT_GROUPS),
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )

    def setUp(self):
        super().setUp()
        # An application grants support the process capability (liwan_operations does); the fence is what refuses here.
        self.patch(type(self.service), '_liwan_has_capability', lambda *args, **kwargs: True)

    def stages(self):
        return [{'name': 'Review', 'reviewer_ids': self.reviewer.ids}]

    def test_support_creates_configures_publishes_and_archives_no_process(self):
        published = self.published_process()
        draft = self.process_as(self.manager).create({'name': 'Draft'})
        ready = self.process_as(self.manager).create({'name': 'Ready'})
        ready.action_configure(0, 'Ready', '', 'approval', self.stages())
        for label, call in (
            ('create', lambda: self.process_as(self.support).create({'name': 'By support'})),
            ('configure', lambda: draft.with_user(self.support).action_configure(0, 'Draft', '', 'approval', self.stages())),
            ('publish', lambda: ready.with_user(self.support).action_publish(ready.revision)),
            ('archive', lambda: published.with_user(self.support).action_archive(published.revision)),
            ('itself as a reviewer', lambda: ready.step_ids.with_user(self.support).sudo().write({
                'reviewer_ids': [Command.link(self.support.id)],
            })),
        ):
            with self.subTest(refused=label):
                self.assert_approval_refused_in_orm(call, label)
        self.env.invalidate_all()
        self.assertEqual((draft.revision, ready.state, published.state), (0, 'draft', 'published'))
        self.assertFalse(self.support_entries())

    def test_support_configures_a_process_while_the_switch_is_on(self):
        allow_support_approvals(self.env)
        process = self.published_process(user=self.support)
        self.assertEqual(process.state, 'published')
        self.assertLessEqual(
            {'liwan.operation.process', 'liwan.operation.process.step', 'tier.definition'},
            {entry.after['model'] for entry in self.support_entries() if entry.after},
        )
