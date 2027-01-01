# 19.0.1.40.0

New field `next_attempt_at` on `liwan.inbox.event`: a failed event waits until this time before its next attempt. The column is nullable, and a failed event without a wait time is due at once, so nothing is carried.
