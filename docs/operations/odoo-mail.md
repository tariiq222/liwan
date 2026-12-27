# Odoo outgoing mail (shared overlay)

In the shared deployment (`deploy/stack/compose.yml`) every network Odoo sits on is internal, and the HTTP
proxy `odoo-egress` carries only HTTPS. SMTP is not HTTP, so the mail Odoo itself sends leaves through its own route:
the `odoo-mail` service. This page states what the files do. It is not a release or deployment approval, and no mail
has been sent through it yet (the protocol tests in `deploy/test_odoo_mail.py` ran, and Odoo mail was sent to the relay once on a scratch database, see below).

## What Odoo sends

All of it goes through `ir.mail_server.send_email`, so one server-wide SMTP setting covers every tenant database.

| Mail | Code | At launch |
| --- | --- | --- |
| Sign-in code by email | `liwan_core/models/sms_gateway.py` (`_liwan_send`) -> `account_mail.py:175` (`_liwan_send_code`) | Yes. The only other channel is SMS, and a user without a verified phone gets email |
| Invitation and password-reset links | `liwan_core/models/access_service.py:855` (`_liwan_send_link`) -> `account_mail.py:39` (`_invite`) | Yes |
| Storage warnings at 80% and 95% | `liwan_notify/models/storage_limit_notification.py:124` -> `notify_mail.py:21` | Yes |
| Final payslip | `liwan_hr/models/hr_payslip.py:244` (`mail.mail`, queued by Odoo's mail cron) | Yes. Payroll is a section of the HR application `liwan_hr` (owner decision 2026-10-19, see `AGENTS.md`) |

The control plane sends its own mail (administrator invitation, owner alerts) through its own SMTP adapter and does not
use this route. `liwan_core/models/outbound_mail.py` reads the sender from `mail.default.from` or, when that is unset,
the server-wide `email_from`. Nothing in the repository sets `mail.default.from` for a tenant, so the server-wide value
below is the sender of every tenant.

## How it works

- `odoo-mail` is built from `deploy/odoo-mail` (standard-library Python on the same pinned base image as `odoo-egress`).
  It is not a mail server: no local delivery, no queue on disk, one upstream.
- Network layout: `odoo` and `odoo-mail` share the internal network `odoo_mail`; `odoo-mail` is also on `edge`, the only
  routed network it has, to reach the upstream. It binds only addresses that are not on the interface holding the default
  route, so nothing on `edge` can connect to it. Odoo gains no routed network.
- Odoo is pointed at it with three environment variables in the overlay: `ODOO_SMTP_SERVER=odoo-mail`,
  `ODOO_SMTP_PORT=2525`, `ODOO_EMAIL_FROM=${ODOO_MAIL_SENDER}`. Odoo 19 reads every server option from `ODOO_<NAME>`
  (`odoo/tools/config.py`), and the environment wins over the config file, so the secret config file
  (`LIWAN_SHARED_ODOO_CONFIG`) needs no mail lines and the shared startup validator is unaffected. No `ir.mail_server`
  record exists, so Odoo uses these options. Odoo to relay is plain SMTP without credentials on an internal network
  that holds only the two of them.
- The relay answers the client only after the upstream answered. A refused or unreachable upstream is a failed send in
  Odoo, so an account link is marked `failed`, not lost. There is no retry queue: that is Odoo's concern.
- The upstream leg requires STARTTLS and verifies the certificate and host name. A server without STARTTLS is refused
  (454); there is no plaintext fallback. Authentication is optional and used only over that TLS session.
- Sender policy: the envelope sender, the single `From` header and any `Sender`, `Resent-From`, `Resent-Sender` or
  `Return-Path` header must name ONE same address (an empty `Return-Path` is allowed). That address is accepted when it
  is `ODOO_MAIL_SENDER`, or when its domain is not reserved and not a subdomain of a reserved domain. The domain of
  `ODOO_MAIL_SENDER` is always reserved, so only the platform address sends as `liwanos.com`, and `x@mail.liwanos.com`
  is refused. A refused envelope sender is answered 553, a mismatching header 554, and nothing is sent. The relay
  rejects instead of rewriting, so a message is never delivered under an identity its author did not pick.
  Addresses are compared lower-case. A domain must be lower-case ASCII labels with at least one dot (no IDN forms).
  **The display name is not checked**: a tenant-controlled name such as `"Acme Billing" <no-reply@liwanos.com>`
  passes, so a name that impersonates someone is possible wherever the sending code lets a tenant choose it.
  The relay has no database and cannot know which tenant owns a domain. The provider refuses a domain that is not
  verified in the tenancy, and Odoo checks the tenant's own verified domain on every send.
- Strict text. The data must be CRLF lines ending with `CRLF.CRLF`. A bare CR, a bare LF, a NUL byte or any other
  terminator refuses the message (554) and closes the connection (SMTP smuggling). The header block is parsed by hand:
  every line is `Name: value` with a token name and no space before the colon, or a continuation; one `From` with one
  address; no list, group or comment. Dot-stuffing is removed once on receipt and added once by the upstream client.
- All or nothing. The relay opens the upstream transaction itself and sends `RCPT` for every recipient before `DATA`.
  If the upstream refuses or defers any of them it resets the transaction and answers 451 (all deferrals) or 554, and
  nobody receives the message.
- Limits: 10 MB per message, 50 recipients, 8 handler threads (a ninth connection is answered 421 and closed), 60 s idle
  per read, 120 s for a DATA phase, 600 s per connection (applied to every recv, so a client sending one byte at a time is cut
  too), 10 s per upstream operation and 40 s in total for one delivery (the TLS handshake included). An upstream reply is
  capped at 50 lines and 16 KB. The container has `mem_limit: 384m`; a message is held in one buffer, not one object per line.
  Odoo's SMTP client gives up after 60 s without an answer (`SMTP_TIMEOUT`, `odoo/addons/base/models/ir_mail_server.py`),
  so the relay always answers first. If the 40 s were ever raised above that, Odoo would report a failure for a message
  the upstream may still deliver, and a resend would then arrive twice.
- Binding. It listens on every non-loopback address except the one on the interface that holds the default route. With no
  default route it refuses to start (and the healthcheck fails), so it can never listen on the routed network.
- Hardening is the same as `odoo-egress` (unprivileged numeric user `10002:10002`, `cap_drop: [ALL]`,
  `no-new-privileges`, read-only root, `/tmp` tmpfs). The differences: the user is numeric because the image has no
  account entry for it, and a mail daemon such as Postfix was not used because its master process must start as root and
  write a spool, which this hardening forbids. The relay needs neither.

## What real Odoo mail looks like (checked)

Checked on a scratch database with `mail` and `liwan_core` installed, Odoo's server options `smtp_server`, `smtp_port`
and `email_from` set from the environment as in the overlay, and the real relay on loopback with a recording upstream
(Odoo 19 source at the pinned checkout; throwaway scripts, database dropped afterwards).

| Message | Envelope sender | `From` | `Return-Path` | Relay |
| --- | --- | --- | --- | --- |
| Sign-in code (`liwan.outbound.mail`) | platform address | platform address | none | accepted |
| Storage warning, invitation, reset (same composer) | platform address | platform address | none | accepted |
| Stock `mail.mail` with `email_from` = platform address | platform address | platform address | empty header | accepted |
| Stock `mail.mail` with the author's own address | platform address | the author's address | empty header | **refused 554** |
| Stock `mail.mail` with a bounce `Return-Path` (VERP, a mail alias domain) | the bounce address | platform address | bounce address | **refused 553** |

Odoo sets the envelope sender from `Return-Path` or else `email_from`, but it leaves the `From` header as the message
has it. So Liwan's own mail passes, and stock mail written by other code does not unless it carries the platform
address in `From`. The final payslip mail is Liwan's own: `odoo-addons/liwan_hr/models/hr_payslip.py:244` queues it
through `liwan.mail.send`, which sets `email_from` to the sender decided on the server, never taken from the caller
(`odoo-addons/liwan_notify/models/mail_send.py:114`: the tenant's verified domain where one is configured, else the
operator's sender described above), and queues nothing when no sender is configured. When the tenant's domain may not
send, the refusal is logged and the run approval completes without the payslip mail. No bounce alias domain is
configured for any tenant, so the third refusal does not arise today; configuring one would need the relay's sender
rule to change deliberately.

## Operator values

Set in `deploy/.env` (read like `DB_PASSWORD`; never in git or in the image). Unset values start the relay in
refuse-everything mode (554 `the mail relay is not configured`), never as an open relay.

| Variable | Meaning |
| --- | --- |
| `ODOO_MAIL_SENDER` | The one platform address, for example `no-reply@liwanos.com`. It must be an approved sender at the provider |
| `ODOO_MAIL_UPSTREAM_HOST` | The send-only provider's SMTP host (OCI Email Delivery in Jeddah) |
| `ODOO_MAIL_RESERVED_DOMAINS` | Comma-separated lower-case domains no tenant may send from, with their subdomains. Optional; the domain of `ODOO_MAIL_SENDER` is always reserved. A malformed value stops the relay at start |
| `ODOO_MAIL_UPSTREAM_PORT` | Default `587` (STARTTLS) |
| `ODOO_MAIL_UPSTREAM_USER`, `ODOO_MAIL_UPSTREAM_PASSWORD` | The provider's SMTP credentials; both or neither |

### Tenant mail domains (OCI API key)

A tenant sends from its own domain only after the domain is verified at OCI and in Odoo: `liwan_notify` creates the
email domain, DKIM, return path and log through OCI, shows the DNS records, and on verification writes the
per-database `mail.default.from_filter`. Odoo reaches OCI through `odoo-egress` (the two hosts in
`docs/operations/odoo-egress.md`). The calls are signed with one operator API key, passed to the Odoo service
from `deploy/.env`:

| Variable | Meaning |
| --- | --- |
| `LIWAN_OCI_EMAIL_REGION` | Default `me-jeddah-1` |
| `LIWAN_OCI_EMAIL_COMPARTMENT_ID` | Compartment that holds the email domains |
| `LIWAN_OCI_TENANCY_ID`, `LIWAN_OCI_USER_ID`, `LIWAN_OCI_KEY_FINGERPRINT` | Identity of the API key |
| `LIWAN_OCI_PRIVATE_KEY` | The API private key as PEM text |
| `LIWAN_OCI_LOG_GROUP_ID` | Log group that holds the per-domain email delivery logs |
| `LIWAN_OCI_EMAIL_SPF_INCLUDE` | The SPF include value shown to tenants. Operator-set: the Jeddah value is not verified yet |

All empty (the default) means the provider is not configured. The key is an operator secret: never stored in a tenant
database, never in git or the image, never logged. Its IAM user is limited by policy to email-family resources in the
one compartment. It rotates like the relay credential: create the new key, update `deploy/.env`, recreate `odoo`, then
delete the old key. Trade-off: every tenant's Odoo database is served by a process that holds this key.

Also needed outside this repository: SPF and DKIM for the sender's domain at the provider, and an egress rule that lets
the host reach the upstream host on its submission port. After changing a value: `docker compose ... up -d odoo-mail odoo`
(Odoo reads `ODOO_EMAIL_FROM` at start).

## Check

- `PYTHONPATH=deploy python3 -B -m unittest deploy/test_odoo_mail.py` runs the real relay on loopback (protocol, smuggling,
  header parsing, limits, deadlines) and `deliver_upstream` against a local TLS server with a self-signed certificate
  (needs `openssl`), plus static checks of the overlay and the Dockerfile.
- After deployment: `docker compose logs odoo-mail` shows `relaying to <host>:587 as <sender>`. Send a sign-in code to a
  test mailbox and confirm the log line `delivered ... bytes to 1 recipients`. A message with another `From` must be
  answered 553/554 in Odoo's log.
