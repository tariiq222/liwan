# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

LOOPS = 10  # how often one job of Odoo calls its cron at least while records remain


class MailRuns:
    """The finishing cron as Odoo runs it, seen from the documents it offers to the mail; its commits are no-ops in a test."""

    def run_jobs(self, offers=float('inf'), limit=30):
        """Run the cron until Odoo would leave it to the next hour, with time for ``offers`` calls of the mail a job.

        As ``ir.cron._run_job``: the time of a job is one for all its calls, the cron is called again while it did something
        and something remains, and a new job follows at once while something remains. Returns ``(jobs, calls of the mail)``.
        """
        progress = {}
        offered = []

        def commit(_cron, processed=0, *, remaining=None, **_):
            progress['done'] += processed
            progress['remaining'] = max(progress['remaining'] - processed, 0) if remaining is None else remaining
            return max(offers - len(offered[-1]), 0)

        Move = type(self.env['account.move'])
        mail = Move._liwan_mail_online_documents
        with (
            patch.object(type(self.env['ir.cron']), '_commit_progress', commit),
            patch.object(Move, '_liwan_mail_online_documents', lambda moves: offered[-1].append(moves.ids) or mail(moves)),
        ):
            while len(offered) < limit:
                offered.append([])
                for _loop in range(LOOPS):
                    progress.update(done=0, remaining=0)
                    self.env['liwan.payments.service']._liwan_cron_finish_due_invoices()
                    if not progress['remaining'] or not progress['done']:
                        break
                if not progress['remaining']:
                    self.env.invalidate_all()
                    return len(offered), sum(map(len, offered))
        return self.fail('the run never ends')

    def let_days_pass(self, transactions, days):
        """Move ``transactions``, the last try of each and their documents ``days`` back in time."""
        self.age(transactions, days=days)
        self.env.cr.execute(
            "UPDATE payment_transaction SET liwan_invoice_tried_at = liwan_invoice_tried_at - %s * interval '1 day' WHERE id IN %s",
            [days, tuple(transactions.ids)],
        )
        self.age_documents(transactions.invoice_ids, days)

    def age_documents(self, documents, days):
        """Move the date of ``documents`` ``days`` back in time."""
        self.env.flush_all()
        if documents:
            self.env.cr.execute('UPDATE account_move SET invoice_date = invoice_date - %s WHERE id IN %s', [days, tuple(documents.ids)])
        self.env.invalidate_all()
