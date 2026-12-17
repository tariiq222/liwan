# 19.0.1.22.0 — Open cheques in the credit exposure

Schema-only upgrade: adds `credit_open_cheques` (`default='count'`) on `liwan_finance_settings`. Odoo fills the default for existing rows on upgrade, so a company with a credit limit and the cheques section on counts its uncollected customer cheques from then on. No data migration script is required.
