# Isolated business-continuity fixture

The [2026-12-29 topology](../../docs/operations/environment-bringup.md#liwan-topology) requires existing SaaS customers to
continue ordinary work at the last authorized local state while the ARM primary CP is unavailable. New administrative
mutations and privileged support without current validation fail closed; revoked support remains refused. The fixture
below selects `non_saas` explicitly and therefore does **not** establish that SaaS continuity/expiry/support contract.
Test that contract separately on isolated targets with an explicit runtime handoff; no live CP outage is authorized here.

This is a **native acceptance fixture**, not a second control-plane adapter or customer-provisioning path. It starts only a dedicated PostgreSQL 16 container, then uses the read-only Odoo source checkout with this LiwanOS worktree's addons and a private scratch-only config/data/log tree. It does not communicate with the management API, control-plane PostgreSQL, or worker. It does not prove Package 2 managed provisioning.

## Safety and ownership

- Exact dedicated Postgres project: `liwan-saas-outage-fixture`; container `liwan-saas-outage-fixture-postgres`; local bind `127.0.0.1:55439`; persistent volume `outage_pg`.
- Scratch DB: `liwan_scratch_p1outage`; Odoo loopback `127.0.0.1:18179`; Nuxt loopback `127.0.0.1:13109`.
- Recheck all ports immediately before starting. Never connect this fixture to PG 5432, control-plane PG 55432, management API 14179, or customer A/B ports. Do not use the shared `$ODOO_ROOT/odoo.conf`, Odoo data directories, or logs.
- Use only the cached `postgres@sha256:16bc17c64a573ef34162af9298258d1aec548232985b33ed7b1eac33ba35c229` image with `--pull never`; lifecycle verifies container image ID. No source image pulls. Keep synthetic credentials and the randomly generated Odoo database-manager master password only in the ignored mode-0600 `state/secrets.env` file and process environment; the rendered Odoo config is also mode 0600. The helper preserves an existing master password and migrates older private fixture state on `start`; never print these values.
- `stop` stops only the exact owned Odoo/Nuxt PIDs recorded by this fixture and the named Postgres service. It preserves database volume and evidence. Do not use `down -v`, `dropdb`, or remove state.
- No method in this fixture stops/inspects/mutates CP services. The future outage proof is a separate authorized window after runtime handoff; this fixture's baseline stage leaves CP untouched.

## Commands

Run `./deploy/control-plane-outage/outage-fixture status|prepare|start|probe|stop`. `prepare` creates (and refuses to overwrite) private local config, data/log/evidence dirs, and random synthetic credentials in ignored `state/`. It creates the isolated Compose PG service only after explicit operator execution. It uses an explicit fresh database and will refuse if that database already exists. Odoo modules: `liwan_core,liwan_platform,liwan_api,liwan_document_service,liwan_directory,liwan_documents,liwan_approval_service,liwan_notify,liwan_operations,liwan_ai,liwan_chat,liwan_integrations_sa,liwan_meetings,liwan_payments,liwan_tasks,liwan_ai_notify,liwan_integrations_notify,liwan_integrations_payments,liwan_orders,liwan_payments_notify,liwan_customers,liwan_products,liwan_crm,liwan_crm_meetings,liwan_crm_tasks,liwan_integrations_customers,liwan_payments_customers,liwan_payments_products,liwan_inbox,liwan_crm_inbox,liwan_pmo,liwan_meetings_pmo,liwan_operations_pmo,liwan_tasks_pmo,liwan_hr,liwan_hr_inbox,liwan_finance,liwan_purchase,liwan_api_account,liwan_hr_expense_finance,liwan_hr_finance,liwan_pmo_finance,liwan_products_account,liwan_appointments,liwan_sales,liwan_sales_crm,liwan_sales_finance,liwan_helpdesk,liwan_helpdesk_crm,liwan_helpdesk_documents,liwan_helpdesk_inbox,liwan_helpdesk_sales,liwan_helpdesk_tasks,liwan_telephony,liwan_inventory,liwan_api_stock,liwan_inventory_finance,liwan_inventory_sales,liwan_subscriptions,liwan_sales_subscriptions,liwan_subscriptions_finance,liwan_healthcare,liwan_queue`. New profile remains the selected explicit `non_saas` local-policy mode; support access default remains unchanged. The bootstrap creates one synthetic company-scoped administrator with `hr_manager` and `pmo_manager` grants via `liwan.access.service`; password is not logged.

The probe performs authenticated API reads (`/api/v1/projects`, `/api/v1/hr/employees`) and permitted writes (unique project, task, HR department and employee) through Nuxt's same-origin BFF and records sanitized result summaries. It does not clean up records. Do not run the full Playwright suite.

## Runtime assumptions

Use `/opt/homebrew/opt/node@22/bin/node` and its matching npm 10.9.7 (`PATH` prefix `/opt/homebrew/opt/node@22/bin`) and the Odoo interpreter `$ODOO_PYTHON` (default `$ODOO_ROOT/.venv/bin/python`, 3.12.13). Set `ODOO_ROOT` to the upstream Odoo checkout before any command; the scripts refuse to start without it. `prepare` refuses incorrect Node/Python major versions. Install independent web dependencies in this worktree with `npm ci --ignore-scripts`; run Nuxt `postinstall` here to create its independent generated state. Odoo runs from `$ODOO_ROOT` using stock addon roots plus this worktree's `odoo-addons` explicitly; no upstream source/config changes.

This fixture's local baseline can establish authenticated customer-session/API continuity independently from management services. It does not establish production readiness, domain/TLS, backup/restore, RPO/RTO, or managed customer creation. A real outage-window test must first obtain explicit handoff/authorization; it must stop only the separately owned management processes identified by that handoff.
