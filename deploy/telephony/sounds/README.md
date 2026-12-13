# Cell sounds

Mounted read-only into FreeSWITCH at `/usr/share/freeswitch/sounds/liwan`. The repository ships no audio. Put licensed
files into the rendered cell's `sounds/` directory, readable by uid `10002` (mode `0644`); re-rendering with `--force`
leaves them in place.

- `call-recorded.wav`: the recording announcement (`LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND`).
- `music/*.wav` (8 kHz mono): queue hold music, streamed as `local_stream://liwan_default`.
- `position/<n>.wav`: the position announcement a waiting caller hears, one file per position (`position/1.wav`,
  `position/2.wav`, ...).
- `wait/<n>.wav`, `n=1..60`: an operator-owned licensed pack of complete sentences announcing approximately
  `n` minutes of waiting. Use mono 8 kHz PCM WAVs. No audio pack is shipped and no external speech API is used.
  A missing file skips only that announcement; position playback and normal queue service continue.
- `try-later.wav`: the "try later" announcement of a queue's no-answer destination.
- `closed.wav`: the "closed" announcement of a queue's no-answer destination.

Estimated wait announcements default off per queue. When enabled, the existing position interval schedules one
guarded channel extension; position and wait audio play sequentially when both are enabled. Immediately before
playback the cell checks the caller is still a native Waiting/Trying member, has no agent bridge or callback offer,
and is not a virtual callback member. No prompt is injected into an answered conversation.

The estimate requires at least three human conversations completed in the last 30 minutes. The cell retains at
most 64 samples per queue, 256 measured queues and 4096 active conversations; observations are isolated by tenant
and queue and are cleared on reconnect, restart or tenant purge. Handling starts at the actual agent bridge and
ends at the caller's hangup; cancelled/never-bridged calls do not count. Approximate seconds are
`(mean handling + configured wrap-up) * (callers ahead + busy staff) / reachable staff in service`.
If free staff exceed callers ahead, no estimate is spoken. Minutes round up; subminute estimates, estimates beyond
60 minutes, and rounded announcements exceeding the caller's remaining queue deadline are skipped. Missing or
stale observations and unavailable live staff readings produce no estimate, while position audio can continue.
