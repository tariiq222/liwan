"""Strict personal call routing snapshots and call-bound timeout continuations."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from pbx_agent.destinations import TARGET_PATTERNS

ROUTING_CONTINUATION = "liwan_personal_no_answer"


class RoutingRevisionConflict(ValueError):
    """A routing revision was replayed with different content or superseded."""


class RoutingDestination(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["extension", "queue"]
    target: str

    @model_validator(mode="after")
    def valid_target(self):
        if not TARGET_PATTERNS[self.type].fullmatch(self.target):
            raise ValueError("invalid internal destination")
        return self


class ExtensionRoutingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    database: str
    company_id: StrictInt = Field(gt=0)
    revision: StrictInt = Field(gt=0)
    do_not_disturb: StrictBool
    ring_seconds: StrictInt = Field(ge=5, le=60)
    dnd_destination: RoutingDestination | None
    no_answer_destination: RoutingDestination | None

    def snapshot(self, tenant_id: str, extension: str):
        return ExtensionRoutingRow(tenant_id, extension, self)


@dataclass(frozen=True)
class ExtensionRoutingRow:
    tenant_id: str
    extension: str
    policy: ExtensionRoutingRequest

    @property
    def revision(self):
        return self.policy.revision

    @property
    def company_id(self):
        return self.policy.company_id

    @property
    def do_not_disturb(self):
        return self.policy.do_not_disturb


def validate_routing(store, row):
    """Validate every hop against active company membership, including queue exit cycles."""
    tenant, company = row.tenant_id, row.company_id
    if not store.destination_belongs_to_company(tenant, company_id=company, target_type="extension", target=row.extension):
        raise ValueError("routing extension must be active in the same company")

    completed = set()

    def walk(kind, target, path):
        node = kind, target
        if node in path:
            raise ValueError("internal routing cycle")
        if node in completed:
            return
        if not store.destination_belongs_to_company(tenant, company_id=company, target_type=kind, target=target):
            raise ValueError("destination must be active in the same company")
        if kind == "extension":
            policy = row if target == row.extension else store.get_extension_routing(tenant, extension=target)
            destinations = [] if policy is None else [policy.policy.dnd_destination, policy.policy.no_answer_destination]
            for destination in destinations:
                if destination:
                    walk(destination.type, destination.target, {*path, node})
        else:
            queue = store.get_queue(tenant, queue_id=int(target))
            if queue.no_answer_type in {"extension", "queue"}:
                walk(queue.no_answer_type, queue.no_answer_target, {*path, node})
        completed.add(node)

    walk("extension", row.extension, set())


def continuation_token(tenant, *, call_id, extension, company_id, destination, now, caller_answered=False):
    if not call_id:
        return None
    payload = json.dumps({"call": call_id, "extension": extension, "company": company_id,
                          "type": destination.type, "target": destination.target, "answered": caller_answered, "exp": int(now) + 180},
                         separators=(",", ":"), sort_keys=True).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    signature = hmac.new(tenant.reverse_key, b"personal-routing:" + body.encode(), hashlib.sha256).hexdigest()
    return body + "." + signature


def verify_continuation(tenant, token, *, call_id, now):
    try:
        body, signature = token.split(".")
        expected = hmac.new(tenant.reverse_key, b"personal-routing:" + body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if payload["call"] != call_id or not now < payload["exp"] <= now + 180:
            return None
        RoutingDestination(type=payload["type"], target=payload["target"])
        return payload
    except (ValueError, KeyError, TypeError):
        return None
