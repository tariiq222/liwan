# Access, users and roles

Pages: `/settings/team/users` (`new`, `[userId]`, `access`, `branches`, `security`),
`/settings/team/roles` (`new`, `[roleId]`, `edit`), `/settings/team/branches`,
`/settings/team/access-log`, `/settings/company`, `/settings/system`, `/account`, `/account/settings`,
`/hr/employees/[id]/access`.
Owners: `liwan_core`, `liwan_api`, `liwan_hr` (employee accounts). Personas and status values: [README](README.md).

Custom roles can hold only `access.users.read`, `access.roles.read`, `access.audit.read`,
`settings.company.read`, `settings.company.manage`, `settings.branding.manage` and
`settings.maintenance.manage`; the other access keys belong to the built-in `system_admin` role, so
refusals for them use a persona without the key (for example `staff1`). Rows marked `custom role (...)`
need that role created through the UI first.

Error codes are the `code` of the JSON error body; the HTTP status follows. A row that names a route
lists it in Covers; the registered surfaces are checked by `python3 -B tools/e2e_scenario_coverage.py`.

## Core scenarios (original register)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-01 | Each persona signs in and sees only the applications its roles open | every persona | Sidebar lists exactly the role's applications | `GET /api/v1/me` | automated | `e2e/tests/access-matrix.e2e.ts` (11 personas, 2026-11-14 pass on the scratch Odoo stack): the sidebar's core row shows يومي, مهامي, الاجتماعات, المحادثات; «كل التطبيقات» (`/apps`) lists المشاريع; every link the sidebar and `/apps` offer opens without the forbidden page |
| ACC-02 | A page outside the persona's roles opened by URL | staff1 → `/finance` | 403 page «لا تملك صلاحية فتح هذه الصفحة» with a way back |  | automated | `e2e/tests/access-matrix.e2e.ts`: 19 pages per persona |
| ACC-03 | Invite a user by email with roles | it_admin | 201; the account has no password and shows a pending invitation; an invitation mail goes to the address; access log `user.invited` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); The user opens the emailed link, saves a mobile number and a password of 12 characters or more, then signs in with the given roles |
| ACC-06 | Send a user a password reset link | it_admin | The user gets an emailed link and chooses the new password; the old password works until then; log `user.reset_link_sent`, then `user.password_reset` once the link is used | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); An account with a pending invitation answers 409 `invitation_pending`: resend the invitation instead |
| ACC-12 | Disable the last access administrator | it_admin | Refused `last_access_admin` | `POST /api/v1/admin/users/<id>/disable` | planned | round 3 final: unreachable by construction. Only the built-in system_admin role holds access.users.disable (custom roles may not hold it: custom_role_permission_forbidden) and it also holds assign_roles, so the acting administrator always counts as the surviving one; the target must be in the actor's own company; self-change answers 422 self_access_change. Legacy admins also keep the root company an administrator; round 2: not runnable: legacy admins (e2e_admin, admin) always remain, so last_access_admin is unreachable without disabling a seeded persona |
| ACC-13 | Vendor support user is untouchable | it_admin | Refused `protected_user` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); Was 403 protected_user on the removed password route |
| ACC-14 | System admin manages access but cannot write HR or project records | it_admin | HR and project write actions absent or refused | `cap access.users.assign_roles` | automated | `e2e/tests/access-matrix.e2e.ts`: it_admin refused on /hr/employees/new and /projects/new |
| ACC-16 | Built-in role descriptions in Arabic | it_admin | Arabic text next to Arabic names | `page /settings/team/roles` `GET /api/v1/admin/roles` | planned | #139; fixed in code on `main`: all 27 built-in roles render Arabic descriptions in the UI via `builtinRoleDescription` (`apps/web/app/utils/labelFallback.ts`, `apps/web/i18n/locales/ar/access.json`, pinned by `apps/web/app/utils/__tests__/labelFallback.test.ts`); Odoo XML seed records still store English so raw API `description` text is unchanged; retest on scratch Odoo; previous finding: Known bug, `e2e/tests/bugs/roles-builtin-descriptions-english.e2e.ts` |
| ACC-18 | Create a branch (child company) and move a user to it | it_admin | Branch user sees branch data only | `page /settings/team/branches` `PATCH /api/v1/admin/users/<id>/branches` | planned | round 3 final: a branch (child company) and its membership can only be created from the Odoo shell (no UI/API); with shell-made membership the delegation flow was run instead (see ACC-309, ACC-311, ACC-312, ACC-295, ACC-319) and root-company users see no branch data without explicit branch roles; round 2: not runnable: branch membership cannot be granted (it_admin and created users belong to no branch; branch users hold only their own branch; no UI/API adds a membership); policy writes are shared state; needs a branch (child) company; none exists on the stack and no UI/API creates one |

## Session, identity (`/me`) and tenant lifecycle

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-31 | Request without a session | every persona | Any `/api/v1/admin/*` and `/api/v1/me*` call without a session cookie is refused (401); no data returned | `GET /api/v1/me` `GET /api/v1/admin/users` | planned | #177; fixed in code on `main`: a request without a session cookie is refused by the Nuxt session admission with 401 `session_required` before it reaches Odoo (`apps/web/server/utils/apiSessionAdmission.ts`), and no data is returned; retest on the web server; previous finding: anonymous call to /api/v1/admin/* and /api/v1/me through the web server answers 403 {code: session_required} (dev response also carries a stack), not 401; no data returned |

## Own account pages (`/account`, `/account/settings`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Second sign-in step (code)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-67 | Second sign-in step (code) for an account that may not sign in | staff1 | 403 `login_refused`, no Odoo text | `POST /api/v1/auth/code` `POST /api/v1/auth/verify` | planned | #197; row rewritten: the authenticator step is gone and the second step is a code; fixed in code on `main`: the pending second step checks again that the account may sign in and answers 403 `login_refused` (`_assert_login_allowed` in `odoo-addons/liwan_api/controllers/auth.py`; `test_a_support_account_without_support_access_is_login_refused` in `odoo-addons/liwan_api/tests/test_login_code_routes.py`); not yet re-run in the UI; needs a vendor-support account without support access, pending a code; previous finding (on the removed authenticator step): vendor-support account with TOTP (own user): login step answers {ok:false, mfa:totp}, then the second-step route answers 403 code `forbidden` with the raw Odoo English message «Sorry, Public user (id=3) doesn't have 'read' access to: User (res.users)…» instead of 403 `login_refused`; see findings3/access.md |

## Settings overview and navigation

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Users list (`/settings/team/users`, GET /api/v1/admin/users)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-87 | Search by name or login | it_admin | `q` matches name or login, case-insensitive; the URL keeps `?q=` | `page /settings/team/users` `GET /api/v1/admin/users` | planned | #176; fixed in code on `main`: `apps/web/app/pages/settings/team/users/index.vue` syncs `filters.q` to the URL with `watchDebounced` while typing (pinned by `apps/web/app/pages/__tests__/accessSettingsFixes.test.ts`); retest on scratch Odoo; previous finding: typing in the search box filters the list live but the URL only gets ?q= after pressing Enter; refresh after typing loses the query. Direct link ?q= restores correctly |
| ACC-107 | Bad role in the URL does not crash the page | it_admin | `?role_id=abc` yields no filter; no error screen | `page /settings/team/users` | planned | #176; fixed in code on `main`: `apps/web/app/pages/settings/team/users/index.vue` parses `role_id` and `department_id` via `queryPositiveInt` so non-numeric values are ignored (pinned by `apps/web/app/pages/__tests__/accessSettingsFixes.test.ts`); retest on scratch Odoo; previous finding: /settings/team/users?role_id=abc shows the generic error «حدث خطأ غير متوقع» with retry (API answers 422 role_id must be an integer); expected: parameter ignored |

## Invite a user (`/settings/team/users/new`, POST /api/v1/admin/users)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-110 | Invite with a valid name, login and roles | it_admin | 201; the panel says «أرسلنا دعوة إلى …»; the user page shows the pending invitation, roles and capabilities; access log `user.invited` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); The form has no password field |
| ACC-111 | Submit stays disabled until the form is valid | it_admin | Disabled while name/login empty, login not an email («اكتب بريدًا إلكترونيًا صحيحًا.») or no role chosen | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); The password fields and the confirmation are gone |
| ACC-115 | The form keeps its values after a failed send | it_admin | An error banner shows (for example «يوجد حساب بهذا البريد مسبقًا.») and the entered name, login and roles stay | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); Replaces the cleared-password check |
| ACC-119 | A password key is refused | it_admin | 422 `invalid` naming `password`; an administrator never supplies a password | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); Replaces the weak-password check |
| ACC-129 | Invited account audit | it_admin | One `user.invited` event with actor, target name and no password or token in before/after | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |

## User page (`/settings/team/users/[id]`, GET /api/v1/admin/users/<id>)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-145 | Allowed actions reflect capabilities and state | it_admin | `assign_roles`, `send_reset_link` and `disable`/`reactivate` appear per capability; a pending invitation adds `resend_invitation`, `edit_invitation` and `cancel_invitation`; a user never gets `disable` on self | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |

## Edit a user's roles (`/settings/team/users/[id]/access`, PATCH /api/v1/admin/users/<id>/access)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-157 | Remove the last access administrator's admin role | it_admin | 409 `last_access_admin`; roles unchanged | `PATCH /api/v1/admin/users/<id>/access` | planned | round 3 final: unreachable by construction. Only the built-in system_admin role holds access.users.disable (custom roles may not hold it: custom_role_permission_forbidden) and it also holds assign_roles, so the acting administrator always counts as the surviving one; the target must be in the actor's own company; self-change answers 422 self_access_change. Legacy admins also keep the root company an administrator; own role removal 422 self_access_change; round 2: see ACC-12; own admin role removal answers 422 self_access_change (observed on an own temporary admin) |
| ACC-168 | Locale message for `self_access_change` and `role_disabled` | it_admin | Arabic message shown | `PATCH /api/v1/admin/users/<id>/access` | planned | #140; fixed in code on `main`: `self_access_change`, `role_disabled` and newer access error codes (`role_name_exists`, `role_state_unchanged`, `user_already_active`, `user_already_disabled`) exist in `apps/web/i18n/locales/ar/access.json` and `apps/web/i18n/locales/en/access.json` (pinned by `apps/web/app/utils/__tests__/accessErrorLocales.test.ts` and `apps/web/app/utils/__tests__/accessErrors.test.ts`); retest on scratch Odoo; previous finding: access.errors in ar/access.json had no key for these codes; the raw code was displayed |

## Account security: reset link, disable, reactivate (`/settings/team/users/[id]/security`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-169 | Open the security page | it_admin | The reset-link button «إرسال رابط إعادة تعيين» and the disable button with the hint «يُبطل الجلسات القائمة.»; no password fields | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-170 | Security page read-only | custom role (access.users.read) | Notice «للقراءة فقط»; no buttons | `page /settings/team/users/[id]/security` `cap access.users.read` | planned | #173; fixed in code on `main`: the security page opens for `access.users.read`, its buttons follow the server's `allowed_actions`, and with none the page shows «للقراءة فقط» and no button (`apps/web/app/components/access/users/UserSecurityForm.vue`); retest as the read-only custom role; previous finding: users.read-only account opens /settings/team/users/<id>/security: shows the generic forbidden text «ليس لديك صلاحية لعرض هذه الصفحة»; expected the read-only notice «للقراءة فقط» with no buttons (same root cause as #173 / users.read detail 403); #173 |
| ACC-172 | Send a reset link with inline confirmation | it_admin | First click asks inline «تأكيد»; confirm sends the mail; success alert «أرسلنا رابط إعادة التعيين إلى بريد المستخدم» | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); Mocked in `apps/web/e2e/tasmim6-settings-user-forms.spec.ts` up to the confirmation |
| ACC-173 | Reset link effect | it_admin | Using the link sets the new password; the old password and open sessions stop working; log `user.password_reset` with `sessions_revoked` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-174 | One reset mail reaches the user | it_admin | Exactly one mail with the link goes to the user; no other security mail | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); Replaces the no-mail check of the old administrator reset |
| ACC-175 | Short password on the reset page | anonymous | 422 `weak_password` under 12 characters after trim | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-176 | Reset link without the capability | staff1 | 403 `forbidden` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-177 | Reset link for the vendor support user | it_admin | 403 `protected_user` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-178 | Reset link with a stale version | it_admin | 409 `conflict` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-179 | Reset link for a user of another company | it_admin | 404 `not_found` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-180 | Reset link to own account | it_admin | Allowed by the code; own session outcome to be confirmed | `POST /api/v1/admin/users/<id>/reset-link` | decision | private security advisory GHSA-9xq5-v9r4-xfxc; no `self_access_change` guard on reset; owner to confirm |
| ACC-183 | Disable the last access administrator | it_admin | 409 `last_access_admin` | `POST /api/v1/admin/users/<id>/disable` | planned | round 3 final: unreachable by construction. Only the built-in system_admin role holds access.users.disable (custom roles may not hold it: custom_role_permission_forbidden) and it also holds assign_roles, so the acting administrator always counts as the surviving one; the target must be in the actor's own company; self-change answers 422 self_access_change. Legacy admins also keep the root company an administrator; self-disable 422 self_access_change; round 2: see ACC-12 (self-disable answers self_access_change); see ACC-12 |
| ACC-188 | Disable an already-disabled user | it_admin | 409 `user_already_disabled` without writing a duplicate `user.disabled` event; the page hides the button | `POST /api/v1/admin/users/<id>/disable` | planned | #159; fixed in code on `main`: `_liwan_disable_user` returns 409 `user_already_disabled` without writing a second `user.disabled` event (pinned by `test_disabling_or_reactivating_twice_is_refused_without_an_event` in `odoo-addons/liwan_api/tests/test_access_fixes.py`); retest on scratch Odoo; previous finding: no inactive guard in _liwan_disable_user |
| ACC-189 | Reactivate a stopped user | it_admin | No password asked; a user who never accepted gets a new invitation, any other a reset link; roles are unchanged; log `user.reactivated` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-190 | Reactivate with a password key | it_admin | 422 `invalid` naming `password` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); Replaces the weak-password check |
| ACC-194 | Reactivate an already-active user | it_admin | 409 `user_already_active` without sending a link or writing a `user.reactivated` event (and reactivate never accepts a password); the page hides the button | `POST /api/v1/admin/users/<id>/reactivate` | planned | private security advisory GHSA-9xq5-v9r4-xfxc; fixed in code on `main`: `_liwan_reactivate_user` checks `if user.active:` and returns 409 `user_already_active` without writing `user.reactivated`, and reactivation sends a link instead of taking a password (pinned by `test_disabling_or_reactivating_twice_is_refused_without_an_event` in `odoo-addons/liwan_api/tests/test_access_fixes.py`); retest on scratch Odoo; previous finding: access_service.py `_liwan_reactivate_user` had no inactive check; the UI hides the button |

## Roles list (`/settings/team/roles`, GET /api/v1/admin/roles)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Role page and role forms (`/roles/[id]`, `/roles/new`, `/roles/[id]/edit`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-212 | Open a built-in role | it_admin | Read-only permission list grouped by domain; status/type tags; primary action «نسخ»; no edit, disable or delete | `page /settings/team/roles/[id]` `GET /api/v1/admin/roles/<id>` | planned | #176; fixed in code on `main`: `apps/web/app/pages/settings/team/roles/[roleId]/index.vue` shows «نسخ» as the primary action on a read-only built-in role when `access.roles.manage` is held (pinned by `apps/web/app/pages/__tests__/accessSettingsFixes.test.ts`); retest on scratch Odoo; previous finding: built-in role page (system_admin) was read-only with notice, but had no «نسخ» primary action anywhere (only back + tabs); clone existed only as the list row action |
| ACC-231 | Duplicate role name | it_admin | 409 `role_name_exists` on `name`; custom role names are unique per company | `POST /api/v1/admin/roles` | planned | #159; fixed in code on `main`: custom role names are unique per company and duplicates answer 409 `role_name_exists` on `name` (pinned by `test_a_custom_role_name_is_unique_in_the_company` in `odoo-addons/liwan_api/tests/test_access_fixes.py`); retest on scratch Odoo; previous finding: two custom roles could share one name |

## Permission catalog (GET /api/v1/admin/permissions)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Access log (`/settings/team/access-log`, GET /api/v1/admin/access-log)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-288 | Events never contain secrets | it_admin | After invite and reset, no event holds a password, token or hash in before/after | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-290 | Company profile, branding and maintenance changes are not in the log | it_admin | Expected: an event for each change, or a documented choice that they are not access events | `page /settings/team/access-log` | decision | #159; partially fixed in code on `main`: company profile (`company.profile_changed`) and branding (`company.branding_changed`) writes are now logged in `liwan.access.audit` (pinned by `test_company_profile_and_branding_changes_are_logged` in `odoo-addons/liwan_api/tests/test_access_fixes.py`); only maintenance writes in `odoo-addons/liwan_api/controllers/maintenance.py` remain unlogged — owner to confirm whether maintenance writes belong in the access log |

## Branch access policy (`/settings/team/branches`, `/api/v1/admin/access/branches`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-294 | Mode isolated | it_admin | Requests are limited to the current company; branch memberships grant nothing; branch data is absent from lists | `PATCH /api/v1/admin/access/branches` | planned | round 3 final: needs the mode switched to isolated (shared company-wide policy, forbidden while other agents run); not run; round 2: not runnable: branch membership cannot be granted (it_admin and created users belong to no branch; branch users hold only their own branch; no UI/API adds a membership); policy writes are shared state; needs a branch (child) company; none exists on the stack and no UI/API creates one; see ACC-19 |
| ACC-296 | Mode inherited | it_admin | Branches marked «السماح بالوراثة في هذا الفرع» give the user the capabilities of the chosen built-in roles held in the root company | `PATCH /api/v1/admin/access/branches` | planned | round 3 final: needs the mode switched to inherited and saved (shared policy); the inherited UI (per-branch «السماح بالوراثة في هذا الفرع» + 11 built-in role checkboxes) was opened without saving; not run; round 2: not runnable: branch membership cannot be granted (it_admin and created users belong to no branch; branch users hold only their own branch; no UI/API adds a membership); policy writes are shared state; needs a branch (child) company; none exists on the stack and no UI/API creates one |
| ACC-304 | No branches | it_admin | «لا توجد فروع ضمن نطاق إدارتك.» | `page /settings/team/branches` | planned | #176; fixed in code on `main`: `apps/web/app/components/access/branches/BranchPolicyCard.vue` renders `SharedEmptyState` with «لا توجد فروع ضمن نطاق إدارتك.» in `delegated` and `isolated` modes as well as `inherited` without duplication (pinned by `apps/web/app/components/access/branches/__tests__/BranchPolicyCard.test.ts`); retest on scratch Odoo; previous finding: branch policy page with no child companies showed only the policy select and save; the text «لا توجد فروع ضمن نطاق إدارتك.» was not shown |
| ACC-308 | Branch creation from the customer UI | it_admin | In `non_saas`, administrator with `settings.company.manage` creates a branch at `/settings/team/branches/new` (`POST /api/v1/admin/branches`); in SaaS, `/settings/team/branches` links to the request panel on the topic branches (`/subscription/requests/new?topic=branches`) and the sales team adds the branch | `page /settings/team/branches/new` `POST /api/v1/admin/branches` `page /subscription/requests/new` | planned | #155; fixed in code on `main`: `non_saas` branch creation is implemented at `apps/web/app/pages/settings/team/branches/new.vue` backed by `POST /api/v1/admin/branches` (`odoo-addons/liwan_api/controllers/access_branches.py`, pinned by `apps/web/app/components/access/branches/__tests__/BranchFormsAndRoutes.test.ts`), and SaaS links from `/settings/team/branches` to the request panel on the topic branches; retest on scratch Odoo; previous finding: no page or route created a branch |
| ACC-490 | Inheritance rule that would give the acting administrator a capability they lack in their own branch | created admin (system_admin and a second role at the root, member of a branch) | Refused: 403 `self_grant_restricted` on `assignments`, `details.roles` and `details.permissions` sorted and `details.branch` as `{id, name}` of the first refused branch; the policy card keeps the draft and its failure alert shows the localized refusal naming the refused branch (Arabic or English, taken from `details.branch.name`, never the server's Arabic message); the mode, the branch rules, the version and the access log are unchanged. The central preset is refused the same way on the preset card, for every branch when one branch is refused, and its alert shows the same localized refusal | `page /settings/team/branches` `PATCH /api/v1/admin/access/branches` `PATCH /api/v1/admin/access/branches/preset` | planned | implemented in `liwan_core`, covered by `liwan_api/tests/test_branch_access.py` and `liwan_core/tests/test_branch_access.py`; the localized alert on the policy card and the preset card is implemented in `apps/web` and pinned by `apps/web/app/components/access/branches/__tests__/BranchCards.test.ts`; not yet run in the UI. Setup: self-grant policy restricted (the default), and an administrator who holds a role beyond system administrator and employee at the root and is a member of a branch (no seeded persona has both: for example invite an account with system_admin and a second role, and once it has accepted, add it to the branch with no role). Not refused: a role the administrator does not hold at the root, a key they already hold in the branch, the self-grant policy set to allowed. Branch policy writes are shared state: exclusive phase, restore after |
| ACC-491 | «أشد من السياسة العامة» switched off by a manager who would regain that application's capabilities in a branch | hr_manager (member of the branch) | Refused: 403 `self_grant_restricted` on `assignments` with the refused branch in `details.branch`; the saved scope stays on, the version and the access log are unchanged, and the card keeps the draft and shows the localized refusal naming the refused branch. A holder of the same capability who gains nothing (for example a second account that is not a member of the branch) switches it off; switching a scope on is never refused by the self-grant guard. A holder of the capability only in a branch, working in the parent company, is refused before anything is written: 403 `forbidden` with no `enabled` in the body, and the saved scope, the version and the access log stay unchanged; the read of the switch is refused the same way | `PATCH /api/v1/hr/branch-strictness` `PATCH /api/v1/hr/payroll/branch-strictness` `PATCH /api/v1/finance/branch-strictness` `page /settings/apps/hr` `page /settings/apps/finance` | planned | implemented in `liwan_core`, covered by `liwan_hr/tests/test_branch_strictness.py` and `liwan_finance/tests/test_branch_strictness.py`; the localized alert is implemented in `apps/web` and pinned by `apps/web/app/components/access/branches/__tests__/BranchCards.test.ts`; not yet run in the UI. Each switch keeps its application's capability (`hr.employees.manage`, `hr.payroll.config`, `finance.setup.manage`) and each read keeps its own read key (`finance.setup.read`, `hr.employees.manage` for the HR scope, `hr.payroll.read`), and the service requires it in the company whose policy it is, so a grant held only in a branch is refused on the read and on the writes (the direct-writer case is in `liwan_hr/tests/test_branch_strictness.py`); the payroll and Finance switches follow the same rule. Setup: hr_manager added to the branch with no role, branch policy inherited with the HR role selected for that branch and the HR scope switched on (shared state: exclusive phase, restore after) |
| ACC-492 | A second administrator enables the inheritance the first was refused | it_admin | Saved: the branch inherits the role and the first administrator now holds it in the branch; the policy version moves and the access log has `branch.policy_changed` | `page /settings/team/branches` `PATCH /api/v1/admin/access/branches` | planned | the acting administrator must gain nothing from the change: not a member of the branch, or holding none of the inherited roles at the root (covered by `liwan_core/tests/test_branch_access.py`; not yet run in the UI). Same setup as ACC-490, run after its refusal; exclusive phase, restore after |
| ACC-493 | An administrator adds their own account to a branch whose policy would give them a capability they lack there | created admin (system_admin and a second role at the root; not a member of the branch) | Refused: 403 `self_grant_restricted` on `assignments`, `details.roles` and `details.permissions` sorted and `details.branch` as `{id, name}` of the branch; the member-add form shows its error alert with the localized refusal naming the branch (Arabic or English, taken from `details.branch.name`, never the server's Arabic message); the account is still not a member of the branch and holds no role there, and the access log and the policy version are unchanged | `page /settings/team/members/new` `POST /api/v1/admin/memberships` | planned | implemented in `liwan_core`, covered by `liwan_hr/tests/test_membership_self_grant.py` (the whole change is compared inside the savepoint, so the gain from the branch policy is refused with no submitted role) and by `liwan_api/tests/test_company_membership.py` (a submitted role refused with `details.branch`); the form maps the refusal through `membershipErrorMessage` and is pinned in `apps/web/app/components/access/__tests__/memberAddForm.test.ts` for both cases, the localized text naming `details.branch` and never the server's message, and the nameless text without it; not yet run in the UI. Setup: self-grant policy restricted (the default) and branch policy inherited with a built-in role selected for the branch that the administrator holds at the root beyond system administrator and employee (shared state: exclusive phase, restore after); no seeded persona has both roles, so invite an account with system_admin and a second role, let it accept, and leave it out of the branch: it adds itself. The form requires a role, so choose system administrator and employee there. Not refused: adding another account, an isolated or delegated branch, a rule for a role the administrator does not hold at the root, a strict scope that filters the gain, the self-grant policy set to allowed |
| ACC-494 | An administrator adds their own account to an isolated branch with the administrator and employee roles | it_admin | Saved: 201; the account is a member of the branch with exactly the administrator and employee roles, the access log has `user.membership_added`, and nothing is inherited in the branch | `page /settings/team/members/new` `POST /api/v1/admin/memberships` | planned | implemented in `liwan_core`, covered by `liwan_hr/tests/test_membership_self_grant.py` (an isolated and a delegated branch, a rule for a role the caller does not hold at the root, a strict scope that filters the gain, another account, the self-grant policy set to allowed and a superuser environment) and by the self-add with the administrator and employee roles in `liwan_api/tests/test_company_membership.py`; not yet run in the UI. Setup: branch policy isolated, with a rule stored for the branch or with a rule for a role it_admin does not hold (shared state: exclusive phase, restore after); it_admin holds no role beyond the two baseline roles, so the self-add gives it nothing new |

## User branch delegation (`/settings/team/users/[id]/branches`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Employee accounts (`liwan_hr`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-331 | Invite an employee | it_admin | 201 with the user payload; the user is linked to the employee file and uses the employee's contact; the invitation goes to the login; log `user.invited` then `user.employee_linked` | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-340 | Password key, bad assignments, extra field | it_admin | 422 `invalid` (a `password` key is unknown) / `invalid` / `unsupported_scope` as for user creation | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-346 | Archive the employee of the last access administrator | hr_manager | Refused 409 `last_access_admin` |  | planned | round 3 final: needs a user that is the last access administrator, unreachable (see ACC-12), and archiving an employee also needs a confirmed end-of-service settlement; round 2: see ACC-12 (legacy admins keep the company an administrator); not run: archiving an employee first needs a confirmed end-of-service settlement (payroll flow); not built in this run |
| ACC-347 | Archive an employee whose account is already disabled | hr_manager | Archive succeeds without writing a duplicate `employee.archived_access_disabled` event |  | planned | #159; fixed in code on `main`: `_liwan_disable_employee_account` in `odoo-addons/liwan_hr/models/employee_account_service.py` returns early when `not user.active` without writing a duplicate audit event; retest on scratch Odoo; previous finding: _liwan_disable_employee_account had no inactive guard |
| ACC-349 | Candidates expose HR data under account-grant rights | it_admin | Names, departments and work emails are returned to a holder of `access.users.grant` without `hr.employees.read` | `GET /api/v1/admin/employee-accounts/candidates` | decision | private security advisory GHSA-9xq5-v9r4-xfxc; raw SQL below the HR ACLs by design; owner to confirm |

## Company profile (`/settings/company`, `/api/v1/admin/company`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-384 | Company profile edits are for the session company only | it_admin | A branch session edits the branch's own profile; a payload `company_id` is rejected as not writable | `PATCH /api/v1/admin/company` | planned | #176; fixed in code on `main`: `PATCH /api/v1/admin/company` edits the session company only, and an unknown key such as `company_id` is 422 `invalid` on that field (`parse_company_profile_vals` in `odoo-addons/liwan_api/serializers/company_profile.py`); retest in a branch session; previous finding: PATCH /admin/company {company_id:2} answers 404 not_found «Record does not exist», not 422 «field is not writable» |

## Branding (`هوية` card, `/api/v1/admin/branding`, public `/api/v1/branding`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-388 | Pick a preset | it_admin | Colour field fills and the form becomes dirty | re-run needed date kept in notes | planned | re-run needed 2026-10-30 (default colour changed); preset «أزرق»: field #5b3f8c -> #0055ff; save button disabled=false |
| ACC-389 | Reset to default | it_admin | «إعادة اللون الافتراضي» sets the default lavender; saved only on submit | re-run needed date kept in notes | planned | re-run needed 2026-10-30 (default colour changed); reset to default -> field #5b3f8c; saved value still #5b3f8c (not saved until submit) |
| ACC-390 | Cancel changes | it_admin | Colour returns to the saved value | re-run needed date kept in notes | planned | re-run needed 2026-10-30 (default colour changed); cancel -> field #5b3f8c, saved #5b3f8c |
| ACC-400 | Public branding default colour | every persona | A tenant without a saved colour returns `#5b3f8c` | re-run needed date kept in notes | planned | re-run needed 2026-10-30 (default colour changed); public branding default colour is #5b3f8c (checked after restoring) |
| ACC-402 | Public branding when the tenant has no profile | every persona | A clean not-found answer is expected, not a server error | `GET /api/v1/branding` | planned | round 3 final: needs the tenant profile record deleted, which breaks the whole shared stack and cannot be restored safely; exclusive phase: not run: needs the tenant profile record deleted, which would break the whole shared stack (no safe way to restore it); round 2: not runnable: needs data or state that cannot be built without changing seeded personas, a feature switch or a control-plane notice; route has no api_handler; raises MissingError |

## Maintenance windows (`/settings/system#maintenance`, `/api/v1/admin/maintenance`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-420 | Book with the preference but none saved | it_admin | 422 «Save a preferred maintenance window first.» | `POST /api/v1/admin/maintenance/bookings` | planned | round 3 final: needs a tenant without a saved preference; the preference cannot be deleted (no API, and the DB refuses because maintenance events reference it; removing the history would destroy audit evidence); not run: no published maintenance release notices on the stack (they come from the control plane) |

## Commercial stub routes (`/api/commercial/v1/*`)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Capability matrix (each key allowed and refused)

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |

## Notifications and audit entries

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-476 | Affected user is told about access changes | staff1 | When an administrator changes a user's roles or role permissions, the affected active user receives an `access_changed` bell notification |  | planned | #159; fixed in code on `main`: `odoo-addons/liwan_notify/models/user_access_notification.py` delivers an `access_changed` bell notification via `_liwan_deliver` on role/permission changes; retest on scratch Odoo; previous finding: no `_liwan_deliver` call in the access flows |
| ACC-477 | Audit catalog: user.invited | it_admin | Written once on invite and employee invite, target user, `after.active` true | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |

## Account invitations (`/join`, `/forgot-password`, `/reset-password`, `/account/mobile`)

An administrator never types a password. The invited user chooses it from an emailed link; the mobile number is required before any other route answers (`403 mobile_required`). Mocked journeys: `apps/web/e2e/account-invitations.spec.ts`.

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| ACC-484 | Accept an invitation | invited user | The link opens `/join`; mobile and a password of 12+ characters are saved; the user is signed in and lands on the home page | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); The page sends no referrer and is never cached |
| ACC-485 | Expired or reused invitation link | invited user | The page says the link no longer works and points to the administrator | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-486 | Resend, change the email of and cancel an invitation | it_admin | Resend mails a fresh link and kills the old one; changing the email mails the new address; cancel archives the account and frees the seat | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-487 | Forgot password | any user | The answer is the same for a known and an unknown address; a known one gets a mail with a link | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-488 | Choose a new password from the link | any user | A password of 12+ characters ends the other sessions; the link works once | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); |
| ACC-489 | Account without a mobile number | existing user | Every route but `/me`, `/me/mobile` and `/me/password` answers 403 `mobile_required` and the UI opens `/account/mobile`; saving a number unlocks the app | re-run needed date kept in notes | planned | re-run needed 2026-11-06 (account invitations); A number another active user holds answers 409 `mobile_taken` |
