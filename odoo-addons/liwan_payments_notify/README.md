# liwan_payments_notify

Bridge (rank 5, `auto_install` on the shared services `liwan_payments` and `liwan_notify`). It mails the customer the
invoice issued for an online payment and defines no model, route, capability or setting.

## What is mailed, and when

- `payment.transaction._send_invoice` is overridden without `super()`. Every stock path ends there: the post-processing
  of a payment, which wakes stock's cron, and that cron, `_cron_send_invoice`.
- An invoice is mailed when it is a posted customer invoice, was not mailed and `_is_ready_to_be_sent()` says so. That
  is false while an electronic document waits, so a ZATCA invoice leaves only once ZATCA accepted it. That acceptance
  does not wake the cron: stock (`account.edi.document._process_job`) looks whether the invoice became ready before it
  writes the document as sent. The invoice leaves with the next run, woken by another payment or daily.
- One row of `liwan.mail.send` (kind `payments.invoice`) per invoice, to the customer's address, else its company's. It
  carries the stock report `account.account_invoices` with the ZATCA XML embedded, and an Arabic then English body.
- A PDF over the mail limit is replaced by the invoice's pay page link. That page says the invoice is paid and starts no
  payment; it does not offer the PDF.

## When an invoice counts as sent

`is_move_sent` is written in the transaction that queued the mail, after `_liwan_send` returned its row.

- No sender, a demo, or a domain that may not send: asked once per company and call before anything is rendered. Nothing
  is queued, and the next run tries again.
- No deliverable address: the holders of `payments.orders.read` get one bell row per invoice
  (`payments.invoice_without_address`). The invoice is mailed by a later run once an address exists.
- A failed render or send: undone in the invoice's own savepoint, the other invoices go on.
- An invoice another transaction holds is left to the next run, and the flag is read again under the lock.
- Stock's cron looks only at payments whose last change is within two days.

## Environment

The code runs as the superuser of the caller, `base.user_root` for stock's cron, in the company of each invoice, so it holds
no `sudo()`. It commits nothing, so a caller may hold a savepoint. Log lines carry record ids, refusal codes and
exception classes only.

## Removal

The override is a local workaround (entry 8 of section 9 in `docs/odoo-update-assessment.md`): `liwan_notify` cancels
mail stock builds (owner decision 2026-12-06). Remove it when that block is lifted.
