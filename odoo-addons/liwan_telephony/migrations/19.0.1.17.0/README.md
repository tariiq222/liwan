# 19.0.1.17.0

Adds `liwan.telephony.call.recording_ask_after`, when the retention run may next ask the agent to delete a recording.
Odoo creates the empty column and its index. Empty means now, which is right for every existing call, so no data moves.
