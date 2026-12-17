# 19.0.1.17.0

`liwan.finance.settings` gains `credit_limit_block` (`Boolean`, default `False`), distinguishing `block` from `warn` while reusing Odoo CE's `account_use_credit_limit`, `ir.default` company credit-limit defaults, and `res.partner.credit_limit`. Existing companies keep `credit_limit_block = False` on upgrade (so companies with `account_use_credit_limit` already enabled project cleanly to `warn`), and no data migration code is needed.
