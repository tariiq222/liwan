# liwan_core

The LiwanOS foundation: access roles and capabilities, accounts and their links, sign-in codes, branch policy and
branding. It depends on `base` only and names no application.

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
move `_liwan_fence_accounts` onto it and delete the three overrides; the declarations stay as they are.
