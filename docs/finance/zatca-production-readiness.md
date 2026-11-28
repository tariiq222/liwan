# ZATCA: what is ready, and what only the owner can release

Status: **sandbox and simulation implemented; production paused** (2026-11-28). The owner approved the environment
policy ([policy](../superpowers/specs/2026-10-20-zatca-production-policy.md)): D1, D2 to D4 and D6 are decided, D5
remains a release gate, and the developer sandbox and the FATOORA simulation (`preprod`) are usable. Entering `prod`
answers 422 `zatca_mode_not_allowed` until the policy's P11 go-live evidence (D1: the reference taxpayer's simulation
set), the D5 terms update and a separate release authorization. Until then no production environment is entered and no
onboarding, submission, retry or native stock cron call reaches the gateway; a company stored at `prod` refuses every
environment change, and nothing resets its credentials or the submission hash. This page states the requirement and the
local implementation; it is not a release or deployment approval.

## Ready and tested (sandbox and simulation)

| Need | Where | Evidence |
| --- | --- | --- |
| Onboarding per sales journal (compliance CSID, compliance checks, production CSID) | `POST /zatca/journals/<id>/onboard`, `models/zatca_service.py` | `tests/test_finance_zatca_flow.py` against a fake gateway that answers the sandbox URL |
| Submission, retry, no double submission, state kept on the document | `POST /invoices/<id>/zatca/submit`, `/retry` | same file; a document already accepted is `invalid_state` |
| Rejection, outage and local failure told apart | `serializers/zatca.py` (`rejected`, `retry`, `blocked`, `unauthorized`) | same file |
| Standard (clearance) and simplified (reporting) invoices, with their credit and debit notes | stock `l10n_sa_edi`, `mode` in the submission | `tests/test_finance_zatca.py` |
| Backlog counts and the **work list of stuck documents** | `GET /zatca/status` (`backlog`), `GET /zatca/documents?state=` | `TestFinanceZatcaWorkList` |
| Environment admission told to the client | `GET /zatca/status` (`onboarding_available`), `POST /zatca/mode` | `tests/test_zatca_environment.py` (the gate's run is recorded with its change) |
| Keys, CSR, CSIDs and raw responses never leave the service | `secret_keys` assertions on every response and on the logs | `tests/test_finance_zatca*.py` |
| Connection status per company | `liwan_finance` registers `zatca` as an external provider of `liwan_integrations_sa` | derived from the sales journals at read time, nothing stored |

`onboarding_available` is the server's own mode-admission answer, not a reading of `api_mode`: true in sandbox and
simulation, false for a runtime mode that is not admitted, including a stored production. The embedded finance setup
readiness and the `api_mode` enum are unchanged, and a stored `prod` value is still recognized and reported.

Secrets are per company already: the private key and the CSIDs live on the company and its journals in stock models, one
database per tenant. Stock simulation support and its access stay: the gateway host is already on the Odoo egress
allow-list for all three phases.

## What a move to production needs

1. **P11 go-live evidence**: the reference taxpayer's simulation set through the LiwanOS UI (a standard invoice
   cleared, a simplified invoice reported, a credit and a debit note of each kind, one rejected document followed by a
   corrected one, and a renewal), its FATOORA simulation statistics kept as release evidence, the Odoo tests of the
   mode route, audit entry, alerts and refusals, and a passing independent review.
2. **D5 terms**: the P9 responsibility split stated in the SaaS terms before the first production tenant.
3. **A per-company production switch after P11** (D6: the authorized customer switches its own company), with
   re-onboarding of every sales journal through the production portal. Production stays one-way once a production
   submission succeeds.
4. **A real-gateway test lane** that is never part of CI (it needs a real OTP and taxpayer): a documented manual procedure
   with its evidence, run by the owner or a delegate against the simulation environment.
5. **A tax review** by a qualified Saudi accountant of the seller and buyer data, the document types and the tax
   categories the company uses.

## What stays outside the code

Passing the sandbox or the SDK is not ZATCA approval; each taxpayer completes onboarding and the compliance checks in
production. LiwanOS never claims compliance because the code is complete.
