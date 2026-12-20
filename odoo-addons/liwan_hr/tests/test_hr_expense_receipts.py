# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .expense_claim_case import CLAIMS, PIXEL, ExpenseClaimCase

LINE = 'liwan.hr.expense.line'


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseReceipts(ExpenseClaimCase):
    """Receipts on a claim line: the routes, the download, and the attachment guard that freezes them after submit."""

    def path(self, claim, line=None, tail=''):
        line = line or claim['lines'][0]
        return f"{CLAIMS}/{claim['id']}/lines/{line['id']}/attachments{tail}"

    def attachments(self, claim):
        return self.env['ir.attachment'].search([('res_model', '=', LINE), ('res_id', 'in', [line['id'] for line in claim['lines']])])

    def as_user(self, user, model='ir.attachment'):
        return self.env[model].with_user(user).with_context(allowed_company_ids=self.company.ids)

    # --- the routes --------------------------------------------------------------------------------------

    def test_a_claimant_uploads_lists_downloads_and_deletes_a_receipt_on_a_draft(self):
        claim = self.draft()
        receipt = self.receipt(self.claimant, claim)
        self.assertEqual(set(receipt), {'id', 'name', 'mimetype', 'url'})
        self.assertEqual((receipt['name'], receipt['mimetype']), ('receipt.png', 'image/png'))
        self.assertEqual(receipt['url'], self.path(claim, tail=f"/{receipt['id']}/download"))
        self.assertFalse(self.attachments(claim).public)
        listed = self.ok(self.call(self.claimant, 'GET', self.path(claim)))
        self.assertEqual(listed, {'items': [receipt], 'total': 1})
        self.assertEqual(self.get(self.claimant, claim['id'])['lines'][0]['attachments'], [receipt])
        download = self.call(self.claimant, 'GET', receipt['url'])
        self.assertEqual((download.status_code, download.content), (200, base64.b64decode(PIXEL)))
        self.assertEqual(download.headers['X-Content-Type-Options'], 'nosniff')
        deleted = self.call(self.claimant, 'DELETE', self.path(claim, tail=f"/{receipt['id']}"))
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertFalse(self.attachments(claim))

    def test_an_upload_is_checked_for_its_name_content_and_type(self):
        claim = self.draft()
        for body in (
            {'name': 'a.png', 'data': 'not base64 !'},
            {'name': '../a.png', 'data': PIXEL},
            {'name': 'a.pdf', 'data': PIXEL},
            {'name': 'a.png', 'data': base64.b64encode(b'MZ\x90\x00 an executable').decode()},
            {'name': 'a.png', 'data': PIXEL, 'public': True},
            {'data': PIXEL},
        ):
            with self.subTest(name=body.get('name')):
                self.refused(self.call(self.claimant, 'POST', self.path(claim), body), 422, 'invalid')
        self.assertFalse(self.attachments(claim))

    def test_a_receipt_is_reached_through_its_own_claim_and_line_only(self):
        first, second = self.draft(), self.draft()
        receipt = self.receipt(self.claimant, first)
        self.refused(self.call(self.claimant, 'GET', self.path(second, first['lines'][0], f"/{receipt['id']}/download")), 404)
        self.refused(self.call(self.claimant, 'GET', self.path(first, second['lines'][0], f"/{receipt['id']}/download")), 404)
        self.refused(self.call(self.claimant, 'DELETE', self.path(first, tail='/999999')), 404)
        self.refused(self.call(self.claimant, 'GET', self.path(first, {'id': 999999})), 404)
        self.assertEqual(self.attachments(first).ids, [receipt['id']])

    def test_a_receipt_of_another_employee_is_neither_listed_downloaded_nor_changed(self):
        claim = self.draft()
        receipt = self.receipt(self.claimant, claim)
        for user in (self.colleague, self.manager, self.hr, self.officer):
            with self.subTest(user=user.login):
                self.refused(self.call(user, 'GET', self.path(claim)), 404)
                self.refused(self.call(user, 'GET', receipt['url']), 404)
                self.refused(self.call(user, 'POST', self.path(claim), {'name': 'x.png', 'data': PIXEL}), 404)
                self.refused(self.call(user, 'DELETE', self.path(claim, tail=f"/{receipt['id']}")), 404)

    def test_the_reviewers_read_the_receipts_of_a_submitted_claim_and_change_none(self):
        claim = self.submitted()
        receipt = claim['lines'][0]['attachments'][0]
        for user in (self.manager, self.hr):
            with self.subTest(user=user.login):
                self.assertEqual(self.call(user, 'GET', receipt['url']).status_code, 200)
                self.assertEqual(self.ok(self.call(user, 'GET', self.path(claim)))['total'], 1)
                self.refused(self.call(user, 'POST', self.path(claim), {'name': 'x.png', 'data': PIXEL}), 403)
                self.refused(self.call(user, 'DELETE', self.path(claim, tail=f"/{receipt['id']}")), 403)

    def test_the_claimant_changes_no_receipt_once_the_claim_is_submitted(self):
        claim = self.submitted()
        receipt = claim['lines'][0]['attachments'][0]
        self.refused(self.call(self.claimant, 'POST', self.path(claim), {'name': 'x.png', 'data': PIXEL}), 409, 'conflict')
        self.refused(self.call(self.claimant, 'DELETE', self.path(claim, tail=f"/{receipt['id']}")), 409, 'conflict')
        self.assertEqual(self.attachments(claim).ids, [receipt['id']])
        # A withdrawn claim is a draft again and its receipts are editable.
        back = self.ok(self.step(self.claimant, claim, 'withdraw'))
        self.assertEqual(self.call(self.claimant, 'DELETE', self.path(back, tail=f"/{receipt['id']}")).status_code, 204)

    # --- the guard on the attachment model ---------------------------------------------------------------

    def line_record(self, claim):
        return self.env[LINE].browse(claim['lines'][0]['id'])

    def values(self, line, **extra):
        return {'name': 'r.png', 'raw': base64.b64decode(PIXEL), 'res_model': LINE, 'res_id': line.id, **extra}

    def test_the_guard_lets_only_the_claimant_attach_to_their_own_draft(self):
        line = self.line_record(self.draft())
        for user in (self.colleague, self.manager, self.hr):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.as_user(user).create(self.values(line))
        mine = self.as_user(self.claimant).create(self.values(line))
        self.assertEqual(mine.res_id, line.id)

    def test_the_guard_refuses_a_public_receipt_and_a_move_by_someone_else(self):
        first, second = self.draft(lines=[self.line(5, self.category), self.line(6, self.category)])['lines']
        line = self.env[LINE].browse(first['id'])
        with self.assertRaises(AccessError):
            self.as_user(self.claimant).create(self.values(line, public=True))
        mine = self.as_user(self.claimant).create(self.values(line))
        with self.assertRaises(AccessError):
            mine.write({'public': True})
        mine.write({'res_id': second['id']})
        self.assertEqual(mine.res_id, second['id'])
        with self.assertRaises(AccessError):
            self.as_user(self.colleague).browse(mine.id).write({'res_id': first['id']})

    def test_the_guard_freezes_every_receipt_of_a_submitted_claim(self):
        claim = self.submitted()
        line = self.line_record(claim)
        receipt = self.as_user(self.claimant).browse(claim['lines'][0]['attachments'][0]['id'])
        with self.assertRaises(AccessError):
            self.as_user(self.claimant).create(self.values(line))
        with self.assertRaises(AccessError):
            receipt.write({'name': 'other.png'})
        with self.assertRaises(AccessError):
            receipt.unlink()
        self.assertTrue(receipt.exists())

    def test_the_guard_does_not_stop_the_server_from_cleaning_up(self):
        claim = self.draft()
        self.receipt(self.claimant, claim)
        line = self.line_record(claim)
        line.sudo().unlink()
        self.assertFalse(self.attachments(claim))

    def test_a_claim_written_with_lines_keeps_the_receipts_of_the_lines_it_keeps(self):
        claim = self.draft(lines=[self.line(5, self.category), self.line(6, self.category)])
        keep, drop = claim['lines']
        self.receipt(self.claimant, claim, keep)
        self.receipt(self.claimant, claim, drop)
        row = self.as_user(self.claimant, 'liwan.hr.expense.claim').browse(claim['id'])
        row.action_edit(claim['revision'], {'lines': [{**self.line(5, self.category), 'id': keep['id']}]})
        remaining = self.env['ir.attachment'].search([('res_model', '=', LINE), ('res_id', 'in', [keep['id'], drop['id']])])
        self.assertEqual(remaining.mapped('res_id'), [keep['id']])
        self.assertEqual(row.line_ids.ids, [keep['id']])
