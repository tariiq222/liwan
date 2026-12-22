No data to carry forward. The version adds `payment_token.liwan_consent_at`, `payment_transaction.liwan_given_id` and
`liwan_charge_reason`, `payment_provider.moyasar_publishable_key` and two unique constraints (`payment_token`
`(provider_id, provider_ref)` and `payment_transaction.liwan_given_id`), all through the ORM update. No saved card, no
off-session charge and no publishable key existed before this version: the Moyasar provider is new (19.0.1.9.0) and no
other gateway keeps tokens, so there is nothing to fill in and no old row can break a constraint. The new cron is a data
record of the addon.
