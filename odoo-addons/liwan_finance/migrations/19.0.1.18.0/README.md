# 19.0.1.18.0 — Multi-currency and FX revaluation (M1)

Schema-only upgrade: adds `liwan_finance_fx_revaluation` and `liwan_finance_fx_revaluation_line` (initially empty), adds `fx_revaluation_method` (`default='open_items'`), `fx_reversal` (`default='next_day'`), and `fx_fence` (`default=0`) on `liwan_finance_settings`, and adds `liwan_fx_revaluation_id`, `liwan_fx_role`, and `liwan_fx_partial_id` on `account.move` and `liwan_fx_line_id` on `account.move.line`. Odoo populates defaults for existing rows on upgrade; no data migration script is required.
