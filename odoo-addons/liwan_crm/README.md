# liwan_crm

The CRM application: opportunities, calls, follow-up, import and export under `/api/v1/crm`, and its settings.
This file documents the lead intake and the journey reads; the rest is described by the routes' own serializers and tests.

## The journey of an opportunity

- `GET /api/v1/crm/opportunities?customer_id=<id>` lists the opportunities linked to that customer, under the usual visibility
  rules and filters (the export takes the same filter). The list is empty for a customer the caller cannot see, or when the
  caller may not pick a customer.
- `GET /api/v1/crm/opportunities/<id>/history` (`limit`, `offset`) is the `{items, total}` page of the stage and agent changes,
  newest first. It is gated like the opportunity itself.
- `won_at` on the opportunity is when it was won, and null unless it is won.
- A new customer made from an opportunity (the link or the sale) takes its agent as owner only when the caller could have
  picked that agent; otherwise it has no owner, and the link or the sale goes through. That leaves out an agent who was
  archived or is vendor support, and, when a holder of `access.users.read` (a system administrator) links or wins, an agent
  homed in another branch. An existing customer keeps its own owner.

## Lead intake

An intake (`crm.lead.intake`, company-scoped) is one inbound channel of a company. A `server` intake is bound to secret keys of
`liwan_integrations_sa`; a `web_form` intake is reached through a lead form of a website. The one route below creates leads through
them. Spec: `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md`, section 12, and
`docs/superpowers/specs/2027-01-01-site-connection-foundation-design.md`.

### Settings

`GET|POST /api/v1/crm/intakes` and `GET|PATCH /api/v1/crm/intakes/<id>` (no delete: disable with `active: false`), behind the
feature `crm.enabled`; reads need `crm.settings.read`, writes `crm.settings.manage`. A list is `{items, total}` and hides
disabled intakes unless `?active=false|all`.

Writable fields:

- `name`: 1 to 200 characters.
- `mode`: `server` (secret keys, the default) or `web_form` (a website's lead form); fixed at create.
- `source_id`: an active `utm.source`, required. The lead's source is always the intake's, never the request's.
- `team_id`, `user_id`, `tag_ids`: the team and the agent must belong to the company and the agent must be eligible for
  opportunities. An agent set here takes every new lead; otherwise the company's distribution does (see "Who takes a new lead").
- `dedup`: `email`, `phone` or `email_or_phone` (default).
- `business_email_only`: refuses a free-mail address (`serializers/free_mail.py`, `data/free_mail_domains.txt`) and a
  submission without an email.
- `allow_sales_requests`: `server` intakes only (see below).
- `rate_limit_per_minute`: 1 to 600 (60), the intake's own limit for every kind of key.
- `active`, and `revision`: the PATCH body carries the revision it was read at, and a stale one is 409 `conflict`.

The serialized intake also carries `source_name`, `source_code` (`utm.source.code`, a stable code the starter sources seed,
for example `website`), `team_name`, `user_name` and `tags`. The human check and the per-visitor limit are not settings of an
intake: they belong to the website.

### Website lead forms and keys

CRM registers, through `liwan.integration.registry` (`models/integration_registry.py`):

- the key scopes `crm.leads.create` (browser-safe) and `crm.leads.reference.write` (secret keys only). A secret key with either
  scope is bound to an active `server` intake of its company; creating one on a `web_form` intake is 422 `invalid`;
- the website component `crm.lead_form` (scope `crm.leads.create`, capability `crm.settings.manage`), whose one field is
  `crm_form_ids` on `liwan.integration.site`: rows of `liwan.crm.site.form` (`name`, `intake_id`).

A form name is `^[a-z][a-z0-9_-]{0,31}$`, unique in its site, and leads to a `web_form` intake of the site's company; `default` is
the form of a request that names none. Forms are deleted with their site, and an intake that a form names cannot be deleted. A
save that sends the forms replaces every row. Websites and their publishable keys are made with `/api/v1/integrations/sites*`
of `liwan_integrations_sa`; secret keys with `/api/v1/integrations/keys`.

The human check is Cloudflare Turnstile on the connection the website names. The Turnstile provider, its connection test and its
use `turnstile.human_check` belong to `liwan_integrations_sa`, and the lead form cannot be switched on for a website without one.

### The lead route

`POST /api/v1/integration/crm/leads`, scope `crm.leads.create`, `auth='integration_key'` (`controllers/lead_intake.py`). Body:
`name` (1 to 200), `email` (valid, at most 254), `phone` (at most 32, read in the tenant's phone country), `company` (200),
`message` (5000), `page_url` (https, 2048), `human_check_token` (2048), `form` (website keys only, `default` when omitted) and
`sales_request` (secret keys only, see below); at least one of `email` or `phone`; unknown fields are
422 (the name echoed in `field` is cut to 64 characters). No text holds a NUL or another control character (422 `invalid` with the
field); only `message` may keep line breaks and tabs. A new lead keeps the page and the message in its description. Answer `202 {status: "received"}`, and `lead_id` too for a secret key.

The order is the abuse defence:

1. The auth method accepts the key (a website key only while the lead form is on for its site). The key then leads to its intake:
   a secret key to the `server` intake it is bound to (sending `form` is refused), a website key to the active `web_form` intake
   behind the named form of its site. Every mismatch (unknown form, a form of another site, an archived intake) is the same single 404.
2. The body is validated (422 `invalid` with `field`), and the free-mail check runs when the intake asks for it.
3. A website key: `site_write_guard` of `liwan_integrations_sa`, in this order: the site's per-visitor limit (429 `rate_limited`
   with `Retry-After`; visitors past the fiftieth in a minute share a count of the key's size), the human check (422 `invalid`,
   `field: "human_check"`: no token, no usable connection, Cloudflare refuses or fails in any way, or the hostname Cloudflare
   returns is not the host of one of the key's allowed origins), then the key's own limit. A failed check so reaches no counter but
   the visitor's, and neither storage nor dedup. Then, for every key, the intake's limit (own counter table
   `liwan.crm.lead.intake.bucket`, one atomic statement per minute on its own cursor, an hourly cron deletes rows older than a day).
   Odoo replays a whole request after a serialization failure, so the Cloudflare verdict and the charges are kept for the request
   (`once_per_request`): a replay asks Cloudflare and counts once.
4. Dedup: an open lead (active, not won, not lost) of the company that matches by lower-cased email or E.164 phone, as the intake's
   `dedup` says. A match fills only its empty fields and gets the submission as a plain-text note, unless the text is the one the lead
   took last (`liwan_intake_digest`, a SHA-256), so a repeated identical submission cannot flood the lead's chatter; no new lead.
   The lead gains the intake's tags, and the intake is kept in `liwan_matched_intake_ids` (the creator stays in `liwan_intake_id`).
   The merge note is written by the system and keeps the submitted name, email, phone and company text, so it falls under the declared
   `chatter_history` limit of the privacy contract, like any other message on the lead.
   Overlapping submissions of one email take turns through a transaction advisory lock on (company, email); a request that finds it
   held waits for the holder. Waiting is not enough at REPEATABLE READ (the waiter's snapshot predates the holder's commit), so once
   the lock is its own the request looks for the newest open lead with that email on a cursor of its own (a new snapshot, the same
   identity and company, no `sudo()`); a lead that cursor sees and the request's snapshot does not raises `ConcurrencyError`, and Odoo
   replays the request in a snapshot that sees it. A new lead is created
   as the machine identity of the key. The answer is the same shape for both.
5. Visitor text is data: it is stored as text, escaped when it goes into an html field or message, and the export neutralises a leading
   `= + - @ | tab CR` in every exported text cell (`liwan_api/serializers/csv_export.py`).

The route runs as the machine identity (`group_integration_key`) and uses no `sudo()`. Its rows and rules in this addon:
`crm.lead` read, write and create (no unlink) with the global visibility rules narrowed for this identity to the OPEN leads of
the request's company, plus reading only the closed ones an intake created or matched, and no lead of an erased customer
(`security/crm_rules.xml`), so dedup matches and merges without elevation and never reaches another company's lead; read, create and write on
`liwan.crm.lead.reference` of the request's company; read on `crm.lead.intake`, `liwan.crm.site.form`, `crm.tag`, `liwan.crm.settings`, `crm.stage` (the start stage); read on
`res.partner` limited by a group rule to its own partner (the author of a merge note, `security/crm_settings_rules.xml`),
`res.company`, `crm.team`, `utm.source` and `mail.message.subtype`; read and create on `mail.message`. The
note of a merged submission is posted as a `notification` message, because Odoo refuses an internal comment to a share user. Nothing
else of CRM: no `res.users`, no rotation, no notification rows. Its read of websites, of the
connected Turnstile connection and of that connection's secrets comes from `liwan_integrations_sa`.

`liwan.crm.site.form` is read by a CRM settings reader and an integrations reader (the website answers carry the forms), and
written by `crm.settings.manage`. A global rule limits it to the allowed companies.

### The lead reference route

`PUT /api/v1/integration/crm/leads/<id>/reference`, scope `crm.leads.reference.write` (secret keys, bound to a `server` intake;
`controllers/lead_references.py`). It attaches one external record per `kind` to a lead (`liwan.crm.lead.reference`), and the
opportunity carries them as `references`. The body, the answer and the last-write rule are in the spec, section 12. The key
writes only on a lead its intake created or matched, open or closed, whose customer was not erased; any other lead is the
single 404. CRM shows `title` and
`detail` as sent. Users read a reference where they read the lead and nobody writes one in the product. The key's text can
hold personal data, so the customer privacy export carries the references of the customer's leads and the erase deletes
them (`models/privacy_hooks.py`); only the erase capability may delete one, and only where the caller reads the lead. A first
reference and an erase that overlap never miss each other: the reference locks the lead the erase writes, the erase looks for
references in a new snapshot once it holds the leads, and the one that comes second is replayed by Odoo (no `sudo()`).

### Who takes a new lead

The route never assigns. The machine identity is a share user, and the round robin (`liwan.access.service` calls `user.has_group()`
on other users) and the assignment bell (a documented `sudo()` of `liwan_notify`) cannot run as it. A new lead is stored unassigned
with `liwan_awaiting_distribution` set and `liwan_intake_id` pointing at its intake (`models/crm_lead_awaiting.py`); a lead made in the
product is never flagged and keeps its own distribution. Right after the route's transaction commits it requests a run of the
scheduled action `liwan CRM: give new intake leads their agent` through `ir.cron._trigger` (stock Odoo creates the
`ir.cron.trigger` row elevated and signals the cron workers after the commit, so the machine identity needs no row and a rolled-back
request wakes nobody). The action runs as `base.user_root` and also every 15 minutes as a safety net. It claims the flagged leads in
batches of 100 with `FOR UPDATE SKIP LOCKED`, so two workers never take the same lead, commits after each batch
(`ir.cron._commit_progress`) and asks to run again when it is out of time. A claim that meets a concurrent update ends its transaction and
is asked again in a fresh one (3 attempts), then the run ends cleanly and a later run is requested. For each lead, in its own savepoint:

- an open lead nobody holds yet goes to the intake's agent when the intake names one (the agent named at that moment) and the agent is still
  eligible (holds `crm.leads.work` in the lead's company, in the distribution pool, and is not vendor support), else to the
  company's distribution (round robin, on import or manual, as the company set it); the agent gets the `crm.assigned` bell;
- a lead somebody took, closed or archived meanwhile is left as it is;
- the flag is cleared in the same transaction, so a second run does nothing and nobody is told twice.

A lead that fails keeps its flag and is retried at the next run (the current run goes on past it); one failure never blocks the others. The log names the lead id and the
error class, never personal data. Worst-case delay: typically seconds (the wake-up), at worst 15 minutes (a lost wake-up, or no
cron worker at that moment). A `manual` company leaves the lead in the pool, as for any lead made in the product.

## Upgrade

`19.0.1.17.0` moves the lead form to website keys; upgrade `liwan_integrations_sa` (19.0.1.8.0) and `liwan_crm` in the same run.
`pre-intake-bucket-kind.py` empties the intake buckets and drops their `kind` column. `post-sites-from-web-forms.py` turns every
publishable key bound to a `web_form` intake into the key of a new website named after it, with the lead form `default` to that
intake, the intake's old per-client limit as the visitor limit, and the company's lowest-id connected Turnstile connection. The key
value does not change, and a disabled key becomes an archived website. It then drops the intake's old human-check
and per-client limit columns. A key whose intake is missing or is not a web form stops the upgrade. A migrated website whose
company has no connected Turnstile connection gets none: its form fails the human check until someone connects Turnstile and chooses
the connection on the website. The pre-release checks are in `docs/migrations.md`.

`19.0.1.12.0` adds `crm.lead.intake`, its bucket table, `utm.source.code` (the migration seeds the starter codes), the lead's
`liwan_awaiting_distribution` (partial index on the awaiting leads), `liwan_intake_digest` and `liwan_intake_id` columns (the ORM adds them empty: no existing lead awaits), the distribution action
and the dependency on `liwan_integrations_sa`.

`19.0.1.13.0` adds `liwan.crm.lead.reference` and the lead's matched intakes (both start empty).

`19.0.1.14.0` links the capability groups of CRM and of its products to the vendor support group. The support account administers
CRM while the tenant keeps support access on (the price policy, the visibility, the view log, the distribution pool and
another owner of an intake wait for the tenant's switch, `_liwan_approval_fields`), but it is never an agent: what it creates goes to the company's distribution, and a
price outside the company's policy is the tenant's own decision (403 `support_cannot_decide`). A call it logs counts no attempt.
The upgrade also takes it out of the leads (open ones go back to the distribution), the distribution
pools, the intake owners, the stock Sales team and the followers; where nobody may assign an open one, it tells the tenant's
administrators.

### Explicit sales requests from a trusted server

A settings manager may enable **Receive sales requests** (`allow_sales_requests`, default `false`) on a `server` intake in the company's CRM intake settings. The setting does not change any existing opportunity. A `web_form` intake or publishable key cannot use it. Enable it on **both** the demo registration intake and its separate quote intake, use secret keys bound to their own intake, and configure the source and distribution owner there. Keys and deployment configuration stay server-side.

Registration still sends only `{name, company, email, phone}` and creates or matches a normal opportunity. An explicit quote sends those original values plus `sales_request: {id, company, activity, contact}`. `id` is the stable quote UUID; `contact` is `registered` or `alternate`. Only `alternate` also sends `contact_name` and E.164 `contact_mobile`. Quote text fields are 1–120 characters; there is no free message or page URL in this form. The alternate is unverified request contact data, never a login or replacement identity.

An accepted, linked request returns HTTP 202 `{status: "received", lead_id}`. A saved identity conflict returns HTTP 202 `{status: "review"}` without a lead ID. This is a terminal manual-review receipt, not an ordinary delivery to a lead. The conflict appears only to company CRM assigners in the existing opportunities page; **Conflict handled** acknowledges review without linking records. Registration conflicts are handled there as well. Normal intakes keep their original matching policies.

A new quote raises native priority, schedules a call now while preserving an earlier due time and triggers the existing distribution cron after commit. That cron sends one internal sales alert to the eligible owner, or to eligible assignment managers. No external communication is sent. A completed sales call or closure clears hot priority; history remains. A retry of the same UUID returns its existing result and never reheats the opportunity or duplicates its alert. Changed data under a previously accepted UUID is refused. Only the detail response includes history; opportunity list responses keep `sales_requests` empty. Customer privacy operations scope alternate contacts separately from the original registration. Erasing a contact from an unlinked registration conflict also replaces its `request_id`, which was derived from the submitted details, with a random value, so the same submission sent again is a new request. Quote UUIDs are kept.
