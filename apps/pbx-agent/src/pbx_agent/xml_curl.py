"""FreeSWITCH ``mod_xml_curl`` XML generator and FastAPI route (design D2 2026-12-08, 4.1-4.4, 11.2, 11.3).

FreeSWITCH queries ``POST /fs/xml-curl`` on the cell's private network for:
* ``directory``: per-tenant SIP user / mode-b gateway authentication strictly inside ``tenant.domain`` with
  intra-tenant hijack protection (``sip_to_user`` / ``sip_from_user`` validation) and ``user_call`` routing.
* ``dialplan``: per-tenant internal, outbound, and authenticated mode-b inbound routing (with Saudi allowlist,
  emergency bypass, per-company/per-line/per-extension ``limit`` ceilings, ``liwan_direction`` + ``accountcode``
  tagging, fail-closed recording with per-tenant quota), ``public`` inbound routing by gateway name or
  unique ``(source_ip, did, local_ip)``, and call queues with their no-answer destinations. The dialplan never records
  a caller entering a queue (``pbx_agent.callcenter`` starts recording when an agent answers); a no-answer destination
  that rings a person is recorded like any other call unless the queue says ``never``.
* ``configuration``: full ``sofia.conf`` (both ``internal`` and ``external`` profiles, zero ``$${...}`` macros),
  ``acl.conf`` (``liwan_esl`` and ``liwan_ip_trunks``) and ``callcenter.conf`` (every tenant's active queues).

Every request is authenticated with ``X-Liwan-FS-Secret`` (or HTTP Basic password) using
``hmac.compare_digest``, and every dynamic value is XML-escaped before interpolation.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import ipaddress
import logging
import math
import re
import socket
import time
from typing import TYPE_CHECKING
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape as xml_escape

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from pbx_agent.callbacks import PRIVATE_DESTINATIONS, origin_token
from pbx_agent.callcenter import HOLD_MUSIC, NO_ANSWER_PREFIX, QUEUE_ANNOUNCEMENT, STRATEGIES, no_answer_destination, queue_name
from pbx_agent.ivr import IVR_CHOICE, MAX_MENU_DEPTH, PromptMedia, continuation_token, verify_continuation
from pbx_agent.recordings import recording_gate, recording_target
from pbx_agent.routing import ROUTING_CONTINUATION, RoutingDestination
from pbx_agent.routing import continuation_token as routing_token
from pbx_agent.routing import verify_continuation as verify_routing

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from pbx_agent.cell_db import CellStore, LineRow, QueueRow
    from pbx_agent.settings import Settings
    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

FS_SECRET_HEADER = "X-Liwan-FS-Secret"
XML_MEDIA_TYPE = "application/xml"

NOT_FOUND_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
    '<document type="freeswitch/xml">\n'
    '  <section name="result">\n'
    '    <result status="not found"/>\n'
    "  </section>\n"
    "</document>\n"
)

EXTENSION_RE = re.compile(r"^[0-9]{2,10}$")
DIALABLE_RE = re.compile(r"^\+?[0-9]{3,18}$")
DID_RE = re.compile(r"^\+?[0-9]{3,16}$")

# Saudi emergency numbers (always allowed outbound, bypass per-ext/rate/max-duration caps).
EMERGENCY_NUMBERS = frozenset({"911", "997", "998", "999", "993", "112"})

# Premium / toll-fraud prefixes that are ALWAYS blocked even when international calling is enabled.
BLOCKED_PREMIUM_PATTERNS = (
    re.compile(r"^(?:0|\+?966|00966)?700[0-9]+$"),
    re.compile(r"^(?:0|\+?966|00966)?925[0-9]+$"),
    re.compile(r"^(?:0|\+?966|00966)?900[0-9]+$"),
    re.compile(r"^(?:\+|00)1900[0-9]+$"),
    re.compile(r"^(?:\+|00)449[0-9]+$"),
)

# Saudi domestic allowlist: mobile, landline, unified 9200, toll-free 800.
SAUDI_DOMESTIC_PATTERNS = (
    re.compile(r"^(?:0|\+?966|00966)5[0-9]{8}$"),
    re.compile(r"^(?:0|\+?966|00966)1[1-7][0-9]{7}$"),
    re.compile(r"^(?:\+?966|00966)?9200[0-9]{5}$"),
    re.compile(r"^(?:\+?966|00966)?800[0-9]{7}$"),
)

INTERNATIONAL_PATTERN = re.compile(r"^(?:\+|00)[1-9][0-9]{6,14}$")
SAFE_CALLER_RE = re.compile(r"[^A-Za-z0-9_-]")
ESL_ALLOW_CIDRS = ("127.0.0.1/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")

# How many queues one call may pass through, so two queues naming each other cannot hold it for ever.
MAX_QUEUE_HOPS = 3
# Callers of one tenant forwarded to an external number per minute when no agent takes them (never above the tenant's
# own outbound ceiling). Counted apart from employees' calls, so a caller who keeps redialing cannot block those.
NO_ANSWER_FORWARDS_PER_MINUTE = 5
# Operator-provided prompts of the announcement destinations; ``unavailable`` is the configured unavailable sound.
ANNOUNCEMENT_SOUNDS = {
    "try_later": "/usr/share/freeswitch/sounds/liwan/try-later.wav",
    "closed": "/usr/share/freeswitch/sounds/liwan/closed.wav",
}
ABANDONED_QUEUE_SECONDS = 60


def _esc(value: object) -> str:
    """XML-escape any dynamic value including single and double quotes."""
    return xml_escape(str(value), {'"': "&quot;", "'": "&apos;"})


def verify_xml_curl_secret(headers: Mapping[str, str], expected_secret: str) -> bool:
    """Verify ``X-Liwan-FS-Secret`` or HTTP Basic password against ``expected_secret`` in constant time."""
    if not expected_secret:
        return False
    lower_headers = {k.lower(): v for k, v in headers.items()}
    direct = lower_headers.get(FS_SECRET_HEADER.lower())
    if isinstance(direct, str) and direct:
        return hmac.compare_digest(direct, expected_secret)

    auth = lower_headers.get("authorization", "")
    if isinstance(auth, str) and auth.lower().startswith("basic "):
        token = auth[6:].strip()
        try:
            decoded = base64.b64decode(token.encode("ascii"), validate=True).decode("utf-8")
        except (ValueError, binascii.Error, UnicodeDecodeError):
            return False
        _, sep, password = decoded.partition(":")
        candidate = password if sep else decoded
        return hmac.compare_digest(candidate, expected_secret)
    return False


def is_outbound_destination_allowed(dest: str, *, international_calls: bool) -> bool:
    """Enforce the strict Saudi domestic + emergency allowlist, blocking 700/925/premium codes."""
    if not isinstance(dest, str) or not DIALABLE_RE.fullmatch(dest):
        return False
    if dest in EMERGENCY_NUMBERS:
        return True
    if any(pattern.fullmatch(dest) for pattern in BLOCKED_PREMIUM_PATTERNS):
        return False
    if any(pattern.fullmatch(dest) for pattern in SAUDI_DOMESTIC_PATTERNS):
        return True
    return bool(international_calls and INTERNATIONAL_PATTERN.fullmatch(dest))


def _sanitize_did(raw: str) -> str | None:
    cleaned = raw.strip()
    if not DID_RE.fullmatch(cleaned):
        return None
    return cleaned


def _recording_actions(
    tenant: TenantConfig,
    settings: Settings,
    store: CellStore,
    sound_available: Callable[[str], bool],
    *,
    caller_answered: bool = False,
) -> list[str]:
    """Dialplan recording actions for one tenant, only when the fail-closed recording gate allows.

    Both sides hear the announcement when the call is answered, and a missing one means no recording.
    ``caller_answered`` is for a caller a queue already answered: there ``record_session`` would start at once and keep
    the ringing, so the answering leg starts the recording instead.
    """
    cfg = recording_gate(settings.recordings_dir, tenant, store)
    if cfg is None:
        return []
    rec_path = recording_target(settings.recordings_dir, tenant.tenant_id, "${uuid}")
    actions = ['        <action application="set" data="RECORD_STEREO=true"/>']
    if cfg.announce is True:
        if not sound_available(settings.recording_announce_sound):
            log.warning("recording not started: tenant %s (announcement missing)", tenant.tenant_id)
            return []
        sound = settings.recording_announce_sound
        # The answering leg plays it without holding up the bridge (``::``) and tells the caller's channel to play it
        # too: nothing the answering leg plays reaches the caller. ``${uuid}`` is the caller's, expanded by the export.
        actions.append(_action("export", f"nolocal:execute_on_answer=playback::{sound}"))
        actions.append(_action("export", f"nolocal:api_on_answer_notice=uuid_broadcast ${{uuid}} {sound} aleg"))
    if caller_answered:
        actions.append(_action("export", f"nolocal:api_on_answer=uuid_record ${{uuid}} start {rec_path}"))
    else:
        actions.append('        <action application="set" data="media_bug_answer_req=true"/>')
        actions.append(f'        <action application="record_session" data="{_esc(rec_path)}"/>')
    return actions


def _no_answer_recording_actions(
    tenant: TenantConfig, queue: QueueRow, settings: Settings, store: CellStore, sound_available: Callable[[str], bool]
) -> list[str]:
    """Recording of a caller a queue hands to a person outside it; a queue set to ``never`` records none of its calls."""
    if queue.recording != "policy":
        return []
    return _recording_actions(tenant, settings, store, sound_available, caller_answered=True)


def _sip_auth_identity_matches(params: Mapping[str, str], allowed: set[str]) -> bool:
    """Prevent intra-tenant hijack: ``sip_to_user`` (on REGISTER) / ``sip_from_user`` (on INVITE) must match the auth owner."""
    method = (params.get("sip_auth_method") or "").strip().upper()
    sip_to_user = (params.get("sip_to_user") or "").strip()
    sip_from_user = (params.get("sip_from_user") or "").strip()
    if method == "INVITE":
        return not sip_from_user or sip_from_user in allowed
    if method in ("", "REGISTER"):
        if sip_to_user and sip_to_user not in allowed:
            return False
        return not sip_from_user or sip_from_user in allowed
    return not sip_from_user or sip_from_user in allowed


def _render_directory(
    params: Mapping[str, str],
    *,
    settings: Settings,
    store: CellStore,
    now: float,
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    domain = (params.get("domain") or "").strip().lower()
    user = (params.get("user") or "").strip()
    raw_action = (params.get("action") or "").strip().lower()
    has_sip_auth = bool(
        (params.get("sip_auth_method") or "").strip() or (params.get("sip_auth_username") or "").strip()
    )
    if not domain or not user:
        return NOT_FOUND_XML
    tenant = settings.tenants.by_domain(domain)
    if tenant is None or (is_tenant_purged is not None and is_tenant_purged(tenant.tenant_id)):
        return NOT_FOUND_XML

    if raw_action == "user_call" or (not raw_action and not has_sip_auth):
        sessions = store.list_active_sessions(tenant.tenant_id, extension=user, now=now)
        if sessions:
            # Dial the stable extension AoR (``user``), not a rotating session auth_username.
            return _directory_user_xml(
                tenant=tenant,
                user_id=user,
                password=None,
                caller_id_number=user,
                dial_profile="internal",
                dial_target=user,
            )
        mode_b = store.find_mode_b_line_by_username(tenant.tenant_id, user)
        if mode_b is not None and mode_b.active:
            return _directory_user_xml(
                tenant=tenant,
                user_id=user,
                password=None,
                caller_id_number=mode_b.caller_id or user,
                dial_profile="external",
                dial_target=user,
                extra_vars={"liwan_mode_b_line_id": str(mode_b.line_id)},
            )
        return NOT_FOUND_XML

    if raw_action not in ("", "sip_auth"):
        return NOT_FOUND_XML

    sessions = store.list_active_sessions(tenant.tenant_id, auth_username=user, now=now)
    if sessions:
        session = sessions[0]
        if not _sip_auth_identity_matches(params, {session.extension, session.auth_username}):
            return NOT_FOUND_XML
        return _directory_user_xml(
            tenant=tenant,
            user_id=session.auth_username,
            password=session.password,
            caller_id_number=session.extension,
            dial_profile="internal",
            dial_target=session.extension,
        )

    mode_b = store.find_mode_b_line_by_username(tenant.tenant_id, user)
    if mode_b is not None and mode_b.auth_password:
        method = (params.get("sip_auth_method") or "").strip().upper()
        if method in ("", "REGISTER") and not _sip_auth_identity_matches(params, {user}):
            return NOT_FOUND_XML
        return _directory_user_xml(
            tenant=tenant,
            user_id=user,
            password=mode_b.auth_password,
            caller_id_number=mode_b.caller_id or user,
            dial_profile="external",
            dial_target=user,
            extra_vars={"liwan_mode_b_line_id": str(mode_b.line_id), "liwan_direction": "in"},
        )

    return NOT_FOUND_XML


def _directory_user_xml(
    *,
    tenant: TenantConfig,
    user_id: str,
    password: str | None,
    caller_id_number: str,
    dial_profile: str,
    dial_target: str,
    extra_vars: Mapping[str, str] | None = None,
) -> str:
    params_lines = [
        f'              <param name="dial-string" value="{{^^:sip_invite_domain=${{dialed_domain}}}}'
        f'${{sofia_contact({_esc(dial_profile)}/{_esc(dial_target)}@{_esc(tenant.domain)})}}"/>'
    ]
    if password is not None:
        params_lines.insert(0, f'              <param name="password" value="{_esc(password)}"/>')
    params_block = "\n".join(params_lines)

    var_lines = [
        f'                <variable name="user_context" value="{_esc(tenant.context)}"/>',
        f'                <variable name="domain_name" value="{_esc(tenant.domain)}"/>',
        f'                <variable name="liwan_tenant_id" value="{_esc(tenant.tenant_id)}"/>',
        f'                <variable name="accountcode" value="{_esc(tenant.tenant_id)}"/>',
        f'                <variable name="effective_caller_id_number" value="{_esc(caller_id_number)}"/>',
    ]
    if extra_vars:
        for k, v in extra_vars.items():
            var_lines.append(f'                <variable name="{_esc(k)}" value="{_esc(v)}"/>')
    vars_block = "\n".join(var_lines)

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<document type="freeswitch/xml">\n'
        '  <section name="directory">\n'
        f'    <domain name="{_esc(tenant.domain)}">\n'
        "      <groups>\n"
        '        <group name="default">\n'
        "          <users>\n"
        f'            <user id="{_esc(user_id)}">\n'
        "              <params>\n"
        f"{params_block}\n"
        "              </params>\n"
        "              <variables>\n"
        f"{vars_block}\n"
        "              </variables>\n"
        "            </user>\n"
        "          </users>\n"
        "        </group>\n"
        "      </groups>\n"
        "    </domain>\n"
        "  </section>\n"
        "</document>\n"
    )


def _dialplan_xml(context: str, extension_name: str, actions: list[str]) -> str:
    body = "\n".join(actions)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<document type="freeswitch/xml">\n'
        '  <section name="dialplan">\n'
        f'    <context name="{_esc(context)}">\n'
        f'      <extension name="{_esc(extension_name)}">\n'
        '        <condition>\n'
        f"{body}\n"
        "        </condition>\n"
        "      </extension>\n"
        "    </context>\n"
        "  </section>\n"
        "</document>\n"
    )


def _action(application: str, data: str) -> str:
    return f'        <action application="{application}" data="{_esc(data)}"/>'


def _reject_actions(sound: str, cause: str) -> list[str]:
    return [
        '        <action application="answer"/>',
        _action("playback", sound),
        _action("hangup", cause),
    ]


def _reject_dialplan(context: str, sound: str, cause: str) -> str:
    return _dialplan_xml(context, "liwan_reject", _reject_actions(sound, cause))


def _tenant_call_actions(
    tenant: TenantConfig, *, direction: str | None = None, line_id: int | None = None,
) -> list[str]:
    """Set accounting identity before the concurrency ceiling can reject the call."""
    actions = [
        _action("set", f"domain_name={tenant.domain}"),
        _action("set", f"liwan_tenant_id={tenant.tenant_id}"),
        _action("set", f"accountcode={tenant.tenant_id}"),
    ]
    if direction is not None:
        actions.append(_action("export", f"liwan_direction={direction}"))
    if line_id is not None:
        actions.append(_action("set", f"liwan_line_id={line_id}"))
    return [
        *actions,
        _action("limit", f"hash liwan_co_calls {tenant.tenant_id} {tenant.max_concurrent_calls} !USER_BUSY"),
        _action("set", "hangup_after_bridge=true"),
    ]


def _find_queue(store: CellStore, tenant_id: str, ref: str) -> QueueRow | None:
    """The queue of ``tenant_id`` a destination reference names."""
    if not ref.isascii() or not ref.isdigit():
        return None
    return store.get_queue(tenant_id, queue_id=int(ref))


def _personal_destination(tenant, company_id, destination, *, context, settings, store, now, waiting_count,
                          sound_available, prefix, caller_answered=False, call_id="", record=True):
    if not store.destination_belongs_to_company(tenant.tenant_id, company_id=company_id,
                                              target_type=destination.type, target=destination.target):
        return _dialplan_xml(context, "personal_unavailable", [*prefix, _action("hangup", "NORMAL_TEMPORARY_FAILURE")])
    prefix = [*prefix, _action("set", "liwan_personal_redirect=true"), _action("unset", "liwan_routing_token")]
    if destination.type == "queue":
        # A pending direct-leg recording must never start when callcenter answers the waiting caller.
        prefix += [_action("stop_record_session", "all"), _action("unset", "execute_on_answer"),
                   _action("unset", "api_on_answer"), _action("unset", "api_on_answer_notice")]
        return _queue_dialplan(tenant, _find_queue(store, tenant.tenant_id, destination.target), context=context,
                               settings=settings, waiting_count=waiting_count, prefix=prefix)
    return _extension_dialplan(tenant, destination.target, company_id=company_id, context=context, settings=settings,
                               store=store, now=now, waiting_count=waiting_count, sound_available=sound_available,
                               prefix=prefix, caller_answered=caller_answered, call_id=call_id, personal=True, record=record)


def _extension_dialplan(tenant, target, *, company_id, context, settings, store, now, waiting_count, sound_available,
                        prefix=None, caller_answered=False, call_id="", personal=False, record=True):
    actions = list(prefix or [])
    routing = store.get_extension_routing(tenant.tenant_id, extension=target)
    if routing is not None and routing.company_id != company_id:
        return _dialplan_xml(context, "personal_company_unavailable", [*actions, _action("hangup", "NORMAL_TEMPORARY_FAILURE")])
    if routing is not None and routing.do_not_disturb:
        destination = routing.policy.dnd_destination
        if destination is not None and not personal:
            return _personal_destination(tenant, company_id, destination, context=context, settings=settings, store=store,
                now=now, waiting_count=waiting_count, sound_available=sound_available, prefix=actions,
                caller_answered=caller_answered, call_id=call_id, record=record)
        return _dialplan_xml(context, "personal_dnd", [*actions, _action("hangup", "USER_BUSY")])
    if caller_answered:
        actions.append(_action("set", f"liwan_ivr_extension={target}"))
    if record:
        actions.extend(_recording_actions(tenant, settings, store, sound_available, caller_answered=caller_answered))
    destination = None if routing is None else routing.policy.no_answer_destination
    token = None if destination is None or personal else routing_token(
        tenant, call_id=call_id, extension=target, company_id=company_id, destination=destination, now=now, caller_answered=caller_answered)
    if token is not None:
        actions.extend([_action("set", f"liwan_routing_token={token}"),
                        _action("set", f"call_timeout={routing.policy.ring_seconds}"),
                        _action("set", "continue_on_fail=true")])
    actions.append(_action("bridge", f"user/{target}@{tenant.domain}"))
    if token is not None:
        actions.append(_action("transfer", f"{ROUTING_CONTINUATION} XML {tenant.context}"))
    return _dialplan_xml(context, f"extension_{target}", actions)


def _render_personal_no_answer(tenant, params, *, settings, store, now, waiting_count, sound_available):
    continuation = verify_routing(tenant, params.get("variable_liwan_routing_token", ""),
        call_id=params.get("Unique-ID") or params.get("variable_uuid") or "", now=now)
    if continuation is None:
        return NOT_FOUND_XML
    cause = params.get("variable_originate_disposition") or params.get("variable_last_bridge_hangup_cause") or ""
    if (cause not in {"NO_ANSWER", "ALLOTTED_TIMEOUT"} or params.get("variable_bridge_uepoch")
            or params.get("variable_liwan_personal_redirect") == "true"):
        return _dialplan_xml(tenant.context, "personal_done", [_action("hangup", "NORMAL_CLEARING")])
    if not store.destination_belongs_to_company(tenant.tenant_id, company_id=continuation["company"],
                                               target_type="extension", target=continuation["extension"]):
        return _dialplan_xml(tenant.context, "personal_unavailable", [_action("hangup", "NORMAL_TEMPORARY_FAILURE")])
    return _personal_destination(tenant, continuation["company"],
        RoutingDestination(type=continuation["type"], target=continuation["target"]), context=tenant.context,
        settings=settings, store=store, now=now, waiting_count=waiting_count, sound_available=sound_available,
        prefix=[_action("unset", "call_timeout"), _action("unset", "continue_on_fail")],
        caller_answered=continuation["answered"], record=False)


def _queue_dialplan(
    tenant: TenantConfig,
    queue: QueueRow | None,
    *,
    context: str,
    settings: Settings,
    waiting_count: Callable[[str, int], int],
    direction: str | None = None,
    line_id: int | None = None,
    hops: int = 1,
    prefix: list[str] | None = None,
) -> str:
    """Put a call into a queue of this tenant, or send it straight to the no-answer destination when it is full.

    ``direction`` and ``line_id`` are set where the call enters; a call moving between queues keeps its own.
    """
    if queue is None or not queue.active:
        return _reject_dialplan(context, settings.unavailable_sound, "NORMAL_TEMPORARY_FAILURE")
    full = bool(queue.max_waiting_callers) and waiting_count(tenant.tenant_id, queue.queue_id) >= queue.max_waiting_callers
    actions = [*(prefix or []), *_tenant_call_actions(tenant, direction=direction, line_id=line_id)]
    actions.extend(
        [
            _action("set", f"liwan_queue_id={queue.queue_id}"),
            _action("set", f"liwan_queue_hops={hops}"),
            _action("set", "liwan_queue_joined_epoch=${strepoch()}"),
            _action("unset", "liwan_queue_left_epoch"),
            _action("set", f"liwan_queue_outcome={'overflow' if full else 'abandoned'}"),
        ]
    )
    if not full:
        actions.append(_action("callcenter", queue_name(tenant, queue.queue_id)))
    # Reached when the queue gave up on a caller who is still on the line.
    actions.append(_action("transfer", f"{no_answer_destination(queue.queue_id)} XML {tenant.context}"))
    return _dialplan_xml(context, f"queue_{queue.queue_id}", actions)


def _render_no_answer(
    tenant: TenantConfig,
    params: Mapping[str, str],
    queue_ref: str,
    *,
    settings: Settings,
    store: CellStore,
    now: float,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
) -> str:
    """Where a queue sends a caller no agent took: maximum wait, exhausted retries or a full queue."""
    # Only a channel this dialplan put into the queue gets here: dialing the destination name does nothing.
    if (params.get("variable_liwan_queue_id") or "").strip() != queue_ref:
        return NOT_FOUND_XML
    if (params.get("variable_cc_agent_bridged") or "").strip() == "true":
        return _dialplan_xml(tenant.context, "queue_done", [_action("hangup", "NORMAL_CLEARING")])
    queue = _find_queue(store, tenant.tenant_id, queue_ref)
    if queue is None:
        return _reject_dialplan(tenant.context, settings.unavailable_sound, "NORMAL_TEMPORARY_FAILURE")

    actions = []
    if (params.get("variable_liwan_queue_outcome") or "").strip() != "overflow":
        actions.append(_action("set", "liwan_queue_outcome=timeout"))
    actions.append(_action("set", "liwan_queue_left_epoch=${strepoch()}"))
    name = f"queue_{queue.queue_id}_no_answer"
    kind = queue.no_answer_type
    target = queue.no_answer_target or ""
    unavailable = _reject_actions(settings.unavailable_sound, "NORMAL_TEMPORARY_FAILURE")

    if kind == "hangup":
        actions.append(_action("hangup", "NORMAL_CLEARING"))
    elif kind == "announcement":
        sound = ANNOUNCEMENT_SOUNDS.get(target, settings.unavailable_sound)
        actions.extend(_reject_actions(sound, "NORMAL_CLEARING"))
    elif kind == "queue":
        raw_hops = (params.get("variable_liwan_queue_hops") or "").strip()
        hops = int(raw_hops) if raw_hops.isascii() and raw_hops.isdigit() else MAX_QUEUE_HOPS
        if hops < MAX_QUEUE_HOPS:
            return _queue_dialplan(
                tenant,
                _find_queue(store, tenant.tenant_id, target),
                context=tenant.context,
                settings=settings,
                waiting_count=waiting_count,
                hops=hops + 1,
            )
        actions.extend(unavailable)
    elif kind == "extension":
        reachable = store.is_extension_active(tenant.tenant_id, extension=target) or bool(
            store.list_active_sessions(tenant.tenant_id, extension=target, now=now)
        )
        if reachable:
            return _extension_dialplan(tenant, target, company_id=queue.company_id, context=tenant.context,
                settings=settings, store=store, now=now, waiting_count=waiting_count, sound_available=sound_available,
                prefix=[*actions, *_tenant_call_actions(tenant)], caller_answered=True,
                call_id=params.get("Unique-ID") or params.get("variable_uuid") or "",
                personal=params.get("variable_liwan_personal_redirect") == "true", record=queue.recording == "policy")
        actions.extend(unavailable)
    elif kind == "external":
        if params.get("variable_liwan_personal_redirect") == "true":
            return _dialplan_xml(tenant.context, "personal_external_denied", [*actions, _action("hangup", "CALL_REJECTED")])
        line = store.get_default_outbound_line(tenant.tenant_id, company_id=queue.company_id)
        if not is_outbound_destination_allowed(target, international_calls=tenant.international_calls):
            actions.extend(_reject_actions(settings.unavailable_sound, "CALL_REJECTED"))
        elif line is None or not line.active or line.tenant_id != tenant.tenant_id:
            actions.extend(unavailable)
        else:
            actions.extend(
                [
                    *_tenant_call_actions(tenant),
                    *_outbound_line_actions(
                        tenant,
                        line,
                        target,
                        caller_key=f"queue_{queue.queue_id}",
                        rate_realm="liwan_noanswer_rate",
                        per_minute=min(NO_ANSWER_FORWARDS_PER_MINUTE, tenant.max_outbound_per_minute),
                        settings=settings,
                    ),
                    *_no_answer_recording_actions(tenant, queue, settings, store, sound_available),
                    _outbound_bridge_action(tenant, line, target),
                ]
            )
    else:
        actions.extend(unavailable)
    return _dialplan_xml(tenant.context, name, actions)


def _outbound_line_actions(
    tenant: TenantConfig,
    line: LineRow,
    dest: str,
    *,
    caller_key: str,
    rate_realm: str,
    per_minute: int,
    settings: Settings,
) -> list[str]:
    """Per-line, rate, per-caller and duration ceilings of an outbound call, and the line's caller id."""
    line_limit_key = f"{_esc(tenant.tenant_id)}_{line.line_id}"
    ext_limit_key = f"{_esc(tenant.tenant_id)}_{_esc(caller_key)}"
    ext_limit_max = settings.outbound_max_calls_per_extension
    actions = [f'        <action application="limit" data="hash liwan_line_calls {line_limit_key} {line.max_concurrent} !USER_BUSY"/>']
    if dest not in EMERGENCY_NUMBERS:
        rate_limit = f"hash {rate_realm} {_esc(tenant.tenant_id)} {per_minute}/60 !USER_BUSY"
        actions.extend(
            [
                f'        <action application="limit" data="{rate_limit}"/>',
                f'        <action application="limit" data="hash liwan_ext_calls {ext_limit_key} {ext_limit_max} !USER_BUSY"/>',
                f'        <action application="sched_hangup" data="+{settings.outbound_max_seconds} alloted_timeout"/>',
            ]
        )
    actions.append('        <action application="set" data="hangup_after_bridge=true"/>')
    if line.caller_id:
        actions.append(f'        <action application="set" data="effective_caller_id_number={_esc(line.caller_id)}"/>')
    return actions


def _outbound_bridge_action(tenant: TenantConfig, line: LineRow, dest: str, *, pcmu: bool = False) -> str:
    """Bridge ``dest`` through the tenant's own line."""
    dial_number = f"{line.outbound_format or ''}{dest}"
    if line.mode == "a":
        gw = tenant.gateway_name(line.line_id)
        bridge_target = f"sofia/gateway/{_esc(gw)}/{_esc(dial_number)}"
    else:
        device_user = line.auth_username or f"line_{line.line_id}"
        bridge_target = f"user/{_esc(device_user)}@{_esc(tenant.domain)}"
    codec = "{absolute_codec_string=PCMU}" if pcmu else ""
    return f'        <action application="bridge" data="{codec}{bridge_target}"/>'


def _inbound_destination(
    tenant, line_id, target_type, target, *, context, settings, store, waiting_count, sound_available,
    prefix=None, caller_answered=False, now=None, call_id="",
):
    if target_type == "queue":
        return _queue_dialplan(
            tenant, _find_queue(store, tenant.tenant_id, target), context=context, settings=settings,
            waiting_count=waiting_count, direction="in", line_id=line_id, prefix=prefix,
        )
    actions = [*(prefix or []), *_tenant_call_actions(tenant, direction="in", line_id=line_id)]
    if target_type == "hangup":
        actions.append(_action("hangup", "NORMAL_CLEARING"))
    elif target_type == "announcement":
        actions.append(_action("set", "liwan_auto_answered=true"))
        actions.extend(_reject_actions(ANNOUNCEMENT_SOUNDS.get(target, settings.unavailable_sound), "NORMAL_CLEARING"))
    else:
        if caller_answered:
            actions.extend([_action("export", "nolocal:liwan_ivr_parent_uuid=${uuid}"),
                            _action("set", f"liwan_ivr_extension={target}"), _action("set", "ignore_early_media=true")])
        line = store.get_line(tenant.tenant_id, line_id=line_id)
        return _extension_dialplan(tenant, target, company_id=None if line is None else line.company_id,
            context=context, settings=settings, store=store, now=time.time() if now is None else now,
            waiting_count=waiting_count, sound_available=sound_available, prefix=actions,
            caller_answered=caller_answered, call_id=call_id)
    return _dialplan_xml(context, f"inbound_{tenant.tenant_id}_{line_id}_{target}", actions)


def _ivr_destination(tenant, line_id, company_id, destination, **kwargs):
    store = kwargs["store"]
    if destination.type != "hangup" and not store.destination_belongs_to_company(
        tenant.tenant_id, company_id=company_id, target_type=destination.type, target=destination.target,
    ):
        return _dialplan_xml(kwargs["context"], "ivr_destination_unavailable", [
            *(kwargs.get("prefix") or []), _action("set", "liwan_auto_answered=true"),
            *_reject_actions(kwargs["settings"].unavailable_sound, "NORMAL_TEMPORARY_FAILURE"),
        ])
    return _inbound_destination(tenant, line_id, destination.type, destination.target or "", **kwargs)


def _render_ivr_choice(tenant, params, *, settings, store, now, waiting_count, sound_available):
    continuation = verify_continuation(tenant, params.get("variable_liwan_ivr_token", ""),
                                       call_id=params.get("Unique-ID") or params.get("variable_uuid") or "", now=now)
    if continuation is None:
        return NOT_FOUND_XML
    line = store.get_line(tenant.tenant_id, line_id=continuation["line"])
    if line is None or not line.active or line.company_id != continuation["company"]:
        return NOT_FOUND_XML
    media = PromptMedia(settings.ivr_media_dir)
    snapshot = media.restore(tenant.tenant_id, continuation["snapshot"], now=now)
    if (snapshot is None or snapshot.database != tenant.database or snapshot.company_id != line.company_id
            or snapshot.revision != continuation["revision"]):
        return NOT_FOUND_XML
    menu = next((menu for menu in snapshot.menus if menu.key == continuation["menu"]), None)
    if menu is None:
        return NOT_FOUND_XML
    digit = params.get("variable_liwan_ivr_digit", "")
    destination = next((option.destination for option in menu.options if option.digit == digit), menu.fallback)
    prefix = [_action("sched_cancel", "liwan_ivr_${uuid}"), _action("unset", "liwan_ivr_safety_timer"),
              _action("unset", "liwan_ivr_token"), _action("unset", "liwan_ivr_digit")]
    if destination.type == "menu":
        if continuation["depth"] >= MAX_MENU_DEPTH:
            return NOT_FOUND_XML
        submenu = next((menu for menu in snapshot.menus if menu.key == destination.target), None)
        if submenu is None:
            return NOT_FOUND_XML
        return _render_ivr_menu(tenant, line.line_id, snapshot, submenu, call_id=continuation["call"], now=now,
                                snapshot_name=continuation["snapshot"], depth=continuation["depth"] + 1,
                                expires=continuation["exp"], prefix=prefix, caller_answered=True,
                                context=tenant.context, settings=settings, store=store,
                                waiting_count=waiting_count, sound_available=sound_available)
    return _ivr_destination(tenant, line.line_id, line.company_id, destination, context=tenant.context,
                            settings=settings, store=store, waiting_count=waiting_count,
                            sound_available=sound_available, caller_answered=True, prefix=prefix, now=now, call_id=continuation["call"])


def _render_ivr_menu(tenant, line_id, snapshot, menu, *, call_id, now, prefix, caller_answered=False,
                     snapshot_name=None, depth=1, expires=None, is_tenant_purged=None, **kwargs):
    media = PromptMedia(kwargs["settings"].ivr_media_dir)
    prompt = media.path(snapshot, menu.prompt_id)
    if snapshot_name is None and prompt is not None:
        snapshot_name = media.retain(snapshot, now=now, is_purged=is_tenant_purged or (lambda _: False))
    token = None if snapshot_name is None else continuation_token(
        tenant, call_id=call_id, company_id=snapshot.company_id, line_id=line_id, menu=menu, now=now,
        snapshot=snapshot_name, revision=snapshot.revision, depth=depth, expires=expires,
    )
    if prompt is None or token is None:
        return _ivr_destination(tenant, line_id, snapshot.company_id, menu.fallback,
                                prefix=prefix, caller_answered=caller_answered, now=now, call_id=call_id, **kwargs)
    digits = "".join(sorted(option.digit for option in menu.options))
    duration_ms = next(prompt.duration_ms for prompt in snapshot.prompts if prompt.id == menu.prompt_id)
    safety_seconds = math.ceil(menu.attempts * (duration_ms / 1000 + menu.timeout_seconds)) + 10
    actions = [*prefix, *_tenant_call_actions(tenant, direction="in", line_id=line_id),
               _action("set", "liwan_auto_answered=true"),
               _action("set", f"liwan_ivr_token={token}"), _action("unset", "liwan_ivr_digit"),
               _action("set", "liwan_ivr_safety_timer=${sched_api(+" + str(safety_seconds)
                       + " liwan_ivr_${uuid} uuid_kill ${uuid} ALLOTTED_TIMEOUT)}")]
    if not caller_answered:
        actions.append(_action("answer", ""))
    actions.extend([_action("play_and_get_digits", f"1 1 {menu.attempts} {menu.timeout_seconds * 1000} # "
                            f"{prompt} silence_stream://1 liwan_ivr_digit ^[{digits}]$"),
                    _action("transfer", f"{IVR_CHOICE} XML {tenant.context}")])
    return _dialplan_xml(kwargs["context"], "liwan_ivr", actions)


def _callback_caller_hidden(params: Mapping[str, str]) -> bool:
    privacy = (params.get("variable_sip_h_Privacy") or "").lower().split(",")
    name = (params.get("Caller-Caller-ID-Name") or "").strip().lower()
    return ((params.get("Caller-Privacy-Hide-Number") or "").lower() in {"true", "yes", "1"}
            or any(value.strip() in {"id", "user", "header"} for value in privacy)
            or name in {"anonymous", "private", "restricted", "unavailable"})


def _render_inbound(
    tenant: TenantConfig,
    line_id: int,
    did: str,
    target_type: str,
    target: str,
    *,
    context: str,
    settings: Settings,
    store: CellStore,
    now: float,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
    call_id: str = "",
    caller_number: str = "",
    caller_hidden: bool = False,
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    """Choose hours, then IVR, only after the caller's line and DID have been authenticated."""
    line = store.get_line(tenant.tenant_id, line_id=line_id)
    closed_path = False
    prefix = [_action("set", f"liwan_inbound_did={did}")]
    caller_answered = False
    kwargs = dict(context=context, settings=settings, store=store, waiting_count=waiting_count, sound_available=sound_available)
    if line is not None and line.company_id is not None:
        if not caller_hidden:
            callback_origin = origin_token(tenant, call_id=call_id, company_id=line.company_id, line_id=line_id,
                                           caller=caller_number, now=now)
            if callback_origin is not None:
                prefix.append(_action("set", f"liwan_callback_origin={callback_origin}"))
        route = next((route for route in line.routes if route.did in _did_candidates(did)), None)
        if route is not None and route.follow_business_hours:
            hours = store.get_business_hours(tenant.tenant_id, company_id=line.company_id)
            if (hours is not None and hours.tenant_id == tenant.tenant_id and hours.database == tenant.database
                    and hours.company_id == line.company_id and hours.closed_destination is not None and not hours.is_open(now)):
                closed = hours.closed_destination
                if closed.type not in {"extension", "queue"} or store.destination_belongs_to_company(
                    tenant.tenant_id, company_id=line.company_id, target_type=closed.type, target=closed.target,
                ):
                    closed_path = True
                    target_type, target = closed.type, closed.target or ""
        snapshot = store.get_ivr(tenant.tenant_id, company_id=line.company_id)
        if (snapshot is not None and snapshot.tenant_id == tenant.tenant_id and snapshot.database == tenant.database
                and snapshot.company_id == line.company_id):
            media = PromptMedia(settings.ivr_media_dir)
            if closed_path and snapshot.closed_prompt_id is not None:
                prompt = media.path(snapshot, snapshot.closed_prompt_id)
                if prompt is not None:
                    prefix += [_action("set", "liwan_auto_answered=true"), _action("answer", ""), _action("playback", str(prompt))]
                    caller_answered = True
            elif not closed_path:
                binding = next((binding for binding in snapshot.bindings
                                if binding.line_id == line_id and binding.did in _did_candidates(did)), None)
                menu = next((menu for menu in snapshot.menus if binding is not None and menu.key == binding.menu_key), None)
                if menu is not None:
                    return _render_ivr_menu(tenant, line_id, snapshot, menu, call_id=call_id, now=now, prefix=prefix,
                                            is_tenant_purged=is_tenant_purged, **kwargs)
    return _inbound_destination(tenant, line_id, target_type, target, prefix=prefix, caller_answered=caller_answered,
                                now=now, call_id=call_id, **kwargs)


def _render_mode_b_inbound(
    tenant: TenantConfig,
    raw_line_id: str,
    dest: str,
    *,
    settings: Settings,
    store: CellStore,
    now: float,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
    call_id: str = "",
    caller_number: str = "",
    caller_hidden: bool = False,
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    if not raw_line_id.isascii() or not raw_line_id.isdigit():
        return NOT_FOUND_XML
    mode_b_line_id = int(raw_line_id)
    line = store.get_line(tenant.tenant_id, line_id=mode_b_line_id)
    if line is None or not line.active or line.mode != "b":
        return NOT_FOUND_XML
    did = _sanitize_did(dest)
    if did is None:
        return NOT_FOUND_XML
    route = _lookup_did(store, tenant.tenant_id, did)
    if route is None or route[0] != mode_b_line_id:
        return NOT_FOUND_XML
    _line_id, target_type, target = route
    return _render_inbound(
        tenant, mode_b_line_id, did, target_type, target, context=tenant.context, settings=settings, store=store,
        now=now, waiting_count=waiting_count, sound_available=sound_available, call_id=call_id,
        caller_number=caller_number, caller_hidden=caller_hidden, is_tenant_purged=is_tenant_purged,
    )


def _render_tenant_dialplan(
    tenant: TenantConfig,
    params: Mapping[str, str],
    *,
    settings: Settings,
    store: CellStore,
    now: float,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    # Fail-closed domain check: the channel domain MUST match the tenant's own domain.
    domain = (
        params.get("variable_domain_name")
        or params.get("domain")
        or params.get("variable_sip_from_host")
        or ""
    ).strip().lower()
    if domain != tenant.domain:
        return NOT_FOUND_XML

    dest = (params.get("Caller-Destination-Number") or params.get("Hunt-Destination-Number") or "").strip()
    if not dest:
        return NOT_FOUND_XML

    if dest == ROUTING_CONTINUATION:
        return _render_personal_no_answer(tenant, params, settings=settings, store=store, now=now,
                                          waiting_count=waiting_count, sound_available=sound_available)

    if dest == IVR_CHOICE:
        return _render_ivr_choice(tenant, params, settings=settings, store=store, now=now,
                                  waiting_count=waiting_count, sound_available=sound_available)

    # A caller leaving a queue unanswered (checked first: a mode-b caller still carries its gateway marker).
    if dest.startswith(NO_ANSWER_PREFIX):
        return _render_no_answer(
            tenant,
            params,
            dest[len(NO_ANSWER_PREFIX) :],
            settings=settings,
            store=store,
            now=now,
            waiting_count=waiting_count,
            sound_available=sound_available,
        )

    # 0. Authenticated mode-b customer gateway inbound call.
    raw_mode_b = (params.get("variable_liwan_mode_b_line_id") or "").strip()
    if raw_mode_b:
        return _render_mode_b_inbound(
            tenant,
            raw_mode_b,
            dest,
            call_id=params.get("Unique-ID") or params.get("variable_uuid") or "",
            caller_number=params.get("Caller-Caller-ID-Number") or "", caller_hidden=_callback_caller_hidden(params),
            is_tenant_purged=is_tenant_purged,
            settings=settings,
            store=store,
            now=now,
            waiting_count=waiting_count,
            sound_available=sound_available,
        )

    # 1. Internal extension or queue call within THIS tenant ONLY (never emergency numbers).
    if EXTENSION_RE.fullmatch(dest) and dest not in EMERGENCY_NUMBERS:
        has_active_ext = store.is_extension_active(tenant.tenant_id, extension=dest) or bool(
            store.list_active_sessions(tenant.tenant_id, extension=dest, now=now)
        )
        if has_active_ext:
            actions = [
                f'        <action application="set" data="domain_name={_esc(tenant.domain)}"/>',
                f'        <action application="set" data="liwan_tenant_id={_esc(tenant.tenant_id)}"/>',
                f'        <action application="set" data="accountcode={_esc(tenant.tenant_id)}"/>',
                '        <action application="export" data="liwan_direction=internal"/>',
                f'        <action application="limit" data="hash liwan_co_calls {_esc(tenant.tenant_id)} {tenant.max_concurrent_calls} !USER_BUSY"/>',
                '        <action application="set" data="hangup_after_bridge=true"/>',
            ]
            return _extension_dialplan(tenant, dest, company_id=store.get_extension_company(tenant.tenant_id, extension=dest),
                context=tenant.context, settings=settings, store=store, now=now, waiting_count=waiting_count,
                sound_available=sound_available, prefix=actions,
                call_id=params.get("Unique-ID") or params.get("variable_uuid") or "",
                personal=params.get("variable_liwan_personal_redirect") == "true")
        queue = store.find_queue_by_number(tenant.tenant_id, dest)
        if queue is not None:
            return _queue_dialplan(
                tenant,
                queue,
                context=tenant.context,
                settings=settings,
                waiting_count=waiting_count,
                direction="internal",
            )

    # 2. Outbound PSTN call: strict allowlist + per-company/per-line/per-ext ceilings + tenant's own gateway.
    if not is_outbound_destination_allowed(dest, international_calls=tenant.international_calls):
        return _reject_dialplan(tenant.context, settings.unavailable_sound, "CALL_REJECTED")

    auth_username = (params.get("variable_sip_auth_username") or params.get("variable_user_name") or "").strip()
    auth_extension = None
    if auth_username:
        authenticated = store.list_active_sessions(tenant.tenant_id, auth_username=auth_username, now=now)
        if not authenticated:
            return _reject_dialplan(tenant.context, settings.unavailable_sound, "NORMAL_TEMPORARY_FAILURE")
        auth_extension = authenticated[0].extension
    # Caller-ID belongs to the caller; only an authenticated credential's extension selects a company.
    company_id = None if auth_extension is None else store.get_extension_company(tenant.tenant_id, extension=auth_extension)
    line = store.get_default_outbound_line(tenant.tenant_id, company_id=company_id)
    if line is None or not line.active or line.tenant_id != tenant.tenant_id:
        return _reject_dialplan(tenant.context, settings.unavailable_sound, "NORMAL_TEMPORARY_FAILURE")

    # Key per-extension limits strictly on authenticated channel identity, never untrusted Caller-ID.
    auth_identity = (
        auth_extension
        or params.get("variable_effective_caller_id_number")
        or params.get("variable_user_name")
        or "unknown"
    ).strip()
    caller_key = SAFE_CALLER_RE.sub("_", auth_identity or "unknown")[:32]

    actions = [
        f'        <action application="set" data="domain_name={_esc(tenant.domain)}"/>',
        f'        <action application="set" data="liwan_tenant_id={_esc(tenant.tenant_id)}"/>',
        f'        <action application="set" data="accountcode={_esc(tenant.tenant_id)}"/>',
        '        <action application="export" data="liwan_direction=out"/>',
        f'        <action application="limit" data="hash liwan_co_calls {_esc(tenant.tenant_id)} {tenant.max_concurrent_calls} !USER_BUSY"/>',
        *_outbound_line_actions(
            tenant,
            line,
            dest,
            caller_key=caller_key,
            rate_realm="liwan_co_rate",
            per_minute=tenant.max_outbound_per_minute,
            settings=settings,
        ),
        *_recording_actions(tenant, settings, store, sound_available),
        _outbound_bridge_action(tenant, line, dest),
    ]
    return _dialplan_xml(tenant.context, f"outbound_{line.line_id}", actions)


def _render_public_dialplan(
    params: Mapping[str, str],
    *,
    settings: Settings,
    store: CellStore,
    now: float,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    raw_dest = (params.get("Caller-Destination-Number") or params.get("Hunt-Destination-Number") or "").strip()
    did = _sanitize_did(raw_dest)
    if did is None:
        return NOT_FOUND_XML

    tenant: TenantConfig | None = None

    gw_name = (params.get("variable_sip_gateway_name") or "").strip()
    if gw_name:
        line = store.find_line_by_gateway_name(gw_name)
        if line is None or not line.active:
            return NOT_FOUND_XML
        tenant = settings.tenants.by_tenant_id(line.tenant_id)
        if tenant is None or (is_tenant_purged is not None and is_tenant_purged(tenant.tenant_id)):
            return NOT_FOUND_XML
        route = _lookup_did(store, tenant.tenant_id, did)
        if route is None or route[0] != line.line_id:
            return NOT_FOUND_XML
        line_id, target_type, target_ext = route
    else:
        source_ip = (
            params.get("variable_sip_network_ip")
            or params.get("Caller-Network-Addr")
            or ""
        ).strip()
        if not source_ip:
            return NOT_FOUND_XML
        local_ips = [
            val
            for key in ("variable_sip_local_network_addr", "variable_sip_to_host", "variable_sip_req_host")
            if (val := (params.get(key) or "").strip())
        ]
        match = _lookup_did_by_ip(store, source_ip, did, local_ip=local_ips or None)
        if match is None:
            return NOT_FOUND_XML
        matched_tenant_id, line_id, target_type, target_ext = match
        tenant = settings.tenants.by_tenant_id(matched_tenant_id)
        if tenant is None or (is_tenant_purged is not None and is_tenant_purged(tenant.tenant_id)):
            return NOT_FOUND_XML

    return _render_inbound(
        tenant, line_id, did, target_type, target_ext, context="public", settings=settings, store=store,
        now=now, waiting_count=waiting_count, sound_available=sound_available,
        call_id=params.get("Unique-ID") or params.get("variable_uuid") or "",
        caller_number=params.get("Caller-Caller-ID-Number") or "", caller_hidden=_callback_caller_hidden(params),
        is_tenant_purged=is_tenant_purged,
    )


def _did_candidates(did: str) -> tuple[str, ...]:
    if did.startswith("+"):
        return (did,)
    return (f"+{did}", did)


def _lookup_did(store: CellStore, tenant_id: str, did: str) -> tuple[int, str, str] | None:
    for candidate in _did_candidates(did):
        route = store.find_inbound_route(tenant_id, candidate)
        if route is not None:
            return route
    return None


def _lookup_did_by_ip(
    store: CellStore,
    source_ip: str,
    did: str,
    *,
    local_ip: str | Sequence[str] | None = None,
) -> tuple[str, int, str, str] | None:
    for candidate in _did_candidates(did):
        match = store.find_inbound_by_ip_and_did(source_ip, candidate, local_ip=local_ip)
        if match is not None:
            return match
    return None


def _render_dialplan(
    params: Mapping[str, str],
    *,
    settings: Settings,
    store: CellStore,
    now: float,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    context = (params.get("Caller-Context") or params.get("Hunt-Context") or "").strip()
    if context == "public":
        return _render_public_dialplan(
            params,
            settings=settings,
            store=store,
            now=now,
            waiting_count=waiting_count,
            sound_available=sound_available,
            is_tenant_purged=is_tenant_purged,
        )
    tenant = settings.tenants.by_context(context)
    if tenant is not None and (is_tenant_purged is None or not is_tenant_purged(tenant.tenant_id)):
        return _render_tenant_dialplan(
            tenant,
            params,
            settings=settings,
            store=store,
            now=now,
            waiting_count=waiting_count,
            sound_available=sound_available,
            is_tenant_purged=is_tenant_purged,
        )
    return NOT_FOUND_XML


def _gateway_xml(line: LineRow) -> str:
    proxy = f"{line.provider_host}:{line.provider_port}"
    register = "true" if (line.auth_method == "credentials" and line.auth_username) else "false"
    params = [
        f'            <param name="proxy" value="{_esc(proxy)}"/>',
        f'            <param name="from-domain" value="{_esc(line.provider_host)}"/>',
        f'            <param name="register" value="{register}"/>',
        '            <param name="caller-id-in-from" value="true"/>',
        '            <param name="extension-in-contact" value="true"/>',
        '            <param name="ping" value="60"/>',
    ]
    if register == "true":
        if line.auth_username:
            params.append(f'            <param name="username" value="{_esc(line.auth_username)}"/>')
            params.append(f'            <param name="from-user" value="{_esc(line.auth_username)}"/>')
        if line.auth_password:
            params.append(f'            <param name="password" value="{_esc(line.auth_password)}"/>')
    else:
        # FreeSWITCH mod_sofia refuses to load any gateway missing username/password even with register=false.
        params.append('            <param name="username" value="not-used"/>')
        params.append('            <param name="password" value="not-used"/>')
    body = "\n".join(params)
    return f'          <gateway name="{_esc(line.gateway_name)}">\n{body}\n          </gateway>'


def _render_sofia_config(
    *,
    settings: Settings,
    store: CellStore,
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    gateways: list[str] = []
    for line in store.list_active_gateways():
        if line.mode != "a" or not line.active or not line.provider_host:
            continue
        if settings.tenants.by_tenant_id(line.tenant_id) is None:
            continue
        if is_tenant_purged is not None and is_tenant_purged(line.tenant_id):
            continue
        gateways.append(_gateway_xml(line))
    gw_block = "\n".join(gateways)
    ext_ip = _esc(settings.static_address) if settings.static_address else "auto-nat"
    ws_binding = f":{settings.ws_port}"
    if settings.sip_tls:
        tls_params = (
            '            <param name="tls" value="true"/>\n'
            '            <param name="tls-only" value="false"/>\n'
            f'            <param name="tls-sip-port" value="{settings.tls_port}"/>\n'
            f'            <param name="tls-cert-dir" value="{_esc(settings.sip_tls_cert_dir)}"/>\n'
            '            <param name="tls-version" value="tlsv1.2,tlsv1.3"/>\n'
            '            <param name="tls-verify-policy" value="none"/>\n'
        )
    else:
        tls_params = (
            '            <param name="tls" value="false"/>\n'
            f'            <param name="tls-sip-port" value="{settings.tls_port}"/>\n'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<document type="freeswitch/xml">\n'
        '  <section name="configuration">\n'
        '    <configuration name="sofia.conf" description="sofia Endpoint">\n'
        "      <profiles>\n"
        '        <profile name="internal">\n'
        "          <aliases/>\n"
        "          <gateways/>\n"
        "          <domains>\n"
        '            <domain name="all" alias="false" parse="false"/>\n'
        "          </domains>\n"
        "          <settings>\n"
        '            <param name="user-agent-string" value="LiwanOS"/>\n'
        '            <param name="dialplan" value="XML"/>\n'
        '            <param name="context" value="default"/>\n'
        '            <param name="sip-ip" value="auto"/>\n'
        '            <param name="rtp-ip" value="auto"/>\n'
        f'            <param name="ext-rtp-ip" value="{ext_ip}"/>\n'
        f'            <param name="ext-sip-ip" value="{ext_ip}"/>\n'
        '            <param name="sip-port" value="5080"/>\n'
        f'            <param name="ws-binding" value="{_esc(ws_binding)}"/>\n'
        '            <param name="accept-blind-reg" value="false"/>\n'
        '            <param name="accept-blind-auth" value="false"/>\n'
        '            <param name="auth-calls" value="true"/>\n'
        '            <param name="inbound-reg-force-matching-username" value="false"/>\n'
        '            <param name="multiple-registrations" value="false"/>\n'
        '            <param name="aggressive-nat-detection" value="true"/>\n'
        '            <param name="NDLB-received-in-nat-reg-contact" value="true"/>\n'
        '            <param name="rtp-timeout-sec" value="300"/>\n'
        '            <param name="rtp-hold-timeout-sec" value="1800"/>\n'
        '            <param name="inbound-codec-prefs" value="OPUS,PCMU,PCMA"/>\n'
        '            <param name="outbound-codec-prefs" value="OPUS,PCMU,PCMA"/>\n'
        '            <param name="inbound-codec-negotiation" value="generous"/>\n'
        '            <param name="dtmf-type" value="rfc2833"/>\n'
        '            <param name="challenge-realm" value="auto_to"/>\n'
        '            <param name="nonce-ttl" value="60"/>\n'
        '            <param name="manage-presence" value="false"/>\n'
        "          </settings>\n"
        "        </profile>\n"
        '        <profile name="external">\n'
        "          <aliases/>\n"
        "          <gateways>\n"
        f"{gw_block}\n"
        "          </gateways>\n"
        "          <domains>\n"
        '            <domain name="all" alias="false" parse="false"/>\n'
        "          </domains>\n"
        "          <settings>\n"
        '            <param name="user-agent-string" value="LiwanOS"/>\n'
        '            <param name="dialplan" value="XML"/>\n'
        '            <param name="context" value="public"/>\n'
        '            <param name="sip-ip" value="auto"/>\n'
        '            <param name="rtp-ip" value="auto"/>\n'
        f'            <param name="sip-port" value="{settings.sip_port}"/>\n'
        f"{tls_params}"
        f'            <param name="ext-sip-ip" value="{ext_ip}"/>\n'
        f'            <param name="ext-rtp-ip" value="{ext_ip}"/>\n'
        '            <param name="auth-calls" value="true"/>\n'
        '            <param name="apply-inbound-acl" value="liwan_ip_trunks"/>\n'
        '            <param name="accept-blind-reg" value="false"/>\n'
        '            <param name="accept-blind-auth" value="false"/>\n'
        '            <param name="aggressive-nat-detection" value="true"/>\n'
        '            <param name="rtp-timeout-sec" value="300"/>\n'
        '            <param name="rtp-hold-timeout-sec" value="1800"/>\n'
        '            <param name="inbound-codec-prefs" value="PCMU,PCMA,OPUS"/>\n'
        '            <param name="outbound-codec-prefs" value="PCMU,PCMA,OPUS"/>\n'
        '            <param name="inbound-codec-negotiation" value="generous"/>\n'
        '            <param name="dtmf-type" value="rfc2833"/>\n'
        '            <param name="manage-presence" value="false"/>\n'
        "          </settings>\n"
        "        </profile>\n"
        "      </profiles>\n"
        "    </configuration>\n"
        "  </section>\n"
        "</document>\n"
    )


def _default_resolve_host(host: str) -> list[str]:
    """Resolve IPv4 addresses for a provider hostname; fail closed (empty list) on DNS error."""
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET)
    except OSError:
        return []
    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if isinstance(addr, str) and addr not in ips:
            ips.append(addr)
    return ips


def _render_acl_config(
    *,
    settings: Settings,
    store: CellStore,
    resolve_host: Callable[[str], Sequence[str]] = _default_resolve_host,
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    esl_nodes = "\n".join(f'          <node type="allow" cidr="{cidr}"/>' for cidr in ESL_ALLOW_CIDRS)
    trunk_ips: set[str] = set()
    for line in store.list_active_gateways():
        if (
            line.mode != "a"
            or line.auth_method not in ("ip", "credentials")
            or not line.active
            or not line.provider_host
        ):
            continue
        if settings.tenants.by_tenant_id(line.tenant_id) is None:
            continue
        if is_tenant_purged is not None and is_tenant_purged(line.tenant_id):
            continue
        host = line.provider_host.strip()
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            for resolved in resolve_host(host):
                try:
                    trunk_ips.add(f"{ipaddress.IPv4Address(resolved.strip())}/32")
                except ValueError:
                    continue
        else:
            trunk_ips.add(f"{ip}/32")
    trunk_nodes = "\n".join(f'          <node type="allow" cidr="{_esc(cidr)}"/>' for cidr in sorted(trunk_ips))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<document type="freeswitch/xml">\n'
        '  <section name="configuration">\n'
        '    <configuration name="acl.conf" description="Network Lists">\n'
        "      <network-lists>\n"
        '        <list name="liwan_esl" default="deny">\n'
        f"{esl_nodes}\n"
        "        </list>\n"
        '        <list name="liwan_ip_trunks" default="deny">\n'
        f"{trunk_nodes}\n"
        "        </list>\n"
        "      </network-lists>\n"
        "    </configuration>\n"
        "  </section>\n"
        "</document>\n"
    )


def _callcenter_queue_xml(tenant: TenantConfig, queue: QueueRow) -> str:
    params = {
        "strategy": STRATEGIES[queue.strategy],
        "moh-sound": HOLD_MUSIC[queue.hold_music],
        "time-base-score": "system",
        "max-wait-time": str(queue.max_wait_seconds),
        "max-wait-time-with-no-agent": "0",
        "tier-rules-apply": "false",
        "discard-abandoned-after": str(ABANDONED_QUEUE_SECONDS),
        "abandoned-resume-allowed": "false",
    }
    body = "\n".join(f'          <param name="{name}" value="{_esc(value)}"/>' for name, value in params.items())
    return f'        <queue name="{_esc(queue_name(tenant, queue.queue_id))}">\n{body}\n        </queue>'


def _render_callcenter_config(
    *,
    settings: Settings,
    store: CellStore,
    is_tenant_purged: Callable[[str], bool] | None = None,
) -> str:
    """Every tenant's active queues. Agents and tiers are added over ESL, where their live status is known."""
    queues = [
        _callcenter_queue_xml(tenant, queue)
        for tenant in settings.tenants.all()
        if is_tenant_purged is None or not is_tenant_purged(tenant.tenant_id)
        for queue in store.list_queues(tenant.tenant_id)
        if queue.active
    ]
    queue_block = "\n".join(queues)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        '<document type="freeswitch/xml">\n'
        '  <section name="configuration">\n'
        '    <configuration name="callcenter.conf" description="CallCenter">\n'
        "      <settings/>\n"
        "      <queues>\n"
        f"{queue_block}\n"
        "      </queues>\n"
        "      <agents/>\n"
        "      <tiers/>\n"
        "    </configuration>\n"
        "  </section>\n"
        "</document>\n"
    )


def render_xml_curl(
    params: Mapping[str, str],
    *,
    settings: Settings,
    store: CellStore,
    clock: Callable[[], float] = time.time,
    resolve_host: Callable[[str], Sequence[str]] = _default_resolve_host,
    is_tenant_purged: Callable[[str], bool] | None = None,
    waiting_count: Callable[[str, int], int] = lambda _tenant_id, _queue_id: 0,
    sound_available: Callable[[str], bool] = lambda _path: False,
    callbacks=None,
    announcements=None,
) -> str:
    """Render one FreeSWITCH ``mod_xml_curl`` response document."""
    section = (params.get("section") or "").strip().lower()
    if section == "directory":
        return _render_directory(params, settings=settings, store=store, now=clock(), is_tenant_purged=is_tenant_purged)
    if section == "dialplan":
        private_hunt = (params.get("Hunt-Destination-Number") or "") in PRIVATE_DESTINATIONS | {QUEUE_ANNOUNCEMENT}
        context = ((params.get("Hunt-Context") if private_hunt else None)
                   or params.get("Caller-Context") or params.get("Hunt-Context") or "").strip()
        tenant = settings.tenants.by_context(context)
        domain = (params.get("variable_domain_name") or params.get("domain") or "").strip().lower()
        destination = params.get("Hunt-Destination-Number") if private_hunt else params.get("Caller-Destination-Number")
        if destination == QUEUE_ANNOUNCEMENT:
            if (announcements is None or tenant is None or domain != tenant.domain
                    or (is_tenant_purged is not None and is_tenant_purged(tenant.tenant_id))):
                return NOT_FOUND_XML
            return announcements.render_announcement(tenant, params)
        if (callbacks is not None and tenant is not None and domain == tenant.domain
                and (is_tenant_purged is None or not is_tenant_purged(tenant.tenant_id))):
            continuation = callbacks.render(tenant, params)
            if continuation is not None:
                return continuation
        return _render_dialplan(
            params,
            settings=settings,
            store=store,
            now=clock(),
            waiting_count=waiting_count,
            sound_available=sound_available,
            is_tenant_purged=is_tenant_purged,
        )
    if section == "configuration":
        key_value = (params.get("key_value") or "").strip().lower()
        if key_value == "sofia.conf":
            return _render_sofia_config(settings=settings, store=store, is_tenant_purged=is_tenant_purged)
        if key_value == "acl.conf":
            return _render_acl_config(
                settings=settings, store=store, resolve_host=resolve_host, is_tenant_purged=is_tenant_purged
            )
        if key_value == "callcenter.conf":
            return _render_callcenter_config(settings=settings, store=store, is_tenant_purged=is_tenant_purged)
    return NOT_FOUND_XML


def register_xml_curl_route(
    app: FastAPI,
    settings: Settings,
    store: CellStore,
    *,
    clock: Callable[[], float] = time.time,
    is_tenant_purged: Callable[[str], bool] | None = None,
    waiting_count: Callable[[str, int], int],
    sound_available: Callable[[str], bool],
    callbacks=None,
    announcements=None,
) -> None:
    """Mount the internal ``POST /fs/xml-curl`` route on ``app``."""

    @app.post("/fs/xml-curl")
    async def xml_curl(request: Request) -> Response:
        if not verify_xml_curl_secret(request.headers, settings.xml_curl_secret):
            raise HTTPException(status_code=401)
        raw_body = await request.body()
        params = dict(parse_qsl(raw_body.decode("utf-8", "replace"), keep_blank_values=True))
        xml = await run_in_threadpool(
            render_xml_curl,
            params,
            settings=settings,
            store=store,
            clock=clock,
            is_tenant_purged=is_tenant_purged,
            waiting_count=waiting_count,
            sound_available=sound_available,
            callbacks=callbacks,
            announcements=announcements,
        )
        return Response(content=xml, media_type=XML_MEDIA_TYPE)
