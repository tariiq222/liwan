# 19.0.1.31.0

The keyword constraint `UNIQUE(company_id, kind, normalized)` becomes `UNIQUE(company_id, normalized)`: a word is listed once per company, so it cannot both stop and resume marketing messages. `pre-keyword-one-kind.py` stops the upgrade and names the rows when a word is in both kinds. The new cron `ir_cron_inbox_tiktok_shortcuts` (pushing TikTok suggested questions and chat prompts) is created by the data file; no existing record changes.
