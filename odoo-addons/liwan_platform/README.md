# liwan_platform

The platform layer over `liwan_core`: the tenant profile, entitlements, seats and branches, the feature registry,
maintenance and storage.

## The team account

`liwan.tenant.profile._liwan_ensure_support_account(name, login)` creates the vendor's one named support account of a
workspace and gives it the fixed XML id `liwan_platform.support_account` (its contact: `support_account_contact`). It is
for the trusted operator only. A second call returns the account and changes nothing, whatever name or login it is given.

- Its one group is `liwan_core.group_vendor_support`: what support may do, the support switch, the account fence, the
  approval decisions and the seat count all follow from it.
- It has no password, email, token or role. It takes no seat, also when every seat is taken: it is created archived and
  activated once it counts as support.
- It belongs to the root company and to every branch. `res.company.create` adds it to each later branch.
- Whoever is signed in as it is a visitor, so it may not give itself a way to sign in: its login, password, email and
  mobile number, API keys, passkeys, second step, sign-in codes, links and remembered devices answer `403` to the account
  itself too. It keeps its preferences (language, time zone, display). This holds for the team account alone; another
  support account manages its own sign-in as before.
- `LiwanSupportAccountFence` (`models/support_account.py`) refuses everybody but the system identity any change of the
  account, its contact, its groups, companies, roles, links or credentials with
  `403 protected_user`, also under `sudo()`. It reads the account declarations of `liwan_core`'s fence, so a model that
  declares its account fields there is covered on both sides. A method that changes an account with raw SQL is out of
  its reach: the API key generator asks for itself, and the account services refuse support accounts by group. The stock
  contact merge also repoints with raw SQL, but always writes the contact it keeps and deletes the others through the ORM,
  so the fence refuses it and the transaction is taken back.
