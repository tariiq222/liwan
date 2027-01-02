# Demo protection implementation plan

> **For agentic workers** use superpowers:subagent-driven-development. The coordinator integrates independently owned packages.

**Goal** Give the visitor a bounded business sandbox with no administrative credentials or outward commerce.

**Architecture** The demo template supplies a visitor, the lifecycle service rotates only that identity, and the authenticated application enforces the identity policy. The proxy resolves demo hosts from the verified registry. The UI consumes the server profile and permissions.

**Tech Stack** Odoo 19, Python, PostgreSQL, Nuxt, TypeScript and the existing control plane.

**Spec** [Approved protections](../specs/2026-12-29-demo-safety-design.md)

## Global constraints

Demo only. No active tenant or production test data. No live external security probes. No secrets, credentials or challenge values in logs. Never derive privileges from the sidebar, URL or input fields. Preserve the quote and verification paths. Keep paid and self-hosted behavior unchanged.

## Review focus

- Fresh clone, re-entry, extension and deletion must target the same visitor and keep the admin inaccessible.
- Sensitive administration, invitations, key generation, external channels, public sharing and large transfers are refused even for direct requests.
- Normal sample records, legitimate reads, app navigation and a single quote remain possible.
- An expired or stopped session stays closed, and normal workspaces keep their rights.
- Uploads and expensive operations remain bounded across channels. Logging captures refusal categories without payloads.

## Tasks

- [ ] Identity and server. Extend disposable clone and seed tests in deploy/demo and tools/shared_saas_lifecycle. Assert that the visitor is distinct from administrative and support accounts, carries useful application roles and receives the only demo entry device. Apply the contract in seed_demo.py and demo_effect.py. Run the focused suites.
- [ ] Authorization. Add Odoo scratch tests for demo and regular profiles and enforce sensitive capability, request and public-action restrictions in the owning addons. Check data isolation, uploads, read-only and lifecycle behavior.
- [ ] Web. Exercise apps/web/server middleware using verified demo and regular targets, including body and transfer rules. Use existing web navigation and capability checks to remove unavailable actions. Verify useful demo routes, ordinary navigation and translations.
- [ ] Operations. Check budgets, structured auditing, termination and retention controls against the existing control-plane contract. Add focused verification for missing controls. No uncontrolled sending or billing.
- [ ] Coordinator verifies the combined diff, architecture, focused tests, contract fixtures, UI evidence, independent review and sensitive acceptance before push. Run protected CI, verify the release and only then deploy to staging. Capture before/after results and a fresh visitor journey.
