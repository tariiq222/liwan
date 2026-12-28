# liwan_payments_notify

Bridge (rank 5, `auto_install` on the shared services `liwan_payments` and `liwan_notify`). It mails a customer an invoice
or a credit note, by itself only the invoice issued for an online payment, the credit note of its refund and the one of what nobody
paid of a cancelled order, and defines no model, route, capability or
setting.

## The shared entry

It fills the mail hooks `liwan_payments` declares in `models/account_move.py`, whose docstrings are the contract:

- `account.move._liwan_mail_to_customer(resend=False)` returns one `MailOutcome(code, reason)` per document.
- `account.move._liwan_mail_online_documents()` does the same for the documents of online orders that are mailed by themselves, and
  rings the readers of those orders for a customer without an address and for a credit note too large to mail.
- `account.move._liwan_mail_delivery()` tells how the mail of each document stands. It reads the mail rows through the outbox
  of `liwan.mail.send`, so the caller must have checked its right to the documents.
- `account.move._liwan_redirect_customer_mail()` is called by the owner of a rule that gives documents another partner
  or another address: Finance, when a contact leaves its customer and when the email of a partner changes. A mail that has not left and would go to an address the document no longer
  has is cancelled, and the document counts as not sent again. Letter case, a display name and surrounding spaces do not
  make another address (`same_mail_address` of `liwan_notify`). The cron is woken and mails the invoice of an online
  payment to the new address, inside the two-day window below; the credit note of a refund or unpaid part goes there with the finishing
  cron of `liwan_payments`, which is woken too. Another document is sent again by whoever sent it.

Every caller shares one kind of mail, `payments.invoice`. A resend is refused while a mail waits, and queues one more row
otherwise; the sent flag stays. A mail that failed for good keeps the flag too, so nothing mails that address again by itself.

## What an online payment mails, and when

- `payment.transaction._send_invoice` is overridden without `super()`. Every stock path ends there: the post-processing
  of a payment, which wakes stock's cron, and that cron, `_cron_send_invoice`.
- The hourly cron of `liwan_payments` mails the credit note of each refund and of each unpaid part, and what stock's cron left (below).
- Only the invoices of a transaction of a confirmed order are mailed by `_send_invoice`, whoever calls. The payment of a statement, of a
  subscription or of an invoice link carries invoices too, and none of them is mailed here.
- An invoice staff issued earlier is mailed too, once, when the online payment carries it. That holds for a staff
  quotation only, and only when the checkout was opened before the confirmation: afterwards the order's pay link answers
  409 `not_payable`. An online order's payment carries no staff invoice.
- A document is mailed when it is a posted customer invoice or credit note, was not mailed and `_is_ready_to_be_sent()`
  says so. That is false while an electronic document waits, so a ZATCA invoice leaves only once ZATCA accepted it. That
  acceptance does not wake the cron: stock (`account.edi.document._process_job`) looks whether the invoice became ready before it
  writes the document as sent. The invoice leaves with the next run, woken by another payment or daily. It is false for good
  for an invoice of another ZATCA environment than the company's (Finance), so no switch to production mails a test document.
- One row of `liwan.mail.send` (kind `payments.invoice`) per invoice, to the invoice contact's address, else that
  of the customer it is booked on (`document_mail_address` of `liwan_notify`, which the payment reminders use too). It
  carries the stock report `account.account_invoices` with the ZATCA XML embedded, and an Arabic then English body.
- The attachment keeps stock's file name, the one ZATCA defines, when the company has a VAT number. Without one it is
  named after the invoice's display name. The rule is `account.move._liwan_pdf_filename(report)` of `liwan_payments`.
- A PDF over the mail limit is replaced by the invoice's pay page link. That page says the invoice is paid and starts no
  payment; it does not offer the PDF. It serves invoices only, so a credit note over the limit is not mailed (`too_large`),
  which is logged.

## When an invoice counts as sent

`is_move_sent` is written in the transaction that queued the mail, after `_liwan_send` returned its row.

- A tenant that is not active (unpaid, suspended or expired) or a demo: nothing is rendered, mailed, marked or rung. The
  invoices still inside the window of the caller go out once it is active again.
- No sender, or a domain that may not send: asked once per company and call before anything is rendered. Nothing
  is queued, and the next run tries again.
- No deliverable address: the holders of `payments.orders.read` get one bell row per document
  (`payments.invoice_without_address`), which names the document and its company and shows only where the reader still
  holds the capability. The document is mailed by a later run once an address exists. Only `_liwan_mail_online_documents` rings it: other
  callers get the outcome `no_address` and tell their own readers.
- A credit note too large to mail: the same readers get one bell row (`payments.document_too_large`), once per note. That row is
  also what keeps `_liwan_mail_online_documents` from rendering the note again, so it is never mailed by itself afterwards; staff
  may still send it through the shared entry.
- A failed render or send: undone in the invoice's own savepoint, the other invoices go on.
- An invoice another transaction holds is left to the next run, and the flag is read again under the lock.
- An invoice reset to draft: its mail that has not left is cancelled and the flag cleared, so it is mailed again after its
  next posting. When the mail had left, the invoice stays sent.
- Stock's cron looks only at payments whose last change is within two days. The hourly cron of `liwan_payments` offers what is
  still not mailed for 30 days (its README, "A document that was not mailed yet").

## The check at delivery

A correction, a reset or a switch of the ZATCA environment that ran beside the queuing may not have seen the queued mail, and
a mail a ceiling deferred waits long after its checks. So `mail.mail.send` (`models/mail_mail.py`) checks each mail of this
kind again just before the transport, with the document, its contact and the customer it is booked on locked until the
delivery ends:

- **It leaves** when the document is still posted and `_is_ready_to_be_sent()`, and its address is still the document's. The
  company is read, not locked: a ZATCA submission holds that row through its call to the authority, so a lock would delay
  the mail of every accepted invoice and refuse the submissions during an SMTP session. A switch that commits between the
  check and the transport does not stop that one mail.
- **It is cancelled** otherwise, with the reason in `failure_reason` (`document_not_ready` or `recipient_changed`) and one log
  line of record ids. The document counts as not sent again unless another mail of it was sent or may still leave, the rule
  a mail taken back follows too (`liwan.mail.send._liwan_none_left`). The cron that mails the document by itself is woken (`_liwan_wake_mail`): stock's, and for a
  credit note the finishing cron of `liwan_payments`, since stock's never looks at a refund.
- **It stays queued** when another transaction holds one of these records or changed it after the snapshot of the sender. The
  mail queue is woken a minute later, since its own run is hourly.

Each mail has a connection of its own, and the mail cron commits after each. When the mail server does not answer, the run
stops there: that mail follows the retries of `liwan_notify`, and the ones not tried yet stay queued for the next run.

## One run

One call renders and queues at most `MAX_INVOICES_PER_RUN` invoices, all companies together, and renders every PDF before
it queues the first mail: queuing holds the tenant's mail slot lock until the transaction ends. After `RENDER_SECONDS` it
starts no other PDF and queues what is ready, because Odoo kills a cron worker at 120 seconds. The batch is drawn at
random, so invoices that fail every time cannot keep the others out, and invoices without an address take no place in it.
A call wakes the cron for the rest only when it queued at least one mail. Each immediate rerun therefore leaves fewer
invoices waiting, and a run that queues nothing leaves them to the next wake-up or the daily run.

## Environment

The code runs in the environment of its caller, the superuser `base.user_root` for stock's cron, and in the company of each
invoice, so it holds no `sudo()`. Queuing a mail commits nothing, so a caller may hold a savepoint. `send` commits only with
`auto_commit`. Log lines carry record ids, refusal codes and exception classes only.

## Removal

Two overrides are a local workaround (entry 9 of section 9 in `docs/odoo-update-assessment.md`), because `liwan_notify`
cancels mail stock builds (owner decision 2026-12-06). Remove both when that block is lifted:

- `payment.transaction._send_invoice`, which replaces stock's.
- `account.move.button_draft`, which only takes back the mail queued here.

The mail hooks above are open to other callers, so decide then what replaces them.
