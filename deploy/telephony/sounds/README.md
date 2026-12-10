# Cell sounds

Mounted read-only into FreeSWITCH at `/usr/share/freeswitch/sounds/liwan`. The repository ships no audio. Put licensed
files into the rendered cell's `sounds/` directory, readable by uid `10002` (mode `0644`); re-rendering with `--force`
leaves them in place.

- `call-recorded.wav`: the recording announcement (`LIWAN_TELEPHONY_RECORDING_ANNOUNCE_SOUND`).
- `music/*.wav` (8 kHz mono): queue hold music, streamed as `local_stream://liwan_default`.
- `position/<n>.wav`: the position announcement a waiting caller hears, one file per position (`position/1.wav`,
  `position/2.wav`, ...).
- `try-later.wav`: the "try later" announcement of a queue's no-answer destination.
- `closed.wav`: the "closed" announcement of a queue's no-answer destination.
