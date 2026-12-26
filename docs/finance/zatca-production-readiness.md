# ZATCA: what is ready, and what only the owner can release

Status: **sandbox, simulation and production implemented; production released** (owner decision 2026-12-09). The
environment policy ([policy](../superpowers/specs/2026-10-20-zatca-production-policy.md)) is fully decided. The
authorized customer switches its own company forward, directly from sandbox or simulation, after the server checks
complete company data, no rejected, blocked or in-flight document (one sent without an answer) and an explicit responsibility acknowledgement (P9). Moving out of
production is impossible. This page states the requirement and the local implementation; it is not a deployment approval.

## Ready and tested

| Need | Where | Evidence |
| --- | --- | --- |
| Onboarding per sales journal (compliance CSID, compliance checks, production CSID) | `POST /zatca/journals/<id>/onboard`, `models/zatca_service.py` | `tests/test_finance_zatca_flow.py` against a fake gateway that answers the sandbox URL |
| Submission, retry, no double submission, state kept on the document | `POST /invoices/<id>/zatca/submit`, `/retry` | same file; a document already accepted is `invalid_state` |
| Rejection, outage and local failure told apart | `serializers/zatca.py` (`rejected`, `retry`, `blocked`, `unauthorized`) | same file |
| Standard (clearance) and simplified (reporting) invoices, with their credit and debit notes | stock `l10n_sa_edi`, `mode` in the submission | `tests/test_finance_zatca.py` |
| Backlog counts and the **work list of stuck documents** | `GET /zatca/status` (`backlog`), `GET /zatca/documents?state=` | `TestFinanceZatcaWorkList` |
| Environment switch | `GET /zatca/status` (`api_mode`), `POST /zatca/mode` | `tests/test_zatca_environment.py` (the gate's run is recorded with its change) |
| Keys, CSR, CSIDs and raw responses never leave the service | `secret_keys` assertions on every response and on the logs | `tests/test_finance_zatca*.py` |
| Connection status per company | `liwan_finance` registers `zatca` as an external provider of `liwan_integrations_sa` | derived from the sales journals at read time, nothing stored |

Secrets are per company already: the private key and the CSIDs live on the company and its journals in stock models, one
database per tenant. Stock simulation support and its access stay: the gateway host is already on the Odoo egress
allow-list for all three phases.

## One environment per establishment

The environment is the root company's and every branch follows it, archived ones included. Only a session on the root
switches it; the checks before a switch cover every branch and name the one that stops it. A journal is linked by itself: after the
switch each branch journal needs its own one-time password.

## Test documents

A sales journal counts as linked only with a certificate of the **production** environment. With a sandbox or simulation
certificate alone, a VAT-registered company posts no sales invoice: 422 `zatca_not_onboarded` with `details.reason`
`test_link`, and the setup page lists `zatca_test_environment`. Otherwise a customer could issue tax invoices that ZATCA
never receives.

A test installation sets `LIWAN_ZATCA_TEST_DOCUMENTS=1` in the environment of the Odoo process: exactly `1`, any other value is no.
It is never a database setting, so no tenant and no user can turn it on.

| Installation | Value | Checked by |
| --- | --- | --- |
| Staging | `1` in the shared env file, before the release that carries this rule; recreate the `odoo` containers, then read `test_documents_allowed: true` in `GET /api/v1/finance/zatca/status` | [A4.24](../operations/environment-bringup.md) |
| Every other environment, `production` and `production-liwan` included | empty | `deploy/release/bringup.py` decides by the environment name and refuses any value from the shared env file, the release config or the process environment (`shared-required-values`) |

While it is set, the ZATCA page and the setup page say so, and each document posted leaves an audit row `zatca_test_document_issued`.

## What production needs

1. **Responsibility acknowledgement (P9, D5)**: the switch to production requires the customer's explicit
   acknowledgement in the product; the owner updates the external SaaS terms.
2. **Re-onboarding** of every sales journal, of every branch too, through the production portal after the switch. Production is one-way.
3. **Certificate expiry**: certificates cannot be renewed before expiry (Odoo limit, D3). Finance managers are notified
   30, 7, 1 and 0 days before expiry; plan the renewal for the day it expires. The onboarding route refuses a production
   journal whose certificate is still valid (422 `zatca_certificate_still_valid`).
4. **A real-gateway test lane** that is never part of CI (it needs a real OTP and taxpayer): a documented manual
   procedure with its evidence, run by the owner or a delegate.
5. **A tax review** by a qualified Saudi accountant of the seller and buyer data, the document types and the tax
   categories the company uses.

## What stays outside the code

Passing the sandbox or the SDK is not ZATCA approval; each taxpayer completes onboarding and the compliance checks in
production. LiwanOS never claims compliance because the code is complete.
