# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.31.1 migration: one approval covers both stages of a manager who also approves for HR."""
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from .leave_approval_case import STAGE_MANAGER, STAGE_OFFICERS, LeaveApprovalCase
from odoo.addons.liwan_approval_service.models.common import TOKEN

SCRIPT = Path(__file__).parents[1] / 'migrations' / '19.0.1.31.1' / 'post-one-leave-approval.py'
PREVIOUS = '19.0.1.31.0'


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveOneApprovalMigration(LeaveApprovalCase):

    def migrate(self, version=PREVIOUS):
        spec = importlib.util.spec_from_file_location('post_one_leave_approval', SCRIPT)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def store_per_stage(self, process):
        process.with_context(_operations_write=TOKEN).write({'stage_approval_mode': 'per_stage'})
        return process

    def test_only_leave_processes_in_use_change(self):
        archived = self.store_per_stage(self.process)
        pending = self.approval_request(self.file_leave())
        self.assertEqual(pending.stage_approval_mode, 'per_stage')
        self.archive_process()
        published = self.publish_process([STAGE_MANAGER, STAGE_OFFICERS], mode='per_stage')
        draft = self.env['liwan.operation.process'].with_user(self.ops_admin).create({'name': 'Draft', 'execution_kind': 'hr_leave'})
        plain = self.env['liwan.operation.process'].with_user(self.ops_admin).create({'name': 'Plain'})
        plain.action_configure(0, 'Plain', '', 'approval', [{'name': 'Review', 'reviewer_ids': [self.reviewer().id]}], purpose='work')
        plain.action_publish(plain.revision)
        processes = archived | published | draft | plain
        revisions = processes.mapped('revision')
        self.migrate(version=False)
        self.assertEqual(set(processes.mapped('stage_approval_mode')), {'per_stage'}, 'a new installation has nothing to change')
        for _run in range(2):
            self.migrate()
            self.assertEqual([process.stage_approval_mode for process in (archived, published, draft, plain)],
                             ['per_stage', 'single', 'single', 'per_stage'])
            self.assertEqual((processes.mapped('revision'), pending.stage_approval_mode), (revisions, 'per_stage'))

    def reviewer(self):
        return self._user('lao_rv', 'Reviewer', ['liwan_core.role_employee', 'liwan_operations.role_operations_reviewer'])
