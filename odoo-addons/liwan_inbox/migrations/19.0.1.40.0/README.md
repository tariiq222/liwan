# 19.0.1.40.0

New field `next_attempt_at` on `liwan.inbox.event`: a failed event waits until this time before its next attempt. The column is nullable, and a failed event without a wait time is due at once, so nothing is carried.

New fields `media_filename`, `media_mimetype`, `media_fetch_attempts` and `media_fetch_next_at` on `liwan.inbox.message`, and the new cron `ir_cron_inbox_fetch_media`: the file of a received message is fetched outside the event and retried while `media_fetch_next_at` is set. `media_id` now also holds the provider's reference to a received file. The columns are nullable or defaulted. A message whose file failed earlier never stored a reference, so it stays as it is and nothing is carried.
