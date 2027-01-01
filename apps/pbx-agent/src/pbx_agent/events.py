"""The one JSON body Odoo's events route receives (design D2, 4.4, 4.5).

The envelope carries ``call``, ``agent`` or ``offer``. Live FreeSWITCH ESL events (``source: "esl"``) and reconciled
FreeSWITCH JSON CDRs (``source: "cdr"``) both build the exact same call envelope, preserving Odoo's wire contract: ``event_id`` (added by the queue),
``linkedid`` (FreeSWITCH call UUID) and ``uniqueid`` (FreeSWITCH channel UUID). Numbers travel raw:
E164 normalization belongs to Odoo, which owns contact matching.

A queue call is one call keyed by the caller's channel UUID. The legs ``mod_callcenter`` offers to agents are not
calls: only the one an agent answers is reported, as the ``answered`` transition of the caller's call.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import unquote

from pbx_agent.routing import ROUTING_CONTINUATION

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
# The dialplan destination of a caller a queue gave up on is this prefix and the queue id: nobody dialed it.
NO_ANSWER_PREFIX = "liwan_noanswer_"
QUEUE_NAME = re.compile(r"q([1-9][0-9]{0,9})@(.+)")
QUEUE_OUTCOMES = frozenset({"answered", "abandoned", "timeout", "overflow", "callback_requested"})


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


def esl_linkedid(event: dict[str, Any]) -> str | None:
    """The call an ESL channel event belongs to; every leg of a queue call answers the caller's channel UUID."""
    variables = _esl_variables(event)
    if _is_agent_leg(variables):
        return _text(variables.get("cc_member_session_uuid"))
    uniqueid = _text(event.get("Unique-ID"))
    if _positive_int(variables.get("liwan_queue_id")) is not None:
        return uniqueid
    return _text(event.get("Channel-Call-UUID")) or _text(event.get("Other-Leg-Unique-ID")) or uniqueid


def esl_call_event(event: dict[str, Any], *, database: str, now: float) -> dict | None:
    """The Liwan event for a FreeSWITCH ESL channel event, or ``None`` for non-transition events."""
    event_name = event.get("Event-Name")
    state = ESL_STATES.get(event_name) if isinstance(event_name, str) else None
    variables = _esl_variables(event)
    auto_answered = variables.get("liwan_auto_answered") == "true"
    if event_name == "CHANNEL_BRIDGE" and auto_answered and _positive_int(variables.get("liwan_queue_id")) is None:
        state = "answered"
    if variables.get("liwan_ivr_parent_uuid") or variables.get("liwan_callback_internal") == "true":
        return None
    if event_name == "CHANNEL_ANSWER" and auto_answered:
        return None
    if state is None:
        return None
    uniqueid = _text(event.get("Unique-ID"))
    if uniqueid is None:
        return None
    linkedid = esl_linkedid(event)
    if linkedid is None:
        return None
    occurred = (
        parse_esl_time(event.get("Event-Date-Timestamp"))
        or parse_esl_time(event.get("Event-Date-GMT"))
        or iso_utc(now)
    )
    if _is_agent_leg(variables):
        if state != "answered":
            return None
        return _agent_answer_event(event, database=database, linkedid=linkedid, uniqueid=uniqueid, occurred=occurred)
    # The queue answers the caller's channel to play hold music; the call is answered when an agent takes it.
    if state == "answered" and _positive_int(variables.get("liwan_queue_id")) is not None:
        return None
    context = (event.get("Caller-Context") or "").strip().lower()
    call_direction = (event.get("Call-Direction") or "").strip().lower()
    dialed_exten = _text(variables.get("liwan_inbound_did")) or _text(event.get("Caller-Destination-Number"))
    direction = _resolve_direction(
        event.get("variable_liwan_direction"),
        context,
        mode_b_line_id=event.get("variable_liwan_mode_b_line_id"),
        call_direction=call_direction,
        destination=dialed_exten,
    )
    payload = _envelope(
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
        dialed_exten=dialed_exten,
        state=state,
        started_at=occurred if state == "ringing" else None,
        answered_at=occurred if state == "answered" else None,
        ended_at=occurred if state == "ended" else None,
        line_id=_positive_int(variables.get("liwan_line_id")),
    )
    ended_epoch = _epoch(variables.get("end_epoch")) or _epoch(occurred) if state == "ended" else None
    _apply_auto_answer_facts(payload["call"], variables, bridge_event=event_name == "CHANNEL_BRIDGE", occurred=occurred)
    _apply_queue_facts(payload["call"], variables, ended_epoch=ended_epoch)
    return payload


def cdr_call_event(cdr: dict[str, Any], *, database: str, now: float) -> dict | None:
    """One call leg rebuilt from a FreeSWITCH ``mod_json_cdr`` record, sent once when ESL missed it."""
    if not isinstance(cdr, dict):
        return None
    variables = cdr.get("variables")
    if not isinstance(variables, dict):
        return None
    uniqueid = _text(variables.get("uuid"))
    if (uniqueid is None or _is_agent_leg(variables) or variables.get("liwan_ivr_parent_uuid")
            or variables.get("liwan_callback_internal") == "true"):
        return None
    queued = _positive_int(variables.get("liwan_queue_id")) is not None
    linkedid = uniqueid if queued else _text(variables.get("call_uuid")) or uniqueid

    caller_profile = _cdr_caller_profile(cdr)
    context = (caller_profile.get("context") or "").strip().lower()
    call_direction = (variables.get("direction") or "").strip().lower()
    dialed_exten = (_text(variables.get("liwan_inbound_did")) or _text(caller_profile.get("destination_number"))
                    or _text(variables.get("destination_number")))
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

    payload = _envelope(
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
        dialed_exten=dialed_exten,
        state="failed" if ended_at is None else "ended",
        started_at=started_at,
        answered_at=answered_at,
        ended_at=ended_at,
        line_id=_positive_int(variables.get("liwan_line_id")),
    )
    _apply_auto_answer_facts(payload["call"], variables)
    _apply_queue_facts(payload["call"], variables, ended_epoch=_epoch(ended_at))
    return payload


def agent_break_event(database: str, extension: str, *, now: float) -> dict:
    """The event that says the phone system put an agent on break after too many missed calls."""
    occurred = iso_utc(now)
    return {
        "database": database,
        "occurred_at": occurred,
        "source": "esl",
        "reconciled": False,
        "agent": {"extension": extension, "status": "break", "auto_reason": "missed_calls", "changed_at": occurred},
    }


def queue_offer_event(database: str, extension: str, queue_id: int, *, now: float) -> dict:
    """The event that says a queue offered a caller to an agent who did not take the call."""
    occurred = iso_utc(now)
    return {
        "database": database,
        "occurred_at": occurred,
        "source": "esl",
        "reconciled": False,
        "offer": {"extension": extension, "queue_id": queue_id, "outcome": "missed", "offered_at": occurred},
    }


def recording_ready_event(ended: dict, *, now: float) -> dict:
    """The event that says a call's recording is on disk (design 4.4)."""
    return {**ended, "occurred_at": iso_utc(now), "call": {**ended["call"], "recording": RECORDING_READY}}


def _agent_answer_event(
    event: dict[str, Any],
    *,
    database: str,
    linkedid: str,
    uniqueid: str,
    occurred: str,
) -> dict | None:
    """The ``answered`` event of a queue call, built from the leg of the agent who took it."""
    variables = _esl_variables(event)
    extension = _agent_extension(variables)
    if extension is None:
        return None
    queue = QUEUE_NAME.fullmatch(_text(variables.get("cc_queue")) or "")
    return _envelope(
        database=database,
        occurred_at=occurred,
        source="esl",
        reconciled=False,
        linkedid=linkedid,
        uniqueid=uniqueid,
        channel=_text(event.get("Channel-Name")) or "",
        # The offered leg carries no direction; Odoo keeps the one the caller's first event set.
        direction="in",
        caller_number=_text(event.get("Caller-Caller-ID-Number")),
        connected_number=extension,
        dialed_exten=extension,
        state="answered",
        started_at=None,
        answered_at=occurred,
        ended_at=None,
        line_id=None,
        queue_id=None if queue is None else int(queue.group(1)),
        queue_outcome="answered",
    )


def _apply_auto_answer_facts(call: dict, variables: dict[str, Any], *, bridge_event: bool = False, occurred: str | None = None) -> None:
    """Prompt playback answers the SIP channel; only a subsequent human bridge answers the business call.

    IVR extension bridges ignore early media, so their bridge timestamp is a destination answer. Queue facts below use
    the call-center agent timestamp instead. Destination legs are excluded in both ingress paths.
    """
    if variables.get("liwan_auto_answered") != "true":
        return
    call["answered_at"] = (parse_esl_time(variables.get("bridge_uepoch")) or parse_esl_time(variables.get("bridge_epoch"))
                           or (occurred if bridge_event else None))
    if call["answered_at"] is not None:
        call["connected_number"] = _text(variables.get("liwan_ivr_extension")) or call["connected_number"]
    else:
        call["connected_number"] = None


def _apply_queue_facts(call: dict, variables: dict[str, Any], *, ended_epoch: float | None) -> None:
    """Add what the caller's channel says about its time in a queue, and name the agent who answered."""
    queue_id = _positive_int(variables.get("liwan_queue_id"))
    if queue_id is None:
        return
    outcome = _text(variables.get("liwan_queue_outcome"))
    if variables.get("cc_cause") == "answered" or variables.get("cc_agent_bridged") == "true":
        outcome = "answered"
    joined = _epoch(variables.get("liwan_queue_joined_epoch"))
    left = _epoch(variables.get("liwan_queue_left_epoch")) or ended_epoch
    call["queue_id"] = queue_id
    call["queue_outcome"] = outcome if outcome in QUEUE_OUTCOMES else "abandoned"
    call["wait_seconds"] = None if joined is None or left is None else max(int(left - joined), 0)
    # The channel's own answer time is when the hold music started, so it never answers the call.
    call["answered_at"] = None
    if outcome != "answered":
        return
    call["answered_at"] = parse_esl_time(variables.get("cc_queue_answered_epoch")) or parse_esl_time(
        variables.get("liwan_queue_left_epoch")
    )
    extension = _text(variables.get("liwan_answered_extension")) or _agent_extension(variables)
    if extension is not None:
        call["connected_number"] = call["dialed_exten"] = extension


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
    line_id: int | None,
    queue_id: int | None = None,
    wait_seconds: int | None = None,
    queue_outcome: str | None = None,
) -> dict:
    if dialed_exten is not None and (dialed_exten.startswith(NO_ANSWER_PREFIX) or dialed_exten in {"liwan_ivr_choice", ROUTING_CONTINUATION}):
        dialed_exten = None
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
            "line_id": line_id,
            "queue_id": queue_id,
            "wait_seconds": wait_seconds,
            "queue_outcome": queue_outcome,
        },
    }


def _text(value: object) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _esl_variables(event: dict[str, Any]) -> dict[str, Any]:
    """The channel variables of an ESL event under their own names, as a CDR carries them."""
    return {name.removeprefix("variable_"): value for name, value in event.items() if name.startswith("variable_")}


def _is_agent_leg(variables: dict[str, Any]) -> bool:
    """Whether a channel is a leg ``mod_callcenter`` offered to an agent."""
    return variables.get("cc_side") == "agent"


def _agent_extension(variables: dict[str, Any]) -> str | None:
    """The extension of ``cc_agent`` (``<extension>@<domain>``, URL-encoded in a JSON CDR)."""
    return _text(unquote(_text(variables.get("cc_agent")) or "").partition("@")[0])


def _positive_int(value: object) -> int | None:
    text = _text(value)
    if text is None or not text.isascii() or not text.isdigit():
        return None
    return int(text) or None


def _epoch(raw: object) -> float | None:
    """Seconds since the epoch of any time ``parse_esl_time`` reads."""
    parsed = parse_esl_time(raw)
    return None if parsed is None else datetime.fromisoformat(parsed.replace("Z", "+00:00")).timestamp()


def _cdr_caller_profile(cdr: dict[str, Any]) -> dict[str, Any]:
    callflow = cdr.get("callflow")
    if isinstance(callflow, list) and callflow:
        first = callflow[0]
        if isinstance(first, dict) and isinstance(first.get("caller_profile"), dict):
            return first["caller_profile"]
    if isinstance(callflow, dict) and isinstance(callflow.get("caller_profile"), dict):
        return callflow["caller_profile"]
    return {}
