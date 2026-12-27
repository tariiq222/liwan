# liwan_customers

Shared service (rank 3) that owns the commercial party: the customer or vendor on `res.partner`. It is the only
writer of a party's identity (`name`, `phone`, `email`, `is_company`, `parent_id`, `active`, `company_id`) and of its
owner (`user_id`), and names no application.

- `liwan_party` marks a party, its contacts included. A user's or a company's partner is never one.
- `liwan_non_resident` declares the commercial party non-resident for tax (false until declared, never guessed from
  its VAT number or country). `_liwan_set_non_resident(party, value)` writes it on a visible active commercial root
  only, under the service marker; a contact reads its root's, and may only lose a declaration of its own made while
  it was a root. The consuming application authorizes the caller. The subject export carries it and the erase clears
  it unless an application retains records it applies to.
- `liwan.customers.service` normalises phones to E.164, finds candidates by phone, resolves the customer of an
  action (409 `conflict` with the candidates until the caller names one or asks for a new one), and creates, edits,
  archives and restores a party as the caller under its own marker in the `res.partner` write guard.
- `group_customers_party_writer` holds read, write and create on `res.partner`, never unlink. The `res.partner`
  overrides limit what this group alone grants: a caller whose create or write right comes only from it writes
  parties only and creates them only through the service. A right the caller has from another group is untouched.
  `customers.manage` implies it; an application that creates a customer inside its own action implies it from its
  own capability group. There is no group rule on `res.partner`: a group rule would narrow every other holder's
  rights too, because Odoo joins group rules with OR across a user's groups. The "right only from this group"
  check reads stock's group expression, which absorbs a group into one that implies it: a group that implies the
  party writer must not hold its own `res.partner` write row, or its holders are limited to parties too. No group
  does today.
- Stock renames the holder of a partner's bank accounts, as the caller, when it renames the partner. So
  `customers.manage` holds write (no create, no unlink, no group rule) on `res.partner.bank`, and the
  `res.partner.bank` override limits a caller whose bank right comes only from it to that rename: `acc_holder_name` of
  a party's accounts while the service renames the party. A bank right from another group (Finance) is untouched.
  The row is on the capability group, not on the party writer, because Finance's group implies the party writer and
  stock's group expression would then absorb Finance's own row.
- `_liwan_adopt` turns a consumer's existing partners into parties in its migration. A family is decided at its root:
  it is skipped when any member is a user's partner, a company's partner or an employee work contact (the stored
  `employee` flag of `res.partner`), or when the root's parent is no party. A phone is normalised in the partner's
  country, else the tenant's; one that does not validate is cleared and kept at the top of the internal note.
- The owner is the employee responsible for the customer: stock `res.partner.user_id`, served as `owner` (a `PersonRef`)
  next to `created_at` in the detail and the list. `owner_id` on create and edit sets it and null clears it; it needs
  `customers.manage` and names someone the people picker offers the caller: an active internal user of the working
  company who is not vendor support (`_liwan_people_domain` of `liwan_core`; `422 invalid` on `owner_id` otherwise). A
  holder of `access.users.read`, a system administrator included, sees only the users homed in the working company, so
  they cannot name one homed in another branch. The new owner gets no stock assignment mail, whose link leads into Odoo.
- An owner that a request does not name is taken only from someone the caller could pick, and is nobody otherwise. A
  person created under a company, or moved under another one while they have no owner, takes that company's owner;
  `owner_id: null` leaves them without one. An application may suggest one for a new customer (`suggested_owner` of
  `_liwan_resolve` and `_liwan_create`). Nothing follows later: a company that gets or changes its owner leaves its
  existing contacts as they are, so they still show under `owner_id=none`.
- `GET /api/v1/customers/{id}/history?limit=&offset=` (`customers.read`) lists the changes of the owner, newest first, as
  the `{items, total}` page of `liwan.tracking.history` (`liwan_api`): the author, the time and the old and new user with
  their ids. An owner given at creation is not a change, so the first entry is the first change after it.
- An erase keeps the owner and this history: both name employees, not the customer. It leaves what stock tracked of the
  name, phone, email and tax number in the chatter (`chatter_history` in `not_covered`), so the route serves `user_id`
  alone and none of those fields may join it.
- A parent party is shared with at least everyone its contact is shared with: its company is unset or the contact's.
- `liwan.customers.settings` is the tenant's policy: customer sharing (`establishment`, `branch`), the phone
  country, the party kinds and the custom fields. `GET /api/v1/customers/settings` is read by a holder of
  `customers.read` or `customers.settings.manage` in the working company, because the forms need the party kinds
  and the field definition; `can_manage` says whether a write would pass. A write needs
  `customers.settings.manage` in the working company and in the root company: a branch manager reads and cannot change.
- `party_kinds` (`individuals`, `companies`, `both`; default `both`) decides what a new top-level customer may be.
  `POST /api/v1/customers` refuses a top-level customer whose `is_company` disagrees with `422 invalid` on
  `is_company` with `details.reason = party_kind_not_allowed`. A contact under a company parent is accepted in every
  mode. Customers an application creates inside its own action, and every edit, are not checked: the setting decides
  the forms of new customers and has no effect on existing data.
- `auto_link_single_match` (boolean; default `false`) lets an inbound message on a channel that authenticates the
  number (WhatsApp) link its contact to a customer without staff when exactly one active customer in the channel's
  company scope (no company, or the channel's company) has that phone. Zero, or two or more, match nothing. It applies
  to contacts that arrive after the change. The reader is `liwan.customers.service._liwan_authenticated_single_match`,
  which runs only for the superuser (the events cron).
- `liwan.customers.service._liwan_single_match(number, company)` is the one search behind it: the single active party
  of the company scope with that E.164 number, or none when no party or more than one has it. It reads with the
  caller's rights and does not depend on `auto_link_single_match`; Telephony names a caller with it.
- Custom fields are stock `res.partner.properties`: one definition per database in `properties.base.definition`,
  written through `PATCH /api/v1/customers/settings` (`fields`, the whole definition in display order; a field left
  out is removed) and parsed by `liwan_api/serializers/properties.py`. Values are `properties` on the customer wire
  shape, accepted on create and edit (null clears one), written by the service under its marker like the identity,
  and filtered on the list and the export with `property.<key>=<value>`. Only parties carry values through the routes.
  Removing a field that still has a value on any party, or an option of a selection or tags field that stays and that
  any party holds (archived ones and every company counted), answers `409 custom_field_values_exist` and changes
  nothing. Its `details` are `{fields: [{key, label, count}], options: [{field_key, field_label, key, label, count}]}`
  (`count` is the number of parties, each counted once per field or option); the same write with
  `confirm_field_removal: true` then goes through and clears the values and the option keys through the ORM, because
  stock leaves them in the stored column. An option nobody holds is removed without a question.
  `confirm_field_removal` without `fields` is a 422.
- D5, the definition without `sudo()`: stock writes the definition for `base.group_system` only. This addon adds an ACL
  row (read for internal users, read and write for `group_cap_customers_settings_manage`, no create or unlink) and one
  record rule on `base.group_user` limited to the `res.partner.properties` row, so the settings manager writes the
  definition as the caller and no other model's definition is readable or writable through those rows. The route
  checks the capability in the working and the root company. The `sudo()` of `_liwan_every_party` counts and
  clears values that the company fence hides from the root manager.
- `GET /api/v1/customers/settings/countries` lists the countries (`{id, code, name}`, by name in the session's
  language, no paging) for the phone country setting and the country of a customer's address; it needs
  `customers.manage` or `customers.settings.manage` in the working company.
- A commercial party (no parent) carries its company identity on stock columns plus one field of this addon:
  `external_ref` (`ref`), `legal_name` (`liwan_legal_name`), `tax_number` (`vat`), `commercial_registration`
  (`company_registry`), `address` (`street`, `street2`, `city`, `zip`, `country_id`) and a logo (`image_1920`, JPEG
  or PNG up to 5 MB, parsed by `liwan_api/serializers/image.py`; the wire says only `has_logo`). Texts are trimmed and
  an empty one clears; a contact refuses them, and a party given a parent must clear its reference, legal name, logo,
  tax number, commercial registration, address and state in the same write. A tax number refused by the stock VAT check (base_vat, when installed) is `422 invalid` on
  `tax_number`. The service writes them under its marker; liwan_finance may write the tax, registry and address
  fields under its own.
- The company profile (`/api/v1/admin/company`) shows and edits the legal name of the tenant's own company as an extension:
  `res.company.liwan_legal_name` is related to the same field of the company's partner, so the value is stored once.
- A non-empty `external_ref` is unique among parties, archived included, of the same company or when either party is
  shared (`422 invalid` on `external_ref`). The service checks what the caller sees before writing, a constraint on
  `res.partner` checks every branch, and the unique index `res_partner_liwan_party_ref_unique` covers the same
  company and two shared parties under concurrent writes.
- The list and the export also filter on `is_company=true|false`, so a form can search company customers to pick a
  parent, and on `owner_id=<user id>|none` (`none`: nobody is responsible). Anything else is `422 invalid`.
- `customers.enabled` is a derived key, not an entitlement: `liwan.entitlement.service` of this addon adds it to
  `_liwan_readable_features` when one key of `_liwan_customers_feature_keys()` is readable, and to
  `_liwan_writable_features` when one is writable, so `/me` tells the web client whether the routes are open and
  whether the tenant is read-only. It is in no registry, plan or catalog; the route gate is unchanged. A test that
  asserts the exact contents of those lists sees it whenever `liwan_customers` is installed.
- `customers.export` (sensitive, depends on `customers.read`) opens `GET /api/v1/customers/export`: a CSV of the
  parties the caller can see with the list filters (`q`, `archived`, `property.<key>`, `is_company`, `owner_id`), the identity columns and one
  column per custom field, with the formula-safe cells of `liwan_api/serializers/csv_export.py`. A result of more than
  `EXPORT_MAX_ROWS` (50 000, the one limit of every row export) is refused with `422 export_too_large` and
  `details: {rows, max_rows}`; it is counted before any row is loaded, and narrowing the filters brings it under.
- Routes under `/api/v1/customers` are opened by the feature keys that applications register in
  `_liwan_customers_feature_keys`. An application registers the capabilities that may pick a customer in
  `_liwan_customers_pick_capabilities`.
- `GET /api/v1/customers/pick?q=&limit=&offset=` is the picker for a holder of `customers.read` or of a registered pick
  capability: the active parties the caller can see whose name matches `q`, as `{items: [{id, name, is_company,
  phone_last4}], total}`. The phone is never returned whole, and no other field is.

## Contacts and the company's documents

Stock `res.partner._fields_sync` copies a company's address and tax number down to its contacts, and pushes a
contact's own values up onto a parent that lacks them. The service keeps that sync from reaching a parent as the caller
(a protected actor's parent write is refused by the `liwan_core` guard):

- A contact that keeps its parent refuses every document key (reference, legal name, tax number, commercial
  registration, address, logo), a null included, because clearing an address key on a contact would reach the
  parent's through stock.
- Moving a contact to another parent clears the copies it held (address, state, tax number, commercial registration)
  in the same write, so stock does not push the old company's values up onto the new parent. Only a child of type
  `contact` holds synced copies; an adopted delivery or invoice child address is its own data and is left alone.
- The state follows its country: giving an address with a country that does not contain the stored state clears the
  state.
- A contact that becomes a customer of its own (`parent_id` null, or `is_company` ticked) loses the tax number and the
  commercial registration it held, because they are its former company's and its new invoices would carry them. A value
  the same request gives wins over the clearing. The address stays as it is. The service does this in
  `_liwan_document_values`, so every edit through `_liwan_update` follows it, the Finance partners route included; a
  direct `res.partner` write does not.
- Erasing a single contact clears its copies (address, tax number, commercial registration) while the company keeps
  its values. This works through the `_fields_sync` override in `models/res_partner.py`, which honours the context key
  `SKIP_UPSTREAM_SYNC`, set only by the erase in `models/privacy_hooks.py`.

## When a contact leaves its customer

`res.partner._liwan_contacts_left(former)` announces that contacts left their customer, so the addon that owns a
document naming a contact can keep the document with that customer. `former` is `{contact: the res.partner that was its
commercial partner before the write}`. This addon does nothing in it; another addon extends it through `super()`.

- The `res.partner` write override calls it after `super().write()`, once per write and only when a contact left, in the
  caller's own environment, superuser writes included.
- A contact leaves when it gets a parent of another customer, loses its parent or becomes a company. The contacts under
  it that follow it are in `former` too, archived ones and the ones a record rule hides from the caller included,
  because stock moves them all. The map may hold contacts the caller cannot read, so an override reads their fields with
  `sudo()`.
- A rename, an archive and any other write never call it. Neither does a customer that becomes a contact, for itself or
  for the contacts that follow it (next section).
- Only an ORM write reaches it. Deleting the parent (the database clears `parent_id`) and the SQL updates of the stock
  merge wizard do not.

## When a customer becomes a contact

A customer that has financial documents of its own is never attached to a company: stock would re-book them on the company
silently (owner decision 2026-12-25). The write is refused with 422 `customer_has_documents`, whose message asks for a new
contact under the company instead. A customer without documents is attached as any other.

- It covers a customer that gets its first parent and a company under a parent whose `is_company` is unticked. Moving a
  contact between companies, detaching it, renaming and archiving are not concerned.
- `res.partner._liwan_owns_documents()` answers whether a customer of the recordset has such a document. This addon answers
  no; the owner of a kind of document extends it through `super()`: `liwan_finance` for invoices, bills, credit notes,
  receipts, payments and every other journal item (manual entries, bank statement lines), `liwan_payments_customers` for
  quotations, sales orders and online transactions. A document made with a contact under the customer is the customer's, and
  a cancelled one does not count. A received or authorized online transaction always counts; a pending one or an open
  checkout only while it may still be paid, by the windows of `liwan_payments/models/payer_service.py`.
- An answer looks with `sudo()` in every company, because the caller may not see the document. The message therefore names
  no document, number or amount.
- The `res.partner` write override refuses, superuser writes included, so every ORM write is covered (a company's
  `child_ids` too). The service refuses before it asks for the company identity to be cleared. The SQL updates of the stock
  merge wizard are not covered; no LiwanOS route opens it.
- Not covered, so the customer is attached: a subscription that has no order or invoice yet; a vendor's purchase order that
  has no bill yet; a document created at the same moment as the attach, which neither transaction sees in the other; a
  document that is cancelled, then set back to draft after the attach; and an online payment the gateway captures on a
  cancelled order after its window, or on a declined checkout that is still payable for a few minutes, which is booked on
  the company because stock books it on the commercial customer.

## Sealed models and the privacy log

A sealed model holds records about a customer that the law requires to keep and whose existence the caller of an erase
or an export must not learn. An application declares it in `liwan.customers.privacy.hooks` by overriding
`_liwan_subject_sealed()`, which returns model names, composed as
`[*super()._liwan_subject_sealed(), 'model.name']`. This addon declares none.
A sealed model belongs to a first-party addon (a stock model and a model on the no-customer-data list are refused) and
stores its own copies of what it has to keep: a stored `related` field through the partner link is refused, because an
erase would rewrite it. A model that delegates to the partner (`_inherits` on `res.partner`) is refused too, because its
name and contact fields live on the partner row that an erase clears. The log's dates are days of the company that logs
the request: the customer's own company, or the tenant root for a shared customer.

- A sealed model is skipped before any count: it never refuses an erase, is never listed, and its records stay.
- While any model is sealed, the erase preview's `not_covered`, the export's "Not included" sheet and the log's
  `retained` carry the fixed key `records_kept_by_law`, for every customer alike.
- The declaration is validated when the plan is built (preview, erase and export). A model that does not exist, has no
  stored link to a partner (abstract, transient and view models included), or is also named by a coverage item raises
  `ValueError`.
- The log (`liwan.customers.privacy.request`) holds `received_on` (the day the request was received: optional in the
  erase body, today by default, never later; today for an export), `reply_due` (computed, 30 days after
  `received_on`) and `retained` (the keys of what an erase left in place). The erase response returns all three; on a
  no-op the dates are `null` and `retained` is empty.
