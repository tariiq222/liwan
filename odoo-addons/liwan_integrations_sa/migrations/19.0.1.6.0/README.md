# 19.0.1.6.0

No data migration. This version adds the partners of an event (`partner_ids`, a new relation table) and `redacted_at` to
`liwan.integration.event`, both empty on existing rows. Only the application that emitted an event knows whose data its
body carries, so each one links its own stored events in its own version: `liwan_finance` 19.0.1.28.0 and
`liwan_subscriptions` 19.0.1.2.0.
