# 19.0.1.32.0

New table `liwan.inbox.tiktok.unbind`: the shared-relay bindings still to remove after a TikTok channel is deleted, with the count and reason of failed attempts and, once the quick retries are spent, the time of the next daily one. The relay cron (`ir_cron_inbox_tiktok_bind`) clears it. It starts empty, so no existing record changes.
