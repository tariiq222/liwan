"""The one JSON body Odoo's events route receives (design D2, 4.4, 4.5).

Live FreeSWITCH ESL events (``source: "esl"``) and reconciled FreeSWITCH JSON CDRs (``source: "cdr"``)
both build the exact same envelope, preserving Odoo's wire contract: ``event_id`` (added by the queue),
``linkedid`` (FreeSWITCH call UUID) and ``uniqueid`` (FreeSWITCH channel UUID). Numbers travel raw:
E164 normalization belongs to Odoo, which owns contact matching.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

ESL_STATES = {
    "CHANNEL_CREATE": "ringing",
    "CHANNEL_ANSWER": "answered",
    "CHANNEL_HANGUP_COMPLETE": "ended",
}
VALID_DIRECTIONS = frozenset({"in", "out", "internal"})
INTERNAL_EXTENSION_RE = re.compile(r"^[0-9]{2,10}$")
EMERGENCY_NUMBERS = frozenset({"911", "997", "998", "999", "993", "112"})
# Local Saudi domestic, toll-free, unified, and premium/international prefixes that fit 2..10 digits
# and must NEVER be classified as internal extensions on pre-dialplan CHANNEL_CREATE.
OUTBOUND_NUMERIC_PATTERNS = (
    re.compile(r"^05[0-9]{8}$"),
    re.compile(r"^01[1-7][0-9]{7}$"),
    re.compile(r"^9200[0-9]{5}$"),
    re.compile(r"^800[0-9]{7}$"),
    re.compile(r"^0?(?:700|925|900)[0-9]+$"),
    re.compile(r"^00[1-9][0-9]{6,}$"),
)
RECORDING_READY = "ready"


def _is_outbound_numeric(destination: str) -> bool:
    return destination in EMERGENCY_NUMBERS or any(p.fullmatch(destination) for p in OUTBOUND_NUMERIC_PATTERNS)


def _resolve_direction(
    explicit: object,
    context: str,
    *,
    mode_b_line_id: object = None,
    call_direction: str = "",
    destination: str | None = None,
) -> str:
    """Resolve call direction from ``liwan_direction`` first, then mode-b / context / internal ext heuristics."""
    if isinstance(explicit, str):
        cleaned = explicit.strip().lower()
        if cleaned in VALID_DIRECTIONS:
            return cleaned
    if _text(str(mode_b_line_id) if mode_b_line_id is not None else None) is not None and call_direction != "outbound":
        return "in"
    if context == "public":
        return "in"
    if (
        context.startswith("tenant_")
        and destination is not None
        and INTERNAL_EXTENSION_RE.fullmatch(destination)
        and not _is_outbound_numeric(destination)
    ):
        return "internal"
    return "out"


def iso_utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def parse_esl_time(raw: object) -> str | None:
    """Parse FreeSWITCH epoch microseconds/seconds, RFC-2822 GMT date, or ISO-8601 into UTC ISO-8601 ``...Z``."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        if raw <= 0:
            return None
        epoch = raw / 1_000_000.0 if raw > 1_000_000_000_000 else float(raw)
        return iso_utc(epoch)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or text == "0":
        return None
    if text.isdigit():
        value = int(text)
        if value <= 0:
            return None
        epoch = value / 1_000_000.0 if value > 1_000_000_000_000 else float(value)
        return iso_utc(epoch)
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def esl_call_event(event: dict[str, Any], *, database: str, now: float) -> dict | None:
    """The Liwan event for a FreeSWITCH ESL channel event, or ``None`` for non-transition events."""
    event_name = event.get("Event-Name")
    state = ESL_STATES.get(event_name) if isinstance(event_name, str) else None
    if state is None:
        return None
    uniqueid = _text(event.get("Unique-ID"))
    if uniqueid is None:
        return None
    linkedid = _text(event.get("Channel-Call-UUID")) or _text(event.get("Other-Leg-Unique-ID")) or uniqueid
    occurred = (
        parse_esl_time(event.get("Event-Date-Timestamp"))
        or parse_esl_time(event.get("Event-Date-GMT"))
        or iso_utc(now)
    )
    context = (event.get("Caller-Context") or "").strip().lower()
    call_direction = (event.get("Call-Direction") or "").strip().lower()
    dialed_exten = _text(event.get("Caller-Destination-Number"))
    direction = _resolve_direction(
        event.get("variable_liwan_direction"),
        context,
        mode_b_line_id=event.get("variable_liwan_mode_b_line_id"),
        call_direction=call_direction,
        destination=dialed_exten,
    )
    return _envelope(
        database=database,
        occurred_at=occurred,
        source="esl",
        reconciled=False,
        linkedid=linkedid,
        uniqueid=uniqueid,
        channel=_text(event.get("Channel-Name")) or "",
        direction=direction,
        caller_number=_text(event.get("Caller-Caller-ID-Number")),
        connected_number=(
            _text(event.get("Caller-Callee-ID-Number"))
            or _text(event.get("Other-Leg-Caller-ID-Number"))
        ),
        dialed_exten=_text(event.get("Caller-Destination-Number")),
        state=state,
        started_at=occurred if state == "ringing" else None,
        answered_at=occurred if state == "answered" else None,
        ended_at=occurred if state == "ended" else None,
    )


def cdr_call_event(cdr: dict[str, Any], *, database: str, now: float) -> dict | None:
    """One call leg rebuilt from a FreeSWITCH ``mod_json_cdr`` record, sent once when ESL missed it."""
    if not isinstance(cdr, dict):
        return None
    variables = cdr.get("variables")
    if not isinstance(variables, dict):
        return None
    uniqueid = _text(variables.get("uuid"))
    if uniqueid is None:
        return None
    linkedid = _text(variables.get("call_uuid")) or uniqueid

    caller_profile = _cdr_caller_profile(cdr)
    context = (caller_profile.get("context") or "").strip().lower()
    call_direction = (variables.get("direction") or "").strip().lower()
    dialed_exten = _text(caller_profile.get("destination_number")) or _text(variables.get("destination_number"))
    direction = _resolve_direction(
        variables.get("liwan_direction"),
        context,
        mode_b_line_id=variables.get("liwan_mode_b_line_id"),
        call_direction=call_direction,
        destination=dialed_exten,
    )

    started_at = parse_esl_time(variables.get("start_uepoch")) or parse_esl_time(variables.get("start_epoch"))
    answered_at = parse_esl_time(variables.get("answer_uepoch")) or parse_esl_time(variables.get("answer_epoch"))
    ended_at = parse_esl_time(variables.get("end_uepoch")) or parse_esl_time(variables.get("end_epoch"))
    occurred = ended_at or iso_utc(now)

    return _envelope(
        database=database,
        occurred_at=occurred,
        source="cdr",
        reconciled=True,
        linkedid=linkedid,
        uniqueid=uniqueid,
        channel=_text(caller_profile.get("chan_name")) or _text(variables.get("channel_name")) or "",
        direction=direction,
        caller_number=_text(caller_profile.get("caller_id_number")) or _text(variables.get("caller_id_number")),
        connected_number=_text(caller_profile.get("callee_id_number")) or _text(variables.get("callee_id_number")),
        dialed_exten=_text(caller_profile.get("destination_number")) or _text(variables.get("destination_number")),
        state="failed" if ended_at is None else "ended",
        started_at=started_at,
        answered_at=answered_at,
        ended_at=ended_at,
    )


def recording_ready_event(ended: dict, *, now: float) -> dict:
    """The event that says a call's recording is on disk (design 4.4)."""
    return {**ended, "occurred_at": iso_utc(now), "call": {**ended["call"], "recording": RECORDING_READY}}


def _envelope(
    *,
    database: str,
    occurred_at: str,
    source: str,
    reconciled: bool,
    linkedid: str,
    uniqueid: str,
    channel: str,
    direction: str,
    caller_number: str | None,
    connected_number: str | None,
    dialed_exten: str | None,
    state: str,
    started_at: str | None,
    answered_at: str | None,
    ended_at: str | None,
) -> dict:
    return {
        "database": database,
        "occurred_at": occurred_at,
        "source": source,
        "reconciled": reconciled,
        "call": {
            "linkedid": linkedid,
            "uniqueid": uniqueid,
            "channel": channel,
            "direction": direction,
            "caller_number": caller_number,
            "connected_number": connected_number,
            "dialed_exten": dialed_exten,
            "state": state,
            "started_at": started_at,
            "answered_at": answered_at,
            "ended_at": ended_at,
        },
    }


def _text(value: object) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _cdr_caller_profile(cdr: dict[str, Any]) -> dict[str, Any]:
    callflow = cdr.get("callflow")
    if isinstance(callflow, list) and callflow:
        first = callflow[0]
        if isinstance(first, dict) and isinstance(first.get("caller_profile"), dict):
            return first["caller_profile"]
    if isinstance(callflow, dict) and isinstance(callflow.get("caller_profile"), dict):
        return callflow["caller_profile"]
    return {}
