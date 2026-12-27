# liwan_core

The LiwanOS foundation: access roles and capabilities, accounts and their links, sign-in codes, branch policy and
branding. It depends on `base` only and names no application.

## One establishment, one VAT number and country

A branch is a location of its root company's legal establishment, so its VAT number and its country are the root's, on the
company and on its partner. Both are root-delegated fields (`_get_company_root_delegated_field_names`), completed in four
places base does not cover:

- `create` puts them in the values, or on an empty contact given as `partner_id`, before base validates the new row.
- A constraint of `res.partner` refuses a branch another value with `403 vat_is_set_on_the_root` or
  `403 country_is_set_on_the_root`, on the company or on the partner and whoever writes.
- A write of the root's partner reaches the active branches, as base's own write of the company does.
- A restored branch takes them again: base skips archived branches (see section 9 of
  [the Odoo update assessment](../../docs/odoo-update-assessment.md)).

Changing the root's number needs `settings.company.vat.manage`, as changing its registration does; `settings.company.manage`
alone is refused with `403 forbidden`. Both are checked in `_liwan_write_company_profile`, the one writer of the company
profile. Sending the present number is no change and is not checked
again, also in another spelling within the formats of the company's own country; a number of another country (an EU prefix
on a Saudi company) in another spelling counts as a change and needs the right.

The partner of a company takes no parent contact and is never merged into another contact: stock would change its country
or its number past these checks. A read-only branch still takes the values of its root (`_root_delegated_write` in
`read_only_guard.py` of `liwan_platform`).

A second legal entity needs a workspace of its own.

## Where account mail goes

The invitation link, the reset link, the sign-in code and the security notices go to one address, which
`res.users._liwan_account_address` owns and every sender reads: the login when it is an email address, else the single
address in the account's email, else nowhere. An edit of the contact or of an employee's work email therefore moves no code
of an account with an email login, and inviting an existing contact leaves its email as it is. The vendor's team account
has no address at all (`models/support_account.py` of `liwan_platform`).

## The account fence (R9 exception)

`models/account_fence.py` overrides `create`, `write` and `unlink` on `base`. It refuses the vendor-support account any
change of another person's account, role or membership with `403 forbidden`, also under `sudo()`.
Each model declares its account fields in the addon that owns it (`_liwan_account_fields`, `_liwan_account_owner`,
`_liwan_concerns_other_account`); a model that declares nothing costs one attribute check. A stock model outside `base`
is declared in the lowest addon that depends on its module (`auth.passkey.key` in `liwan_platform`).
A table of the access or sign-in family with nothing to protect says why in `_liwan_account_exempt`, and
`tests/test_account_fence.py` fails on one that says neither; `test_support_sign_in_keys.py` of `liwan_platform` does the
same for the stock `auth_*` modules. A method that changes identity with raw SQL calls
`_liwan_require_account_administrator` itself.

If Odoo ships a narrower extension point that sees the caller and the values of every ORM write even under `sudo()`,
move `_liwan_fence_support` onto it and delete the three overrides; the declarations stay as they are.

## The approval fence

`models/approval_fence.py` is asked from the same three overrides. It keeps the vendor-support account from changing who
approves, up to what limit, and how far other people's roles reach. The addon that owns such a field declares it in
`_liwan_approval_fields`; the declarations of several addons on one model add up. `_liwan_approval_baseline` and
`_liwan_approval_matters` narrow what counts, `_liwan_approval_company` names the owning company where it is not
`company_id`, and a settings model with nothing to protect says why in `_liwan_approval_exempt`.

Where a row applies is part of what it decides: `company_id` and `active` of a declaring model are protected with its
fields, unless `_liwan_approval_open` names one with the reason it changes nothing about who decides. A link that places
the row in another way is declared like a value. Support never decides, so it may not name itself either: only the
`res.users` fields in `_liwan_approval_self_open`, each with its reason, take it. Leaving a field it is in stays open,
unless the model says the empty place decides something: a department of `liwan_inbox` without an active member hands its
conversations to every agent, so support leaving the last place counts (`_liwan_moves_only_itself`).
`test_approval_settings_census.py` of `liwan_api` checks the answers of every installed addon.

A stored field that stock computes changes without a write, so the write that causes it is what counts. The addon that owns
the row adds the value stock will give it (`_liwan_approval_changes`: a department follows its parent's company), or, when
the cause is a row of another model, asks the fence about the rows it moves (`_liwan_fence_approvals`: the company of a
resource moves its employee). A contact merge repoints links with raw SQL: `_liwan_fence_merge` of `res.partner` lets the
owner of such a link ask before it.

The switch is `res.company.liwan_support_approval_settings` on the root company, off by default. The customer's system
administrator changes it (`_liwan_set_support_approval_settings`); it is account identity, so support never can, whether it
is on or off. Off: support gets `403 forbidden`. On: the change goes through and is recorded as
`support.approval_settings_changed` in the root company's access log, and `_liwan_support_changed_approvals` lets a shared
service tell the administrators.

The switch opens settings, never an account. When support archives an employee whose account is open, the account stays as
it is and `_liwan_support_kept_account` lets the same service tell the administrators.
