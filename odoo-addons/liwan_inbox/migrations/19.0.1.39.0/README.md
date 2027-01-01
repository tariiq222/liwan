# 19.0.1.39.0

New table `liwan.inbox.tiktok.pause`: the automatic messages of a TikTok account (welcome, suggested questions, chat prompts) that are being stopped, are stopped or are being restored with the `inbox.tiktok` module. The new cron `ir_cron_inbox_tiktok_pauses` fills it: on a tenant whose module is already off, its first run stops what TikTok still sends. It starts empty, so no existing record changes.
