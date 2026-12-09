# Product

<!-- impeccable:product-schema 1 -->

UI authority: [DESIGN.md](../../DESIGN.md). This file defines product vision
and distinguishes it from current implementation scope; it is not a theme.
The product definition below was explicitly approved by the owner on 2026-09-30.

## Platform

web

## Users

Confirmed: a customer **company and its employees**. LiwanOS is used inside the institution, not as a consumer app.

The vision serves companies across business functions and industries. The
currently implemented roles below do not limit the long-term audience to PMO
or HR teams.

Examples of roles inside that company (from shipped routes, not ranked personas): project managers and PMO staff, task assignees, meeting participants, HR and finance operators, sales agents and customer-message agents, appointment staff, operations requesters/reviewers, document users, AI users, and account/permission administrators.

## Product Purpose

**ليوان منصة عربية موحّدة لتشغيل الشركات، تكون الأساس المشترك لجميع تطبيقاتها،
وتربط بياناتها وإجراءاتها وصلاحياتها في نظام واحد.** بدل اشتراك الشركة في أنظمة
متعددة معزولة وتكرار البيانات وبناء تكاملات بينها، تبدأ بما تحتاجه في ليوان وتتوسع
تدريجيًا، بهدف خفض التكلفة الإجمالية للاشتراكات والتكامل والتشغيل.

LiwanOS aims to cover company operations with a breadth comparable to Odoo,
under its own identity and customer experience. The vision includes sales,
finance, purchasing, inventory, HR, projects, and other business applications
on a common foundation. Projects, tasks and HR are among the initial applications
within that platform, not its complete definition or permanent boundary.

Product success means connected work across departments, less duplicate data
entry and integration effort, and lower total cost than fragmented systems.
These are objectives to validate, not claims that every application is already
available or that savings have been measured. Existing capabilities and
delivery constraints remain distinct from this vision.

## Positioning

Owner-approved positioning:

1. One business platform with connected applications, data, workflows, and
   permissions, replacing fragmented subscriptions and isolated systems.
2. Arabic RTL-first customer experience under LiwanOS's identity, built on Odoo
   Community as the business engine.
3. Progressive adoption: companies use the applications they need and expand
   as their needs grow.
4. Lower total subscription, integration, and operating cost as a measurable
   objective. No specific price, savings percentage, or universal cost
   advantage is established by this definition.

Detailed packaging, pricing, rollout order, and comparative savings evidence
remain to be established. A shared platform means connected work inside each
company; it does not permit sharing data between customer companies.

## Operating Context

- Customer UI: `apps/web` (Nuxt 4) talking to Odoo through `/api/v1`.
- Engine: Odoo 19 CE. Foundation: `liwan_core` (capabilities/identity), `liwan_platform` and `liwan_api` (HTTP). Shared services used by several applications: `liwan_directory` (the people picker), `liwan_notify` (the notification bell), `liwan_ai`, `liwan_payments` (online payments through the tenant's own gateway account) and `liwan_integrations_sa` (the connections to outside providers, managed at `/settings/integrations`). Application addons: `liwan_tasks` (personal tasks without a project), `liwan_pmo` (projects and project-linked task workflows), `liwan_hr`, `liwan_finance`, `liwan_documents`, `liwan_operations`, `liwan_meetings`, `liwan_chat`, `liwan_crm`, `liwan_inbox` and `liwan_appointments`. Bridge addons (`liwan_<a>_<b>`, for example `liwan_tasks_pmo`, `liwan_meetings_pmo`, `liwan_crm_tasks`) link two applications; the full list and ranks are in `tools/arch_layers.json`. The `/ai` workspace calls the separately configured `apps/ai-service`.
- Primary hosting target: self-service SaaS on shared application services,
  with a separate database and filestore per customer. Managed dedicated and
  customer-hosted deployments remain separate options. See the
  [hosting contract](../../docs/superpowers/specs/liwan-shared-saas-and-sovereign-deployment.md)
  and [delivery evidence](../../docs/WORKSPACE.md); local integration is not
  production or release approval.
- HR records live at `/hr`. Account grants live at `/settings/team/users`. `/api/v1/people` remains the PMO user-id picker; employee ids and user ids stay distinct.
- Customer-specific behavior belongs in a `customer_<name>_*` overlay, never in core pillars.

## Current Capabilities and Delivery Constraints

This inventory describes the implemented scope, not the full product vision.
Deferred applications require their own scoped implementation and acceptance;
updating the definition does not implement or authorize them automatically.

- PMO: projects, tasks, schedules, templates, milestones, dependencies, stakeholders, RACI, register, finance/costs, updates, attachments, archive/restore, notifications.
- Meetings: list, calendar, recurring series, minutes; print stays outside the record sheet.
- Chat: conversation workspace (not the record-sheet recipe).
- CRM (`liwan_crm`, `/crm`): opportunities, calls, imports, a dashboard and tenant settings.
- Support Desk (`liwan_helpdesk`, `/helpdesk`, «الدعم الفني»): tickets with their teams, stages, categories, channels, SLA deadlines and thread; employees may open and follow their own requests. The OCA 19.0 helpdesk modules are its engine, limited to the four modules the application uses.
- Customer messages (`liwan_inbox`, `/inbox`, «رسائل العملاء»): WhatsApp conversations, orders, campaigns, flows and reports.
- Appointments (`liwan_appointments`, `/appointments`) with a public booking page at `/book/<id>`.
- Online payments (`liwan_payments`): gateway settings under `/settings/apps/payments` and public payment pages under `/pay/`, each tenant using its own gateway account.
- Notifications (`liwan_notify`): the bell and `/notifications`.
- Finance: sales and purchase records, payments, partners, accounting, bank statements, budgets, assets and reports, with ZATCA e-invoicing in the developer sandbox, the FATOORA simulation and production (the customer switches its own company forward); see the finance gap register for remaining work and verification status.
- Documents: document list, creation, editing and access routes.
- Operations: request, pending-approval, monitoring and process-settings routes.
- AI: `/ai` workspace backed by the configured LiwanOS AI service; provider, model and API-key configuration is held by that service.
- HR: employees, departments/org, department and own-employee document-library contexts (part of `liwan_hr`), leave, recruitment, shifts, onboarding/offboarding, assets and payroll. Payroll belongs to `liwan_hr`, uses dedicated `hr.payroll.*` capabilities and the `hr.payroll` sub-feature, and retains the [open payroll release gates](../../docs/WORKSPACE.md#الرواتب-السعودية-بوابات-الإطلاق-المفتوحة).
- Compensation edits apply prospectively to payroll calculations. Locked payroll months
  retain their approved results and are excluded from recalculation. Compensation audit
  events record the names of sensitive salary and employee bank fields that changed.
  The values stay out of general audit logs.
- Approved leave cancellation uses a company policy: manager approval by default, direct employee cancellation or manager-only cancellation. A pending cancellation preserves the approved leave and balance until the decision. See the [approved workflow](../../docs/superpowers/specs/2026-10-23-approved-leave-cancellation-design.md); implementation and passing checks do not establish deployment.
- Self-service: `/account` aggregates permission-filtered personal contributions from applications; profile, leave, employee requests, pay, assets, documents, schedule and personal settings use canonical `/account/*` routes.
- Settings: users, roles, access log, institution branding (one document colour for invoices, reports and printouts; it never themes the interface, which keeps the fixed LiwanOS palette; ignore the backend's legacy `secondary_color` field; name and logo require `settings.company.manage` in LiwanOS).
- Authorization is capability-based, not role-name-based.
- Default locale Arabic / RTL-first; English secondary. Business screens are real routes: direct link, refresh, back with list filters. The only overlays are the ones listed in [DESIGN.md](../../DESIGN.md) section 5. Do not stack business dialogs.
- Presentation follows [DESIGN.md](../../DESIGN.md); architecture, contracts and security belong to [AGENTS.md](../../AGENTS.md). `CLAUDE.md` imports those instructions and does not own a separate policy.

## Brand Commitments

Name: ليوان (LiwanOS). Binding UI constitution: [DESIGN.md](../../DESIGN.md). This file does not define a second theme.

## Evidence on Hand

- Routes and copy: `app/pages/`, `i18n/locales/{ar,en}/`.
- Product boundaries: [AGENTS.md](../../AGENTS.md); [CLAUDE.md](../../CLAUDE.md) is its import adapter.
- Do not fabricate testimonials, metrics, pricing, or deploy approvals.

## Product Principles

1. Customer data stays isolated even when application services are shared.
2. Employees work in LiwanOS; the LiwanOS vendor administration (`apps/vendor-admin`) is a separate staff application, not part of this product.
3. Business applications share a coherent platform; projects, tasks and HR are
   among the initial domains, with their own contracts, within the broader product vision.
4. Capability and record/company context gate every action.
5. Work screens are addressable: link, refresh, back, filters.
6. Prefer connected workflows and reuse of existing Odoo business capabilities
   over recreating isolated systems or duplicating business data.
7. Keep vision, implementation evidence, and measured cost outcomes explicit.

## Accessibility & Inclusion

Product requirements already binding in DESIGN.md: Arabic RTL-first and English LTR, two appearance modes (light and dark), three type sizes, keyboard use, reduced motion, text contrast ≥ 4.5:1 and fill ≥ 3:1. No additional inclusion standard was confirmed.

## Open Decisions

- First-run persona inside the company (which employee job the empty states speak to first).
- Application rollout order, commercial packaging and pricing, and evidence
  for total-cost comparisons against fragmented systems.
