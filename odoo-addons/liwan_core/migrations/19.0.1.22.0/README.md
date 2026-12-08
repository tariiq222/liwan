# 19.0.1.22.0 — a second-step reset ends the user's live sessions

`res.users` gains `liwan_session_version`, one of the inputs of the session token. No data is migrated: the column stays NULL, which the token computation ignores, so the upgrade ends no session; the first second-step reset of a user writes it.
