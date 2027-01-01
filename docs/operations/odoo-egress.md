# Odoo outbound route (shared overlay)

In the shared deployment (`deploy/stack/compose.yml`) every network Odoo sits on is internal, so Odoo has no
route off the host. Its provider calls leave through one allow-listing forward proxy, the `odoo-egress` service. This
page describes the route and how to add a host. It states what the files do; it is not a release or deployment approval.

## How it works

- `odoo-egress` is a second instance of the image that `ai-egress` uses (`deploy/ai-egress`, Squid). It has its own
  allow-list, so the AI service gains none of Odoo's hosts and Odoo gains none of the AI providers' hosts. Odoo never
  joins `ai_internal`.
- Network layout: `odoo` and `odoo-egress` share the internal network `odoo_egress`. `odoo-egress` is also on `edge`,
  the only routed network it has. Nothing else is on `odoo_egress`. `restore-odoo` has no route at all, on purpose:
  it opens restored customer data.
- Odoo's HTTP calls use `requests`, which reads `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` from the environment. The
  overlay sets the first two to `http://odoo-egress:3128` and `NO_PROXY=db,pgbouncer,tiktok-relay,localhost,127.0.0.1`,
  so the TikTok relay (plain HTTP on `relay_odoo`) and the local health probe stay direct. No addon code names the proxy.
- Default deny. A host is reachable by `CONNECT` to port 443 only. `EGRESS_DENY_PRIVATE=yes` also refuses, before any
  allow rule, every destination in a private, loopback, link-local (this covers the cloud metadata address
  169.254.169.254), CGNAT, multicast or reserved range, checked by Squid when it connects. So a listed name that
  resolves into the host's networks is refused too, and Odoo cannot reach another tenant's service, a database or
  the control plane through the proxy.
- The single-customer template (`deploy/stack/compose.yml`) needs nothing: Odoo is on the routed `default` network there.

## Hosts

| Host | Called from |
| --- | --- |
| `api.authentica.sa` | `odoo-addons/liwan_core/models/sms_gateway.py:25` (`AUTHENTICA_ENDPOINT`, sign-in SMS; `AUTHENTICA_BALANCE_ENDPOINT`, balance read before the SMS backup) |
| `verify.twilio.com` | `odoo-addons/liwan_core/models/sms_gateway.py` (optional Saudi SMS backup using the same code) |
| `graph.facebook.com` | `odoo-addons/liwan_inbox/adapters/whatsapp.py:19` (`GRAPH_BASE`); `odoo-addons/liwan_inbox/adapters/meta_catalog.py` calls it through `graph_request` |
| `lookaside.fbsbx.com` | `odoo-addons/liwan_inbox/adapters/whatsapp.py:26` (`MEDIA_HOSTS`, WhatsApp media download) |
| `business-api.tiktok.com` | `odoo-addons/liwan_inbox/adapters/tiktok.py:15` (`API_BASE`, including the OAuth token calls) |
| `.tiktokcdn.com`, `.tiktokcdn-us.com`, `.tiktokv.com` | `odoo-addons/liwan_inbox/adapters/tiktok.py:47` (`MEDIA_DOMAINS`; the media URL is named by TikTok's answer, so these are domain suffixes) |
| `api.twilio.com` | `odoo-addons/liwan_integrations_sa/providers/twilio/client.py:13` (`API_BASE`, the account API of every SMS and voice call) |
| `lookups.twilio.com` | `odoo-addons/liwan_integrations_sa/providers/twilio/lookup.py:11` (`LOOKUP_BASE`, phone-number lookup before a message is sent) |
| `messaging.twilio.com` | `liwan_inbox/adapters/twilio_sender.py` and `liwan_inbox/adapters/twilio.py` for WhatsApp sender verification, profile updates and typing indicators |
| `mms.twiliocdn.com` | `liwan_inbox/adapters/twilio.py` for redirected incoming media. The download sends Twilio credentials only to `api.twilio.com`. |
| `content.twilio.com` | `odoo-addons/liwan_integrations_sa/providers/twilio/messaging.py:12` (`CONTENT_API`, the message templates a send names) |
| `ksa.paymob.com`, `uae.paymob.com`, `accept.paymob.com`, `oman.paymob.com` | stock `payment_paymob/const.py` `API_MAPPING`, one per account country that `liwan_payments` offers (default `SA`) |
| `api.moyasar.com` | `odoo-addons/liwan_payments/models/payment_provider_moyasar.py` (`MOYASAR_API`, invoices and payments of the tenant's own Moyasar account) |
| `gw-fatoora.zatca.gov.sa` | stock `l10n_sa_edi/models/account_journal.py` (`sandbox`, `preprod` simulation and `prod` Fatoora phase 2 gateway, called via `liwan_finance`) |
| `challenges.cloudflare.com` | `odoo-addons/liwan_integrations_sa/providers/turnstile.py` (`SITEVERIFY_URL`, the Turnstile human check of the public lead form and its connection test) |
| `ctrl.email.me-jeddah-1.oci.oraclecloud.com` | `liwan_notify` tenant mail domain verification (OCI Email control API: create the email domain, DKIM and return path, read their status) |
| `logging.me-jeddah-1.oci.oraclecloud.com` | `liwan_notify` tenant mail domain verification (create the per-domain email log, read delivery status with SearchLogs) |
| receiver hosts of tenant outbound event endpoints | `odoo-addons/liwan_integrations_sa/models/webhook_sender.py` (customer-chosen, so none is in the built-in list; see the next section) |

`www.tiktok.com` (`AUTHORIZE_URL`, `odoo-addons/liwan_integrations_sa/providers/tiktok.py:13`) is a browser redirect, not an Odoo call. The code tuple
`MEDIA_DOMAINS` (tiktok.py:47) also contains the bare suffix `tiktok.com`, but the deploy allowlist
(`deploy/stack/compose.yml`, the built-in `ODOO_EGRESS_HOSTS` default) does not include `tiktok.com` or `.tiktok.com`,
so media served from that bare domain is refused by the proxy until the operator adds it to `ODOO_EGRESS_HOSTS`.

## Outbound event endpoints (`liwan_integrations_sa`)

The signed events the integrations service sends go to a receiver URL the customer chooses, so no receiver host is in
the built-in list and the list is not opened to everything. Each receiver host an operator wants to allow (for example
the control plane's event host in the Liwan instance, or a tenant's own receiver) is added to `ODOO_EGRESS_HOSTS` by the
"Add a host" steps below: exact host names only, reachable by `CONNECT` to port 443 only.

- A host that is not on the list, or that resolves into a private range, makes the attempt fail. The delivery log shows
  the error class `connect` (the proxy answers `403` to the `CONNECT`) or `blocked_address`.
- The sender itself refuses a private, loopback, link-local, CGNAT, multicast, reserved or cloud-metadata address before it
  sends anything (error class `blocked_address`), whatever the proxy would do.

## Add a host

1. Confirm in the code that Odoo itself calls the host. AI provider hosts belong to `AI_EGRESS_HOSTS`, not here.
2. Set `ODOO_EGRESS_HOSTS` in `deploy/.env` to the whole list (a value replaces the built-in default in
   `deploy/stack/compose.yml`: copy it, then append). Items are comma-separated, lowercase, with no spaces:
   `host` for one exact name, `.domain` for the domain and all its subdomains. Use `.domain` only when the provider
   serves from many names.
3. Recreate the proxy: `docker compose ... up -d odoo-egress`. A malformed list stops the container at start and
   leaves nothing half applied.
4. Update the table above and the expected list in `tools/test_odoo_egress.py` in the same change.

## Check

- `python3 -B -m unittest tools.test_odoo_egress tools.test_ai_egress` (static; no container is started).
- `LIWAN_AI_EGRESS_IMAGE_TEST=1 python3 -B -m unittest tools.test_ai_egress.SquidParseCase` builds the image and has
  Squid parse the rendered Odoo configuration (needs docker).
- A live check after deployment: from the `odoo` container, `python -c "import requests; print(requests.get('https://api.authentica.sa', timeout=5).status_code)"`
  answers, and the same call to an unlisted host or to `http://169.254.169.254/` fails with a proxy `403`.
  The proxy log (`docker compose logs odoo-egress`) shows one line per request with the decision.
