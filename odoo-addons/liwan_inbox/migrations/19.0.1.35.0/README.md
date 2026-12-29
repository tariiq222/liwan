# 19.0.1.35.0

`pre-remove-inbox-templates-feature.py` removes the retired `inbox.templates` key, now part of `inbox.whatsapp`, from the
tenant profile's `features`, `post_trial_features` and `retained_read_features` before the registry validates them.
`post-grant-channel-and-team-modules.py` adds `inbox.tiktok` and `inbox.team` where a list lacks them: on where the database
already uses the module and `inbox.enabled` is on, off otherwise, and retained for reads where `inbox.enabled` is retained and
the module is used.
