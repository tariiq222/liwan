# 19.0.1.28.0

`liwan.login.code.alert` becomes one row per day and purpose: it gains `purpose` (`signin | verify_mobile`) and `level` (`near | reached`), and `UNIQUE(day, purpose)` replaces `UNIQUE(day)`. No data is migrated by hand: an existing row recorded a refused send of the shared ceiling, so it takes the field defaults `signin` and `reached`.
