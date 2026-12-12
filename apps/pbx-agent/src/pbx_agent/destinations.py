"""The shape of a call destination ``target``, shared by route requests and business-hours snapshots."""
from __future__ import annotations

import re

EXTENSION_NUMBER = re.compile(r"[0-9]{2,10}")
E164_PATTERN = r"^\+[1-9][0-9]{1,14}$"
# The shape of a destination ``target`` per destination type; ``hangup`` has none.
TARGET_PATTERNS = {
    "extension": EXTENSION_NUMBER,
    "queue": re.compile(r"[1-9][0-9]{0,9}"),
    "announcement": re.compile(r"unavailable|try_later|closed"),
    "external": re.compile(E164_PATTERN),
}
