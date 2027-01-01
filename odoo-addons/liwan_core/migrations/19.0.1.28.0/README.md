# 19.0.1.28.0

`liwan.login.code.alert` becomes one row per day and purpose: it gains `purpose` (`signin | verify_mobile`) and `level` (`near | reached`), and `UNIQUE(day, purpose)` replaces `UNIQUE(day)`. No data is migrated by hand: an existing row recorded a refused send of the shared ceiling, so it takes the field defaults `signin` and `reached`.

The constraint is declared under a new name, `_day_purpose_unique`, instead of redefining `_day_unique`. Odoo owns both through `ir.model.constraint`, so the module upgrade creates `liwan_login_code_alert_day_purpose_unique` and drops `liwan_login_code_alert_day_unique`, which no model declares any more. No manual DDL is needed. Verified by a separate upgrade from `82d1e0ed0` to `11b5f2142`: only `UNIQUE(day, purpose)` remained, the existing row kept `attempts = 7`, and a `verify_mobile` alert for the same day was written.
