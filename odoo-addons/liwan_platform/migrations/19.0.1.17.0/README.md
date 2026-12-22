# Demo workspace fields

Version 19.0.1.17.0 adds the `is_demo` (required, default false) and `demo_expires_at` columns to
`liwan_tenant_profile`, with the two CHECK constraints that tie a demo to a SaaS tenant and an expiry to a demo.
Every existing profile takes `is_demo = false` and an empty expiry, which satisfies both constraints, so no data
migration is needed.
