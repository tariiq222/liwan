# Repository layout and product state

Reference material moved out of `AGENTS.md`; the rules that always apply stay there.

## Product background

liwan (ليوان) is an Arabic-first unified business platform whose vision is to
be the shared foundation for all of a company's business applications, with
connected data, workflows, and permissions. Its breadth of ambition is
comparable to Odoo: replace fragmented systems and subscriptions with one
coherent platform that companies can adopt progressively, aiming to reduce
total subscription, integration, and operating cost. PMO and HR are initial
applications, not the full product definition. Sales, finance, purchasing and
inventory are implemented on `main`; other company functions remain part of
the broader vision, not claims of currently delivered functionality. See the owner-approved
[product definition](../../apps/web/PRODUCT.md) dated 2026-09-30. Current delivery
limits describe implementation stages, not permanent product exclusions.

## Repository layout

The authoritative addon list and ranks (0-2 foundation, 3 shared service, 4 application, 5 bridge,
6 customer overlay) are in `tools/arch_layers.json`; the entries below describe ownership, not the
complete list. Applications without an entry below: `liwan_finance` (Finance, `/api/v1/finance`) and
`liwan_helpdesk` (Support Desk, `/api/v1/helpdesk`, on the OCA 19.0 helpdesk engine limited to
`deploy/oca-addons.json`); the shared
service `liwan_payments` (online payments through the
tenant's own gateway account, `/api/v1/payments`). The AI registries live in `liwan_api`, and each
application declares its AI agent and tools in its own addon (see `liwan_ai` below).

Unmerged branches and local lanes are not tracked here; check live state with
`git branch --no-merged origin/main` and `npm run wt -- status`.

- `odoo-addons/liwan_core` depends on `base` only. It owns the access service, the system capabilities, the
  built-in `employee`, `system_admin` and `vendor_support` roles, assignments, access audit, migration and identity
  protection. Applications add their capabilities to the catalog through `liwan.access.service` hooks.
- `odoo-addons/liwan_platform` owns the tenant profile singleton and `root_company_id`, the tenant lifecycle
  (`liwan.entitlement.service`) and the read-only write fence (`models/read_only_guard.py`, which `LiwanBase` asks on every
  `create`, `write` and `unlink`): a write by or inside a read-only tenant, seat or branch is refused with 403
  `tenant_read_only`, `user_read_only` or `branch_read_only`. An addon extends the service through `super()` (each in its own
  `models/entitlement_service.py`) to register what a read still writes, the POSTs a read-only tenant keeps and the receipt
  routes that pass the tenant guard in every state; a model that must refuse with the fence's own code before its insert asks
  `write_refusal`. It extends the stock
  `web` session controller (`controllers/session.py`, hence `web` in its dependencies): the app-called
  `/web/session/get_session_info` stays open as the bus worker probe and answers only
  `websocket_worker_version`, with no session metadata.
- `odoo-addons/liwan_shared_dbselect` (foundation, rank 2, `installable: False`) is a server-wide module of the shared runtime only: its `post_load` replaces how Odoo lists databases (by explicit `CONNECT` grant); the one allowed R9 exception, in `docs/agents/odoo-rules.md`.
- `odoo-addons/liwan_api` owns shared `/api/v1` plumbing, common serializers,
  authentication, branding, and the shared test fixture. It does not import a
  pillar.
- `odoo-addons/liwan_api_account` (bridge, rank 5, `auto_install` on `liwan_api` and stock `account`) owns the
  establishment's one tax choice: whether it is VAT-registered and whether a typed price includes the tax, at
  `/api/v1/admin/company/tax` (`GET`/`PATCH`; reads need `settings.company.read`, writes
  `settings.company.vat.manage` in the root company and a root-company session). Stock
  `res.company.account_price_include` is the stored fact, declared a root-delegated company field so base copies
  the root's value to its active branches and refuses a branch that differs; the route answers
  `409 tax_mode_locked` once stock would refuse the change. A new establishment starts at "price includes tax",
  and every purchase tax without an override is set to "tax added" at install and after a chart is loaded. It has
  no `sudo()`.
- `odoo-addons/liwan_api_stock` (bridge, rank 5, `auto_install` on `liwan_api` and stock `stock`) owns the
  invariant that every company, branches and archived ones included, has one warehouse: stock creates one for
  the first company only, so `res.company.create` creates the missing one through stock's own
  `stock.warehouse.create` and `post_init_hook` backfills the existing companies. It defines no model and has no
  `sudo()`.
- `odoo-addons/liwan_notify` (shared service, rank 3) owns the notification bell:
  the generic `mail.message` columns `liwan_notification`, `liwan_notification_kind`
  and `liwan_notification_key` with its unique index, the `liwan.notify.registry`
  where applications register their notification kinds, delivery
  (`liwan.notify.service._liwan_deliver`) and `/api/v1/notifications`. It names no
  application.
- `odoo-addons/liwan_ai` (shared service, rank 3) runs the LiwanOS AI over the registries that `liwan_api` owns
  (`liwan.ai.tool.registry`, `liwan.ai.agent.registry`, `liwan.ai.knowledge.registry`, `liwan.ai.setting.registry` and
  the record checks of `liwan.ai.readiness`, composed through `super()` by each application): the catalog a user may use, the
  administrator's agent and tool settings that only narrow the catalog, the changes through the setting registry
  (`liwan.ai.setting.registry`: the fields of each application's settings model the free setup agent may propose and,
  after approval, change; declared by the application), the free help agent (key `ai_help`, tool
  `ai_help.search_guide` over `GET /api/v1/ai/help`: it answers how-to questions from the user guide shipped in
  `data/help/<lang>/<app>.md`, a draft until the owner reviews it, and reads no tenant record), the readiness check of the
  setup agent (`liwan.ai.readiness`: users without a role, unsaved settings, and the applications' main records declared
  through `_liwan_ai_record_checks`), the single `ai.assist.monthly` budget the setup and help conversations
  share (they never count against the package's messages), the
  per-user audit log `liwan.ai.audit`, the `ai.*` features and limits, the `ai.use` capability (granted to the employee role; its ACL and own-rows rule follow that capability group, and the monthly message limit counts tenant-wide), and
  the `/api/v1/ai/*` routes. A read-only tenant, seat or branch keeps the free help run (its audit and usage rows) and the
  withdrawal of the acknowledgement, which `liwan_ai` registers with the platform's read-only fence in its own
  `models/entitlement_service.py`; a paid or setup run is refused where it starts (`liwan.ai.audit`, 403
  `tenant_read_only`, `user_read_only` or `branch_read_only`). It knows no application and
  holds no language-model code. An application registers its agent, tools, knowledge sources, settings and readiness
  checks inside its own addon, in the `liwan_api` registries, without depending on `liwan_ai`; no AI bridge remains, and
  `tools/new_app.py` generates that registration inside every new application. The group of the knowledge indexer,
  `liwan_api.group_ai_indexer`, also lives in the foundation: an application that declares a knowledge source gives it
  read access to the source's models in its own `security/ir.model.access.csv`, while `liwan_ai` owns the inactive
  indexer user that holds the group and the cron that runs as it. The AI service and the Nuxt executor live
  outside Odoo (`docs/superpowers/specs/2026-10-15-liwan-ai-design.md`).
- `odoo-addons/liwan_directory` (shared service, rank 3) owns `/api/v1/people`
  (the user-id picker, whose ids are `res.users` ids) and its population of
  active internal users of the current company; applications that pick people
  register their feature keys in `liwan.directory`.
- `odoo-addons/liwan_customers` (shared service, rank 3) is the only writer of a commercial party's identity on
  `res.partner` (`liwan_party`): name, phone stored as E.164, email, kind, parent, archive. It owns the candidate
  search by phone, the tenant's customer settings (sharing between branches, phone country, party kinds, customer
  fields on stock `properties`), the CSV export and `/api/v1/customers`, opened by the feature keys its consumers
  register; it tells the web client so with the derived key `customers.enabled`. The directory is `/customers` in
  `apps/web` (`modules/customers`), its settings `/settings/apps/customers`. Appointments, finance, customer messages,
  CRM and telephony call it;
  `liwan.inbox.contact.partner_id` lives in `liwan_inbox`. Plan: `docs/superpowers/plans/2026-11-12-liwan-customers.md`.
- `odoo-addons/liwan_products` (shared service, rank 3) is the only writer of a product's definition on
  `product.template` (`liwan_product`): name, type (goods or service), price, description, archive. It owns the
  product sharing setting (establishment or branch), the rule that a shared product is managed in the root company,
  the one price function (`_liwan_price`: the unit price as typed, then before tax, tax and total) and
  `/api/v1/products`, opened by the feature keys its consumers register; it tells the web client so with the derived
  key `products.enabled`. CRM (packages), customer messages (Meta catalog items) and appointments (a booking type's
  product) pick and price products through it and hold no product write of their own. Its contract is
  `odoo-addons/liwan_products/README.md`. Plan: `docs/superpowers/plans/2026-11-13-liwan-products.md`.
- `odoo-addons/liwan_payments_products` (rank 5) connects purchase links with the product picker. It checks
  access to the service product, its variant and its company before a customer can order. The payments service
  owns the link and the order. The product service remains the owner of the product definition.
- `odoo-addons/liwan_payments_customers` (rank 5) resolves the eligible commercial customer for a purchase
  link, including shared customers visible to the company. It also owns payment data in customer privacy requests.
- `odoo-addons/liwan_products_account` (bridge, rank 5, `auto_install` on `liwan_products` and stock `account`)
  adds a product's sale taxes (`taxes`, `/api/v1/products/taxes`) and the tax part of the price function, following
  the establishment's tax choice of `liwan_api_account`. It holds the one elevated read of the establishment's taxes
  for a branch session (`tools/arch_documented_sudo.json`).
- `odoo-addons/liwan_orders` (shared service, rank 3, `auto_install` on `liwan_api` and stock `sale`) owns one rule:
  an order line of an establishment that is not registered for VAT carries no tax, whoever creates the line. It
  overrides `sale.order.line._compute_tax_ids` and `copy_data`, and has no model, route, capability, setting or
  feature key. The online order factory of `liwan_payments` relies on it and holds no copy of the rule. A database
  that already has `liwan_api` and `sale` gets it only when `-i` names it. Its contract is
  `odoo-addons/liwan_orders/README.md`. Plan: `docs/superpowers/plans/2026-11-14-liwan-orders.md`.
- `odoo-addons/liwan_integrations_sa` (shared service, rank 3) owns every connection to an outside provider: the
  provider and use registry (`liwan.integration.registry`), the stored connections with their encrypted secrets
  (`liwan.integration.connection`, `liwan.integration.secret`), the OAuth start, callback and token refresh, the
  webhook accessors, `/api/v1/integrations` and the `integrations.enabled` feature. It defines the providers `meta`,
  `tiktok`, `twilio`, `unifonic` (SMS from a registered sender name, no delivery receipt) and `turnstile` (human check of public forms); an application registers what it does with a provider (a use) and reads the credentials through the
  connection, never from another application. An `external` provider (`zatca` from `liwan_finance`, the payment
  gateways from `liwan_integrations_payments`) stores nothing here: its owner derives the status at read time. It
  depends on `liwan_api` only. The customer page is `/settings/integrations`.
- `odoo-addons/liwan_integrations_payments` (bridge, rank 5, `auto_install` on the shared services
  `liwan_integrations_sa` and `liwan_payments`) lists each gateway of the payments registry as an external provider and
  derives its status from the company's `payment.provider` row (one elevated read, `tools/arch_documented_sudo.json`).
- `odoo-addons/liwan_pmo` owns projects, tasks, timelines, project settings,
  attachments, dependencies, archive/restore, its task and digest notification
  kinds, producers and `/api/v1/notification-digests`, and the `pmo.*`
  capabilities, their groups and the `pmo_manager` role. It also owns the project
  documents context of `/api/v1/document-contexts` over `liwan_document_service`. It
  does not depend on the meeting engine.
- `odoo-addons/liwan_ai_notify` (bridge, rank 5, `auto_install` on `liwan_ai` and `liwan_notify`) tells the AI
  settings managers in the bell when AI usage reaches 80% of a limit.
- `odoo-addons/liwan_integrations_notify` (bridge, rank 5, `auto_install` on `liwan_integrations_sa` and `liwan_notify`) tells the
  integrations managers in the bell when an outbound event endpoint is disabled after repeated failures.
- `odoo-addons/liwan_payments_notify` (bridge, rank 5, `auto_install` on `liwan_payments` and `liwan_notify`) mails the customer the
  invoice issued for an online payment, the credit note of its refund and that of the unpaid part of a cancelled order
  through `liwan.mail.send`, and tells the readers of online orders in the bell when that customer has no address or the credit
  note is too large to mail. Its contract is `odoo-addons/liwan_payments_notify/README.md`.
- `odoo-addons/liwan_hr` owns the HR directory, departments, HR-specific
  serializers/controllers, `/api/v1/hr/*` (employee ids are
  `hr.employee` ids), and the `hr.*` capabilities, their groups and the
  `hr_manager` role. It also owns the user-to-employee link: granting an account from an employee
  (`/api/v1/admin/employee-accounts`, `.../candidates`), the `department_id` user filter, the `employee`
  field of the admin user shape, the archived-employee reactivation refusal and disabling the linked
  account when an employee is archived (the foundation account routes `/api/v1/admin/users` know no HR);
  the employee and department documents context of `/api/v1/document-contexts` over
  `liwan_document_service`; and leave approval on the central workflow of `liwan_approval_service`.
  Base HR owns recording and correcting the employee's departure at
  `/api/v1/hr/employees/<id>/departure` and the reason list at `/api/v1/hr/departure-reasons`.
  The employee record hosts the final settlement for authorized payroll users. Offboarding
  owns exit plans, their tasks and clearance. Neither recording the departure nor settling
  it requires an offboarding plan.
  Base HR also owns the company's default work week at `/api/v1/hr/work-schedule`.
  Editing the current calendar changes that calendar for employees already using it.
  Changing the default for new employees via `/api/v1/hr/work-schedule/default` preserves
  existing assignments. The optional shifts module manages additional calendars and rosters.
  Leave is part of base HR. Each leave route checks `hr.enabled` and the acting user's rights.
  Payroll, shifts, warnings, expenses and custody, assets, recruitment, onboarding, offboarding
  and medical insurance are nine independent choices. Each module requires the HR application
  and can be enabled with all eight other modules off. The presets select payroll for small
  teams, add shifts, warnings, expenses and assets for medium teams, and select all nine
  modules for large teams. Users still need the capabilities and record access for each action.
  Review notifications link to the HR
  leave record when the recipient can read it, archiving the published leave process stops new requests
  entering it, open requests retain their submitted stage snapshots, and HR settings reuse the process
  form to edit and republish the process. Submitting a leave whose stage uses the HR leave officers
  resolver and finds no officer holding the leave approval capability answers 422 `no_reviewer` naming
  the permission HR must grant; any other stage that resolves no reviewer keeps the engine's generic
  stage message.
  It also owns the expenses and custody section (`/api/v1/hr/expenses`, feature `hr.expenses`,
  capabilities `hr.expenses.submit|approve|post|config` and `hr.custody.manage`, role `expense_officer`):
  expense categories, expense claims with receipts that follow the company receipt policy, approval of a
  claim through the claim approval process of `liwan_approval_service`, and employee custody (draft, edit,
  cancel). It is native: no stock `hr_expense` and no OCA `hr-expense` are used. Claim and custody settings
  are tenant settings (approval mode and threshold, receipt policy, custody option and limit per employee).
  Custody is off by default. Enabling it still requires Finance and does not grant a user
  permission to manage custody.
- `odoo-addons/liwan_crm` (application, rank 4) owns the CRM: opportunities, calls and follow-up over stock
  `crm` and OCA `crm_phonecall`, the `/api/v1/crm` routes, their serializers, `crm.enabled`, the `crm.*`
  capabilities and their groups, and the opportunity custom-field definition of the current company. It knows
  no other application; it registers its AI agent, tools, settings, knowledge source and readiness check in its own addon.
  Its privacy hooks run inside the customer erase of `liwan_customers`: an opportunity keeps its stage, package, prices,
  outcome and customer link, while its copied name becomes the erase placeholder, its copied phone and e-mail are cleared,
  the copies on its calls are cleared and its custom field values are cleared.
- `odoo-addons/liwan_sales` (application, rank 4) owns staff quotations and orders on stock `sale.order`
  (`sale_management`): the `/api/v1/sales` routes, their serializers, `sales.enabled`, the six `sales.*` capabilities
  with the agent and manager roles, the tenant's sales settings (visibility, quotation validity, discount limit,
  default terms) and the visibility rules per company. A customer comes from `liwan_customers`, a product and its
  price from `liwan_products`, and the tax of a line from `liwan_orders`; an online order of `liwan_payments` is
  listed read-only. It writes order lines through one documented elevated helper
  (`tools/arch_documented_sudo.json`), because a branch session cannot write the root company's taxes. Pages are
  under `/sales` in `apps/web`, its settings at `/settings/apps/sales`; its AI agent and tool are registered
  inside `liwan_sales` itself. It also owns the billing plan `liwan.sales.billing` of a confirmed staff order (the
  invoiceable quantity, the room for a down payment and the open receivables, read under the order's row lock), which serves
  the finance bridge's invoice route and the settlement hook of `liwan_payments` `payment.transaction._liwan_make_order_invoices`. It also
  owns whether a staff quotation asks to be paid before it becomes an order: the
  tenant's default (`payment_to_confirm`, `prepayment_percent` on `liwan.sales.settings`), the per-quotation choice kept
  in stock's `require_payment` and `prepayment_percent`, the `payment` of the staff and public wire shapes, the pay note
  of the e-mail, and the confirmation of the order by the payment through the Sales path; it reuses the pay page and the
  gateway of the shared service `liwan_payments`. Its contract is `odoo-addons/liwan_sales/README.md`. Plan:
  `docs/superpowers/plans/2026-11-14-liwan-sales.md`.
- `odoo-addons/liwan_subscriptions` (application, rank 4) owns customers' subscriptions: `liwan.subscription` with its
  lines, charges, log and notices, the state machine `founding | active | suspended | ended`, the due charge and the
  billing and refund reports a billing bridge calls, the timers (hourly cron), the customer mail and seller bell
  notices, the tenant's settings (grace, suspension, default cycle and notices), the `/api/v1/subscriptions` routes,
  `subscriptions.enabled`, the five `subscriptions.*` capabilities and the built-in role `subscriptions_manager`. A
  customer comes from `liwan_customers`, a product from `liwan_products`, and the mail and bell from `liwan_notify`. It
  makes no invoice itself; the invoice of a renewal is charged once to the customer's saved card through the shared
  service `liwan_payments` (hourly cron). Pages are under `/subscriptions` in `apps/web`, its settings at
  `/settings/apps/subscriptions`; its AI agent and tool are registered inside `liwan_subscriptions` itself. It has no
  `sudo()`. Its contract is `odoo-addons/liwan_subscriptions/README.md`.
- `odoo-addons/liwan_healthcare` (application, rank 4) owns `healthcare.enabled`, the eleven `healthcare.*` capabilities
  with their groups and dependencies, and six built-in roles (reception, practitioner, prescriber, nursing, records
  officer, application manager), the only built-in holders of those capabilities. It owns two branch-strict scopes, for
  the application (off by default) and for clinical records (on by default). Its AI agent has no tool and declares every
  capability of the application
  sensitive, so no tool or knowledge source can be registered behind one. It depends on the shared services
  `liwan_customers` and `liwan_directory`, and `healthcare.enabled` opens the people directory. Its settings are
  `liwan.healthcare.settings`, one row per company, and `liwan.healthcare.tenant.settings`,
  the tenant's one record of `patient_sharing`. Its administrative lists are `liwan.healthcare.specialty` (per company),
  `liwan.healthcare.practitioner.grade` (tenant-wide) and `liwan.healthcare.practitioner` (per company); its tenant export
  hook exports them as datasets beside the two settings models and keeps every other `liwan.healthcare.*` model out of the
  general export. Its routes read and change the settings (`GET/PATCH /api/v1/healthcare/settings`)
  and the two branch-strict switches (`/api/v1/healthcare/branch-strictness`, `/api/v1/healthcare/records/branch-strictness`),
  and serve `/api/v1/healthcare/specialties`, `/api/v1/healthcare/practitioner-grades` and
  `/api/v1/healthcare/practitioners`: any healthcare capability reads them and `healthcare.settings.manage` writes them,
  the grades only from the root company. It has no clinical model yet (a practitioner is not patient data), and
  `/healthcare` in `apps/web` is an empty page.
- `odoo-addons/liwan_queue` (application, rank 4) owns walk-in queues: `queue.enabled` with the sub-features
  `queue.kiosk`, `queue.display` and `queue.mobile`, the five `queue.*` capabilities with their groups and dependencies,
  and the built-in roles `queue_agent` and `queue_manager`. It depends on the foundation `liwan_api` and the shared
  service `liwan_notify`, and on no application. Its models hold the branch settings, services, service points,
  priority categories, issuing hours, tickets, their steps and links, number counters and paired devices;
  `liwan.queue.service` is the only writer of tickets, and the call order, board and reports are computed on read. Staff
  routes are under `/api/v1/queue`, and device and visitor routes under `/api/v1/public/queue`, where the guest service
  `liwan.queue.guest` holds the addon's one `sudo()`. A cron (`data/queue_cron.xml`) does the day end, the closing
  policy and the long-wait bell. Its AI agent has one read tool over the board, it declares its tenant export datasets,
  and `/queue` in `apps/web` is an empty page. Design: `docs/superpowers/specs/2026-12-28-liwan-queue-design.md`.
- `odoo-addons/liwan_chat` (application, rank 4) owns member-private chat over the native `discuss.channel`:
  conversations, messages, reactions and the `/api/v1/chat` routes, `chat.enabled` and the `chat.*` capabilities.
- `odoo-addons/liwan_telephony` (Telephony, `/api/v1/telephony`, rank 4) depends on the foundation `liwan_api`,
  the shared services `liwan_customers` (the phone normaliser and the one customer behind a number: its match, its link
  and its read gate) and `liwan_notify`, and on no other application. It owns the call record
  `liwan.telephony.call` (one row per Asterisk `linkedid` across the tenant, `unique(linkedid)`, because one pbx serves the tenant; the state and
  the recording state only move one way and a final value is final), extensions, lines and their numbers, the
  recording-listening audit, the live-monitoring audit, the missed queue offers, the machine event route `POST /api/v1/telephony/events` (`auth='telephony_events'`, HMAC
  signed, idempotent on `event_id`) with its event user and its `tools/route_gate_allowlist.json` entry, and the
  `/api/v1/telephony/{calls,lookup,session,extensions,lines,settings}` routes. It owns `telephony.enabled`,
  `telephony.recording`, `telephony.queues`, `telephony.ivr`, `telephony.monitoring` and the `telephony.extensions` limit, the `telephony.*`
  capabilities, their groups and roles, the record rules, and the database's one recording settings row
  `liwan.telephony.settings` (`_liwan_scope = 'tenant'`: any company reads it with `telephony.use`, only a
  `telephony.manage` holder whose session works in the root company writes it) that it pushes to the agent after the
  save commits, plus the daily `liwan.telephony.cron` retention run that asks the agent to delete the recordings past
  the retention window. The PBX runtime itself is not in this addon: the packages are `deploy/telephony`, the agent
  `apps/pbx-agent`, and the design is `docs/superpowers/specs/2026-10-28-liwan-telephony-design.md`.
- `odoo-addons/liwan_document_service` (shared service, rank 3) owns document records, grants,
  branch isolation, OCA DMS storage, binary access and tenant export. Consumer modules supply
  the feature and record policy through `liwan.document._liwan_scope_predicate`.
- `odoo-addons/liwan_documents` (application, rank 4) owns the central library, its management role
  and its `/api/v1/documents` routes. The catalog lists the addon in `base_modules` for every
  installation. The central routes enforce tenant lifecycle and document permissions.
  `liwan_hr` and `liwan_pmo` reuse the shared management routes under `/api/v1/document-contexts`. HR
  authorizes the employee or department. PMO authorizes the project and checks project management rights
  for writes. Company scope and document grants apply in both contexts. HR also exposes an employee's
  granted documents in self-service.
- `odoo-addons/liwan_meetings` (application, rank 4) owns the meeting engine
  (`liwan.meeting.minute`, `liwan.meeting.resolution`; LGPL, vendored from Cyan,
  see `odoo-addons/liwan_meetings/PROVENANCE.md`) and the meeting,
  series, minutes and recommendation routes (`/api/v1/meetings`,
  `/api/v1/meeting-series`), their serializers, the seven meeting notification
  kinds, `meetings.enabled`, the `meetings.*` capabilities, their groups
  and the meeting record rules. It knows no other application: links to other
  records go through the `liwan.meeting.links` hooks, which answer "no project,
  no linked task" by default.
- `odoo-addons/liwan_meetings_pmo` (bridge, rank 5, `auto_install`) is installed
  whenever `liwan_meetings` and `liwan_pmo` both are. It owns the `project_id`
  columns of meetings, series and recommendations, the task origin columns and
  their unique index, recommendation-to-task conversion and its route, and the
  project/task implementation of `liwan.meeting.links`.
- `odoo-addons/liwan_tasks` (application, rank 4) owns personal tasks (a `project.task` without a
  project, with `liwan_parent_id` for sub-tasks), `/api/v1/my-tasks` (the unified list, CRUD,
  transitions, comments, attachments), `tasks.enabled`, the `tasks.*` capabilities, their
  groups, the global personal-task record rule and the `tasks.assigned` notification kind. It
  knows no other application: project rows and conversion go through the `liwan.task.links` hooks,
  which answer "none" by default.
- `odoo-addons/liwan_tasks_pmo` (bridge, rank 5, `auto_install`) is installed whenever `liwan_tasks`
  and `liwan_pmo` both are. It lets PMO create and read personal tasks, holds every write of a
  personal task (also through PMO's own routes) to the personal fields, adds the project rows of
  the list, and owns the convert route (`/api/v1/my-tasks/<id>/convert`, `convert-targets`).
- `odoo-addons/liwan_crm_tasks` (bridge, rank 5, `auto_install`) is installed whenever `liwan_crm` and
  `liwan_tasks` both are. It owns the `lead_id` column of tasks and the routes that list and create the
  follow-up tasks of an opportunity (`/api/v1/crm/opportunities/<id>/tasks`).
- `odoo-addons/liwan_crm_meetings` (bridge, rank 5, `auto_install`) is installed whenever `liwan_crm` and
  `liwan_meetings` both are. It owns the `lead_id` column of meetings and the routes that list and create
  the meetings of an opportunity (`/api/v1/crm/opportunities/<id>/meetings`).
- `odoo-addons/liwan_crm_inbox` (bridge, rank 5, `auto_install`) is installed whenever `liwan_crm` and
  `liwan_inbox` both are. It owns the `lead_id` column of conversations and the routes that link a
  conversation to an existing opportunity, read and clear that link
  (`/api/v1/inbox/conversations/<id>/opportunity`) and list the conversations of an opportunity
  (`/api/v1/crm/opportunities/<id>/conversations`). It creates no opportunity and copies no customer.
- `odoo-addons/base_tier_validation` (shared service, rank 3) is the vendored OCA tier-validation
  engine (AGPL-3) used by `liwan_operations`.
- `odoo-addons/liwan_registry_probe` (shared service, rank 3) is test-only: it contributes one probe capability and
  one probe feature to the access and feature registries so tests can prove their extension hooks. It is never installed in production.
- `odoo-addons/liwan_approval_service` (shared service, rank 3) owns process versions,
  requests, stage snapshots, tier decisions, audit events and approval data export.
  Its manifest has the one approved same-rank dependency on the pinned OCA tier engine.
- `odoo-addons/liwan_operations` (application, rank 4) owns the central process editor, queues,
  monitoring and notification presentation. The catalog lists the addon in `base_modules` for
  every installation. Access to the central routes follows tenant lifecycle, capabilities and
  request visibility. The pending queue is single-state: its scope fixes `pending` on the server,
  so it ignores any `state` parameter, even an invalid one, and returns the same rows whatever
  state is sent; the other scopes still validate and apply `state`.
- `odoo-addons/liwan_operations_pmo` (bridge, rank 5, `auto_install`) adapts the central
  workflow to the existing designated-reviewer rule of project task completion: the process's final
  stage names the `pmo_completion_reviewer` resolver, which resolves per task to the project's
  designated reviewer under the submit-time eligibility check, so one process serves every project.
  Publishing a completion process refuses a final stage that does not use that resolver (422
  `pmo_completion_final_reviewer_required`), and submission checks the same rule again; a process
  configured before this check is edited and published again, nothing is rewritten for it. When the
  designated reviewer of a task cannot be resolved, submission answers 422
  `pmo_completion_reviewer_unavailable`; the web operations locales carry text for both codes. The
  native task decisions of `liwan_pmo` are unchanged: only the designated reviewer decides there. Any
  reviewer the approval engine accepts for the current stage, with task visibility, may reject a
  central request, and only the designated reviewer may accept the final stage. A rejection always
  closes its own request; it clears the task's pending completion only while that request is still
  the pending one at its own revision, so a stale or closed matching request (after a native
  decision, a closed task or a newer request) leaves the task untouched.
- `odoo-addons/liwan_pmo_finance` (bridge, rank 5, `auto_install`) is installed whenever `liwan_pmo`
  and `liwan_finance` both are. While `finance.enabled` is on, a project's actual cost is the posted
  expense of its cost center (an analytic account linked by `liwan_project_id`) instead of manual
  PMO expense entries, and PMO keeps the planned budget. It implements the neutral
  `liwan.project.actual.source` hooks and the PMO settings extension (cost-center mode `auto` or
  `manual`), and reads analytic lines in the caller's own environment through its own ACLs and
  record rules, with no `sudo()`.
- `odoo-addons/liwan_hr_finance` (bridge, rank 5, `auto_install`) is installed whenever `liwan_hr`
  and `liwan_finance` both are. It holds the accounting mapping of a company's payroll (journal,
  accounts, entry detail) and the analytic cost center of each department, edited through
  `/api/v1/hr/payroll/finance-settings` and `/api/v1/hr/payroll/cost-centers`; it also owns the posting
  preview and posting (`/api/v1/hr/payroll/runs/<id>/posting-preview`, `.../post`), payment recording
  (`.../payment`) and the monthly end-of-service provision (`/api/v1/hr/payroll/eos-provisions`). It answers the neutral
  `liwan.hr.payroll.finance.link` hooks of `liwan_hr` and runs in the caller's own environment through
  its own ACLs and record rules, with no `sudo()`. Posting marks the net-salary journal items of the
  run's entry with the internal flag `liwan_payroll_net_salary` (`account.move.line`), which only payroll
  posting sets and no write changes. Since bridge version 19.0.1.1.0 the payment settles only those
  marked lines, on their original account at their outstanding residual, and refuses 422 `invalid`
  without creating a payment when the run has no posted payroll entry, when the marked lines are missing
  or are not open credits in the company currency on one active account that reconciles and is shared
  with the company, or when nothing is left to pay. An entry posted before that version carries no mark
  and is not backfilled: its posted-but-unpaid run is refused and needs a controlled accounting review.
  Only the match between a run's salaries payable and its salary payment is protected from
  unreconciling; a wrong bank-statement match on that payment is undone through Odoo's own
  unreconcile.
- `odoo-addons/liwan_hr_expense_finance` (bridge, rank 5, `auto_install`) is installed whenever `liwan_hr`
  and `liwan_finance` both are. It adds the accounting side of the expenses section of `liwan_hr`: the journal and
  the payable and custody accounts (`/api/v1/hr/expenses/finance-settings`), the expense account and cost center
  of each category, the states `posted` and `paid` of a claim and `issued` and `closed` of a custody, and the routes
  that preview and post a claim, pay an out-of-pocket claim, issue a custody, take money back and close it
  (`/api/v1/hr/expenses/claims/<id>/posting-preview|post|payment`, `/api/v1/hr/expenses/custody/<id>/issue|returns|close`).
  It posts through the finance posting gate with the kinds `expense_entry` and `expense_payment`, defines no model
  of its own and uses no `sudo()`. The claimant never posts or pays their own claim, and the holder of a custody
  never issues, takes back or closes it.
- `odoo-addons/liwan_appointments` (Appointments, `/api/v1/appointments`, rank 4) depends on the shared services
  `liwan_payments` and `liwan_notify` (vendor support follows no record) and brings OCA `sale_resource_booking` with it. It owns whether a booking type takes online
  payment (in full or a deposit) and the product that sells it; a booking of a paying type is held by an online
  order of `liwan.payments.service`, which the engine keeps `scheduled` until the order is paid, then `confirmed`;
  an unpaid order that expires cancels the booking and frees its slot.
- `odoo-addons/liwan_inbox` (Customer Messages, WhatsApp and TikTok, `/api/v1/inbox`, rank 4) depends on the shared
  service `liwan_payments` and stock `sale`. Besides the conversation workspace it owns the link to the tenant's
  Meta commerce catalog (one per WhatsApp business account), the catalog items and their push to Meta by cron, the
  public product image route Meta fetches from, a minimal editor of catalog-made products, the implementations of
  the neutral commerce hooks, and the carts that become online orders of `liwan.payments.service` (checkout, pay
  link, paid and cancelled notes). Feature `inbox.catalog`; capabilities `inbox.catalog.manage` and
  `inbox.orders.manage`. It is a base (`inbox.enabled`, which offers the starting packages `reply`, `service`,
  `selling` and `full`) plus per-tenant modules: `inbox.whatsapp` (with templates), `inbox.tiktok`, `inbox.team`
  (teams, availability and shifts, distribution by team), `inbox.automation`, `inbox.campaigns`,
  `inbox.catalog`, `inbox.flows` and `inbox.reports`. Company answering hours are base data, open with automation,
  campaigns or team. A channel kind whose module is off neither receives nor sends; its history stays readable, and what
  TikTok sends by itself (the welcome, suggested questions and chat prompts) is stopped at TikTok by a cron and restored with
  the module, without changing the tenant's own switches (`liwan.inbox.tiktok.pause`). While `inbox.enabled` is on and
  `inbox.team` is off the inbox is one shared box (owner decision 2026-12-31): the `team` visibility hides nothing, new conversations join no team and rules
  neither assign nor move; stored team links are kept and act again when the module returns. The company's `assignment_policy`
  then distributes over every active user who can reply in the conversation's company, whatever their availability (owner
  decision 2027-01-01). `assigned_only` is not part of the module.
- `odoo-addons/liwan_inventory` (Inventory, `/api/v1/inventory`, rank 4) depends on the foundation `liwan_api`,
  the shared service `liwan_products` and stock `stock`/`sale_stock` (delivery of a sale is switched off by default).
  It owns the inventory application over stock's engine: warehouses, locations (archive/restore), stock on hand,
  moves, transfers/pickings (confirm, reserve, validate, cancel), adjustments and scraps; the
  `/api/v1/inventory` routes with `inventory.enabled`, `inventory.stock.read`/`inventory.stock.manage` and
  `inventory.settings.manage`, the `inventory_keeper` and `inventory_manager` roles, and the tenant settings
  (`negative_stock` policy and sector presets). Pages live under `/inventory`, settings at
  `/settings/apps/inventory`, contracts in `packages/contracts/src/inventory`. Its one elevated read is the
  cross-branch count documented in `tools/arch_documented_sudo.json`. Its contract is
  `odoo-addons/liwan_inventory/README.md`. Valuation and periodic stock closing belong to `liwan_inventory_finance`,
  and sales delivery belongs to `liwan_inventory_sales` (both described below).
- `odoo-addons/liwan_purchase` (Purchasing, `/api/v1/purchase`, rank 4) depends on `liwan_api`, `liwan_customers`,
  `liwan_products`, `liwan_approval_service` and stock `purchase_stock`. It owns purchase orders on `purchase.order`,
  order approval through `liwan_approval_service`, one-step receiving on confirmed orders, the bilingual order PDF
  (`/api/v1/purchase/orders/<id>/pdf`), `purchase.enabled` (shipped inside the Finance tier in
  `deploy/catalog/solutions/platform_v5.json` with no separate price of its own), the five `purchase.*` capabilities
  and three built-in roles (`purchase_buyer`, `purchase_receiver`, `purchase_manager`; the manager also holds
  `customers.read` and `customers.manage` to add, edit and archive vendors and customers), per-company record rules in
  `security/purchase_rules.xml`, and tenant settings (`order_approval`, `order_threshold`, `receipt_mode`) with sector
  presets. Pages live under `/purchase`, settings at `/settings/apps/purchase`, contracts in
  `packages/contracts/src/purchase`. It has no `sudo()`.
- `odoo-addons/liwan_helpdesk_crm` (bridge, rank 5, `auto_install` on `liwan_helpdesk` and `liwan_crm`) owns
  `helpdesk.ticket.liwan_lead_id` and `GET`/`PUT`/`DELETE /api/v1/helpdesk/tickets/<id>/opportunity`; linking
  requires the ticket write and CRM visibility of the opportunity, while unlinking needs only the ticket write.
  It has no `sudo()`.
- `odoo-addons/liwan_helpdesk_documents` (bridge, rank 5, `auto_install` on `liwan_documents` and
  `liwan_helpdesk`) owns `liwan.document.helpdesk_ticket_id` and the `helpdesk.ticket` document-library context
  (`/api/v1/documents?context_kind=helpdesk.ticket&context_id=<id>` and the
  `/api/v1/document-contexts/helpdesk.ticket/<id>/...` routes of `liwan_document_service`); it adds no route of
  its own and has no `sudo()`.
- `odoo-addons/liwan_helpdesk_inbox` (bridge, rank 5, `auto_install` on `liwan_inbox` and `liwan_helpdesk`) owns
  `helpdesk.ticket.liwan_conversation_id` and `GET`/`POST /api/v1/inbox/conversations/<id>/tickets`. One
  conversation has one open ticket at a time (409 `open_ticket_exists`); the open-ticket count is the bridge's
  single documented `sudo()` in `tools/arch_documented_sudo.json`.
- `odoo-addons/liwan_hr_inbox` (bridge, rank 5, `auto_install` on `liwan_hr` and `liwan_inbox`) reads the working
  time of a reply agent who is an active employee from HR's roster while `hr.enabled`, `hr.shifts` and `inbox.team`
  are included, deletes those agents' stored inbox ranges, and asks HR for a change. It owns
  `GET /api/v1/inbox/agents/<id>/shift-source`, `POST /api/v1/inbox/agents/<id>/shift-requests` and its
  `/<request_id>/withdraw`, `GET /api/v1/inbox/hr/shift-ownership` and the bell kind `inbox.shift_request_decided`.
  The request itself is `liwan.hr.shift.request` of `liwan_hr`. Its one documented `sudo()` reads the roster.
- `odoo-addons/liwan_helpdesk_sales` (bridge, rank 5, `auto_install` on `liwan_helpdesk` and `liwan_sales`) owns
  `sale.order.helpdesk_ticket_id` and `GET`/`POST /api/v1/helpdesk/tickets/<id>/quotations`; quotations bill a
  ticket in the ticket's own company and use Sales pricing, visibility and creation rules. It has no `sudo()`.
- `odoo-addons/liwan_helpdesk_tasks` (bridge, rank 5, `auto_install` on `liwan_helpdesk` and `liwan_tasks`) owns
  `project.task.liwan_helpdesk_ticket_id` and `GET`/`POST /api/v1/helpdesk/tickets/<id>/tasks`; the linked
  records are personal tasks of `liwan_tasks` and a closed ticket takes no new task. It has no `sudo()`.
- `odoo-addons/liwan_sales_crm` (bridge, rank 5, `auto_install` on `liwan_sales` and `liwan_crm`) owns the `liwan_lead_id`
  link of a quotation to an opportunity, the routes that list and create the quotations of an opportunity
  (`/api/v1/crm/opportunities/<id>/orders`), the win of the opportunity when one of its orders is confirmed (through the
  one Sales confirm path, so staff, the customer's acceptance and a payment all reach it) and its two settings
  `opportunity_win` and `opportunity_win_amount` on `liwan.sales.settings`. It defines no model; CRM carries the neutral
  `crm.lead._liwan_win_with_amount`, `_liwan_win_by_order` and `_liwan_can_quote` points it uses (a package win is refused with 409
  `crm_win_by_order` while an order wins).
- `odoo-addons/liwan_sales_finance` (bridge, rank 5, `auto_install` on `liwan_sales` and `liwan_finance`) owns the route that
  makes a draft customer invoice or a down payment from a confirmed staff order (`POST /api/v1/sales/orders/<id>/invoices`,
  the Sales billing plan `liwan.sales.billing` and stock `sale.advance.payment.inv` behind it, nothing posted), the
  `invoicing` block of the staff order shape (status, invoiced, drafted, credited, to-invoice and paid amounts, the invoices;
  null without `finance.invoices.read`), the `source_order` of the finance invoice detail (through the
  `account.move._liwan_detail_extras` hook of finance), the rule that an order with a posted invoice is not cancelled, the
  check that a final invoice does not deduct a down payment the order no longer holds (when the draft is made and again at
  posting, through stock's `account.move.action_post`) and its two settings `invoice_down_payment` and `invoice_actor` on
  `liwan.sales.settings`. It defines no model and elevates nothing: the invoice and the order's invoicing facts belong to the
  Sales plan, which holds the one documented `sudo()`.
- `odoo-addons/liwan_subscriptions_finance` (bridge, rank 5, `auto_install` on `liwan_subscriptions` and `liwan_finance`) owns
  the hourly run that makes and posts the customer invoice of what Subscriptions says is due, the `liwan_subscription_id` of
  an invoice, and the reports of a posted, paid, voided or refunded invoice back to Subscriptions. It adds no route and no
  model, and has no `sudo()`; see its `README.md`.
- `odoo-addons/liwan_sales_subscriptions` (bridge, rank 5, `auto_install` on `liwan_sales` and `liwan_subscriptions`) owns the
  subscription terms of a quotation (`sale.order.liwan_subscription_cycle` and its neighbours), the subscription its
  confirmation opens through the one Sales confirm path, the `liwan_subscription_id` of an order and of a payment that prepays
  the subscription, and the routes `/api/v1/sales/orders/<id>/subscription` and `/api/v1/subscriptions/<id>/contract`. It
  adds no model and has no `sudo()`; see its `README.md`.
- `odoo-addons/liwan_inventory_finance` (bridge, rank 5, `auto_install` on `liwan_inventory` and `liwan_finance`, depends on stock
  `stock_account`) owns the two inventory settings `valuation` (`periodic | real_time`) and `cost_method`
  (`standard | average | fifo`), stored on the root company's stock fields (`inventory_valuation`, `cost_method`), declared
  root-delegated so every branch keeps the root's value, and copied to every product category by one elevated write
  (`res.company._liwan_write_valuation`); the refusal of a switch while stock is held and a company's books are not closed
  (422 `valuation_in_use`) and of `real_time` without the stock accounts (422 `stock_accounts_missing`); the posting kinds
  `stock_valuation` (an entry of a stock move, no policy) and `stock_closing`; the refusal to reset a stock entry to draft
  (`stock_managed`); the pin of `inventory_period` to `manual` (the stock closing is never scheduled); and the
  `stock_closing_pending` blocker the year-end and the fiscal lock already ask `liwan.finance.fx.revaluation._liwan_lock_blockers`
  for. It defines no model and holds two documented `sudo()` cases in `models/res_company.py`.
- `odoo-addons/liwan_inventory_sales` (bridge, rank 5, `auto_install` on `liwan_inventory` and `liwan_sales`) owns whether a
  confirmed order makes its delivery out of stock (the `delivery_mode` and `goods_invoice_policy_default` settings of
  `liwan.sales.settings`, with the switch rules and the sector presets), the explicit delivery route
  (`POST /api/v1/sales/orders/<id>/deliveries`), the `delivery` block of the staff order shape, the `invoice_policy` key of the
  product, the order source of an Inventory picking and the rule that an order with a done delivery is not cancelled. It answers
  the delivery hook of `liwan_inventory` per line company and holds the one per-line elevated ledger read (stock's sale-move
  lookup under posting) and the one count-only read of billing lines, both in the sudo registry. It defines no model.
- `odoo-addons/liwan_payments_customers` (bridge, rank 5, `auto_install` on the shared services `liwan_payments` and
  `liwan_customers`, which are both rank 3 and may not depend on each other) owns what online payments hold about a
  customer in the privacy export and erase: online orders and their lines (kept), payment transactions (the payer's
  copy of the name, e-mail, phone and address is cleared) and saved payment tokens (archived and neutralised), plus the
  access rows the two privacy capabilities need on those models.
- `odoo-addons/liwan_integrations_customers` (bridge, rank 5, `auto_install` on the shared services
  `liwan_integrations_sa` and `liwan_customers`, which are both rank 3 and may not depend on each other) owns what stored
  outbound integration events hold about a customer in the privacy export and erase: the event keeps its id and sequence
  with its personal values replaced (a pending one is still sent), the export lists events without their bodies, and
  copies already delivered to connected systems are not erased.
- `packages/contracts/src/<namespace>` holds the Zod wire contracts (current namespaces: `access`, `ai`,
  `appointments`, `auth`, `chat`, `common`, `crm`, `customers`, `documents`, `finance`, `helpdesk`, `hr`,
  `inbox`, `integrations`, `inventory`, `mail`, `maintenance`, `meetings`, `operations`, `payments`, `pmo`, `products`,
  `purchase`, `sales`, `storage`, `subscriptions`, `tasks`, `telephony`, `tenant-export`); each has a barrel re-exported
  from `src/index.ts`.
- `apps/web` holds Nuxt pages, components, composables, and per-pillar locale
  files. `/hr` is the shipped HR directory; `/people` is not the HR route.
  PMO components live in `app/components/pmo/{projects,tasks}`, personal-task
  components in `app/components/personal-tasks`. Presentational building blocks live in
  the `packages/ui` Nuxt layer (`@liwan/ui`, shared by every Nuxt app);
  `app/components/shared/{data,form}` keeps only those that need app data; commercial UI lives in `packages/commercial-ui`.
- `vendor/` is the vendor layer (rank 7, the top of the dependency order; root declared in the `vendor` block of
  `tools/arch_layers.json`). `vendor/odoo-addons/` holds vendor addons and `vendor/web-layer` the vendor web layer. It is
  the only layer besides the transition console allowed to use the vendor control-plane client under R5.
  Customer images exclude it and nothing outside the layer imports or extends it. Its unified company interface and
  service boundaries are shown in the [deployment diagram](../operations/liwan-infrastructure.md).
  - `vendor/odoo-addons/liwan_platform_center` (rank 7) owns the `platform_center.enabled` feature, the eleven
    `platform_center.*` capabilities, the `platform_center_admin` role and `/api/v1/platform-center/capabilities`. Its
    tests run on a database of their own (`deploy/ci/odoo.sh`). It depends on `liwan_subscriptions` and overrides
    `liwan.subscription._liwan_check_line_options` and `_liwan_check_line_limits`, the hooks on the modules and the limits of a
    subscription line.
- `deploy` holds per-customer Docker, Caddy, provisioning, and branding
  templates.

## Unified product state

The unified checkout brings together Phase 3b, routed internal pages, capability
administration, the design system, HR hierarchy/documents, and PMO collaboration.
The checkout map and delivery records are linked from `docs/WORKSPACE.md`.
Confirm the selected branch and working tree before reading implementation
guidance; dated delivery/recovery reports are historical snapshots and do not
override the capability policy below.

HR manages employee records and archival. Account grants, role assignments,
reset links and reactivation belong to `/settings/team/users` and the
`/api/v1/admin/users` API; the administrator never sets a password, the reset
action (`/api/v1/admin/users/<id>/reset-link`, capability `access.users.reset_password`)
only sends the user a link to choose one. Archiving an employee disables linked access;
unarchiving does not reactivate the login. `/account` changes one's own password.
LiwanOS branding settings edit only `primary_color`. Institution name and logo
are managed in Odoo by `base.group_system`, with company, related partner and
attachment guards against indirect identity changes.

The Odoo upstream checkout is `/Users/tariq/code/odoo`, branch `19.0`. Its
source, configuration, and Git state are read-only for this project; source
inspection and read-only Git audits are allowed. Authorized Odoo commands may
create or update an explicitly isolated test/development database, but never
operate arbitrarily on a database or run tests against the dev `odoo19`
database. Always pass the selected LiwanOS worktree's `odoo-addons` path
explicitly; do not assume an Odoo config points at a particular LiwanOS checkout.
