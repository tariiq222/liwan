# ZATCA readiness and recovery

LiwanOS permits ZATCA onboarding and submission in the developer sandbox, the FATOORA simulation (`preprod`) and production; a company moves forward only and never leaves production. An authorized user can read the current mode, pending work and journal expiry on the finance ZATCA page. The scheduler runs the stock EDI fallback hourly and preserves its immediate triggers and error handling.

## Before a company enters an environment

- The taxpayer supplies the OTP through the authorized UI and retains control of portal credentials. A pilot simulation with its outcomes is optional. [ZATCA educational library](https://zatca.gov.sa/en/E-Invoicing/Introduction/Guidelines/Pages/default.aspx)
- Record the certificate validity from the certificate and plan against the 30, 7, 1 and 0 day notifications. ZATCA describes renewal before expiry, but the pinned Odoo journal rejects it until expiry (D3, 2026-12-09), so plan for the outage window on the expiry day: prepare a production OTP from the FATOORA portal and onboard the journal again that day. LiwanOS refuses an earlier onboarding of a production journal (422 `zatca_certificate_still_valid`, with the exact end), except for a certificate ZATCA refuses (401 or 403, the `unauthorized` state, for example after a revocation in FATOORA): onboard that journal again with a new production OTP at once, then send the refused documents again. [ZATCA detailed technical guideline](https://www.zatca.gov.sa/en/E-Invoicing/Introduction/Guidelines/Documents/E-invoicing-Detailed-Technical-Guideline.pdf)
- The customer acknowledges the responsibility split in the product before switching to production: it owns portal access, OTPs, revocation and invoice data; LiwanOS owns signing, chaining, XML generation and submission behavior. A sandbox result is not ZATCA approval.

## Onboarding a journal again

- A journal is one EGS unit. Onboarding it again, after its certificate ended or ZATCA refused it, keeps the invoice counter (ICV) going: the next document takes the counter the journal had reached, or the number above the last document in the chain if that is higher. The counter never restarts at 1, and no number goes to two documents.
- The previous-invoice hash also goes on from the last document ZATCA answered. A document that waited for an answer still blocks the next one after the new onboarding, as before.
- Documents released by the onboarding (the ones ZATCA refused for their certificate, 401 or 403) give their number up and take a new one when they are sent again. A document ZATCA rejected with a validation error gave its number up earlier; that number is not handed out again either.
- Switching the company to a later environment (sandbox to simulation or production) resets the hash, so the first document of the new environment carries the initial hash. The counter still goes on from the journal's last number.
- LiwanOS onboards the journal again through the full onboarding (new compliance and production certificates). It does not use the renewal call: it cannot follow an environment switch or a revocation.
- Before the first production document, confirm the counter continuing past 1 with ZATCA on the simulation environment.

## Recover a tenant after data loss

1. Freeze ZATCA submissions and document generation for the affected EGS units while preserving the current database, filestore and incident logs. Identify the exact tenant, company and sales journal. Keep the original backup read-only. A restored copy must have network submissions disabled.
2. On the isolated restored copy, record the backup boundary and the latest available original UUID, invoice counter, document hash and chain link for each affected journal. Compare against accepted, rejected and unresolved documents from the incident period using the taxpayer's FATOORA evidence and retained original XML. A rejection still matters to chain continuity. Keep private keys, OTPs, tokens and raw credential material out of incident records. [ZATCA detailed technical guideline, chain examples](https://www.zatca.gov.sa/en/E-Invoicing/Introduction/Guidelines/Documents/E-invoicing-Detailed-Technical-Guideline.pdf)
3. Have accounting and the operator reconcile each document and its external outcome before proposing recovery. Preserve original evidence for uncertain outcomes and seek the taxpayer's ZATCA guidance where necessary. A corrected rejection and a timed-out submission are separate cases. Do not overwrite hash heads, renumber or blindly resend.
4. Approve a recovery plan specific to the affected EGS and document sequence. Confirm certificate state and current gateway rules before resuming. If data loss interrupted e-invoice generation, the taxpayer follows the applicable failure notification procedure. [ZATCA failure notification](https://zatca.gov.sa/en/E-Invoicing/FailureNotifications/Pages/VerifyTaxpayer.aspx)
5. Record reconciliation, approvals, exact restore identity and the first verified post-recovery state before restoring normal operation. Customer-hosted operators follow the same controls locally without a LiwanOS vendor connection.
