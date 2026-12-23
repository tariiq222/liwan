No data to carry forward. The version adds the model `liwan.payments.statement` (a customer's statement link; none exists
before it) and the columns `statement_portal` and `statement_cards` of `liwan.payments.settings`, which the ORM fills in the
existing rows with their defaults (on and off).
