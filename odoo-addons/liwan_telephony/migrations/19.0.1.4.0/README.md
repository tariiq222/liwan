# 19.0.1.4.0

Additive schema fields only: `auth_username`, `state` (required, default `untested`), `state_detail`, `last_tested_at`, and `is_default_outbound` (default `False`) on `liwan.telephony.line`, and `extension_id` (nullable `Many2one` to `liwan.telephony.extension`, `ondelete='set null'`) on `liwan.telephony.line.number`. Each column is created with its clean default on upgrade, so existing rows need no data migration.
