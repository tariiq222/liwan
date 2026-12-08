"""The stand-ins of the agent's tests: ARI, PostgreSQL pbx-db store, and the HTTP call to Odoo."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Sequence


class AriRequest(NamedTuple):
    """One call the agent made: the method, the path, the query parameters and the JSON body."""

    method: str
    path: str
    params: dict | None
    body: dict | None


class FakeAri:
    """Answers like ARI: the answer scripted for a ``(method, path)``, and 204 for every other request."""

    def __init__(self, answers: dict | None = None) -> None:
        self.answers = answers or {}
        self.requests: list[AriRequest] = []

    def __call__(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> tuple[int, object]:
        self.requests.append(AriRequest(method, path, params, body))
        return self.answers.get((method, path), (204, None))


class Recorder:
    """Stands in for the HTTP call: records every attempt and answers what the test told it to."""

    def __init__(self, answers: list) -> None:
        self.answers = answers
        self.calls: list[dict] = []

    def __call__(self, url, body, headers, timeout) -> int:
        self.calls.append({"url": url, "body": body, "headers": headers, "timeout": timeout})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakePbxStore:
    """In-memory stand-in for ``PostgresPbxStore`` that models atomic transactions and records calls."""

    def __init__(self, *, fail_on: set[str] | None = None) -> None:
        self.fail_on: set[str] = set(fail_on or ())
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.auths: dict[str, dict[str, str]] = {}
        self.aors: dict[str, dict[str, object]] = {}
        self.endpoints: dict[str, dict[str, object]] = {}
        self.identifies: dict[str, dict[str, object]] = {}
        self.registrations: dict[str, dict[str, object]] = {}
        self.inbound_routes: dict[str, dict[str, object]] = {}
        self.outbound_config: dict[int, dict[str, object]] = {}
        # The dialplan's policy is one row with a fixed id: a second write updates it, never adds another.
        self.recording_config: dict[int, dict[str, object]] = {}

    def _check_failure(self, op: str) -> None:
        if op in self.fail_on:
            from pbx_agent.pbx_db import PbxStoreError

            raise PbxStoreError("pbx database write failed")

    def upsert_extension_session(
        self,
        *,
        extension: str,
        auth_id: str,
        auth_username: str,
        password: str,
        auth_ids: Sequence[str],
        session_seconds: int,
        transport: str,
        context: str,
        from_domain: str,
        drop_auth_ids: Sequence[str] = (),
    ) -> None:
        payload: dict[str, object] = {
            "extension": extension,
            "auth_id": auth_id,
            "auth_username": auth_username,
            "password": password,
            "auth_ids": list(auth_ids),
            "session_seconds": session_seconds,
            "transport": transport,
            "context": context,
            "from_domain": from_domain,
            "drop_auth_ids": list(drop_auth_ids),
        }
        self.calls.append(("upsert_extension_session", payload))
        self._check_failure("upsert_extension_session")
        self.auths[auth_id] = {"auth_type": "userpass", "username": auth_username, "password": password}
        self.aors[extension] = {
            "max_contacts": 1,
            "remove_existing": "yes",
            "default_expiration": session_seconds,
            "maximum_expiration": session_seconds,
        }
        self.endpoints[extension] = {
            "transport": transport,
            "aors": extension,
            "auth": ",".join(auth_ids),
            "context": context,
            "from_domain": from_domain,
            "callerid": f"Extension {extension} <{extension}>",
        }
        for dropped in drop_auth_ids:
            self.auths.pop(dropped, None)

    def update_endpoint_auths(
        self,
        *,
        extension: str,
        auth_ids: Sequence[str],
        drop_auth_ids: Sequence[str],
    ) -> None:
        payload: dict[str, object] = {
            "extension": extension,
            "auth_ids": list(auth_ids),
            "drop_auth_ids": list(drop_auth_ids),
        }
        self.calls.append(("update_endpoint_auths", payload))
        self._check_failure("update_endpoint_auths")
        if extension in self.endpoints:
            self.endpoints[extension]["auth"] = ",".join(auth_ids)
        for dropped in drop_auth_ids:
            self.auths.pop(dropped, None)

    def delete_extension(
        self,
        *,
        extension: str,
        auth_ids: Sequence[str],
    ) -> None:
        payload: dict[str, object] = {"extension": extension, "auth_ids": list(auth_ids)}
        self.calls.append(("delete_extension", payload))
        self._check_failure("delete_extension")
        self.endpoints.pop(extension, None)
        self.aors.pop(extension, None)
        for auth_id in auth_ids:
            self.auths.pop(auth_id, None)
        prefix = f"{extension}_"
        for orphan in [key for key in self.auths if key.startswith(prefix)]:
            del self.auths[orphan]

    def upsert_recording_config(self, *, policy: str, announce: bool) -> None:
        payload: dict[str, object] = {"policy": policy, "announce": announce}
        self.calls.append(("upsert_recording_config", payload))
        self._check_failure("upsert_recording_config")
        self.recording_config[1] = payload

    def _remove_line_rows(self, line_id: int) -> None:
        endpoint = f"line_{line_id}"
        self.identifies.pop(f"line_{line_id}_id", None)
        self.registrations.pop(f"line_{line_id}_reg", None)
        self.endpoints.pop(endpoint, None)
        self.aors.pop(endpoint, None)
        self.auths.pop(f"line_{line_id}_auth", None)
        for did in [key for key, row in self.inbound_routes.items() if row["line_id"] == line_id]:
            del self.inbound_routes[did]
        if self.outbound_config.get(1, {}).get("endpoint") == endpoint:
            self.outbound_config.pop(1, None)

    def upsert_line(
        self,
        *,
        line_id: int,
        kind: str,
        mode: str,
        auth_method: str,
        provider_host: str | None,
        provider_port: int,
        auth_username: str | None,
        auth_password: str | None,
        outbound_format: str | None,
        caller_id: str | None,
        max_concurrent: int,
        active: bool,
        is_default_outbound: bool,
        sip_host: str,
        routes: Sequence[tuple[str, str]],
    ) -> None:
        payload: dict[str, object] = {
            "line_id": line_id,
            "kind": kind,
            "mode": mode,
            "auth_method": auth_method,
            "provider_host": provider_host,
            "provider_port": provider_port,
            "auth_username": auth_username,
            "auth_password": auth_password,
            "outbound_format": outbound_format,
            "caller_id": caller_id,
            "max_concurrent": max_concurrent,
            "active": active,
            "is_default_outbound": is_default_outbound,
            "sip_host": sip_host,
            "routes": list(routes),
        }
        self.calls.append(("upsert_line", payload))
        self._check_failure("upsert_line")
        if not active:
            self._remove_line_rows(line_id)
            return

        endpoint = f"line_{line_id}"
        auth_id = f"line_{line_id}_auth"
        aor_id = f"line_{line_id}"
        reg_id = f"line_{line_id}_reg"
        identify_id = f"line_{line_id}_id"
        if mode == "a" and auth_method == "credentials":
            if auth_password is not None:
                self.auths[auth_id] = {"auth_type": "userpass", "username": auth_username or "", "password": auth_password}
            elif auth_username is not None and auth_id in self.auths:
                self.auths[auth_id]["username"] = auth_username
            if provider_host:
                self.aors[aor_id] = {"contact": f"sip:{provider_host}:{provider_port}", "qualify_frequency": 60}
            else:
                self.aors.pop(aor_id, None)
            self.endpoints[endpoint] = {
                "transport": "transport-udp",
                "aors": aor_id,
                "auth": None,
                "outbound_auth": auth_id,
                "context": "from-trunk",
                "from_user": auth_username,
                "from_domain": provider_host,
                "identify_by": "ip",
            }
            if provider_host:
                self.identifies[identify_id] = {"endpoint": endpoint, "match": provider_host}
            else:
                self.identifies.pop(identify_id, None)
            if provider_host and auth_username:
                self.registrations[reg_id] = {
                    "outbound_auth": auth_id,
                    "server_uri": f"sip:{provider_host}:{provider_port}",
                    "client_uri": f"sip:{auth_username}@{provider_host}:{provider_port}",
                    "contact_user": caller_id or auth_username,
                    "endpoint": endpoint,
                }
            else:
                self.registrations.pop(reg_id, None)
        elif mode == "a" and auth_method == "ip":
            self.registrations.pop(reg_id, None)
            self.auths.pop(auth_id, None)
            if provider_host:
                self.aors[aor_id] = {"contact": f"sip:{provider_host}:{provider_port}", "qualify_frequency": 60}
            else:
                self.aors.pop(aor_id, None)
            self.endpoints[endpoint] = {
                "transport": "transport-udp",
                "aors": aor_id,
                "auth": None,
                "outbound_auth": None,
                "context": "from-trunk",
                "from_domain": provider_host,
                "identify_by": "ip",
            }
            if provider_host:
                self.identifies[identify_id] = {"endpoint": endpoint, "match": provider_host}
            else:
                self.identifies.pop(identify_id, None)
        else:
            self.registrations.pop(reg_id, None)
            self.identifies.pop(identify_id, None)
            if auth_password is not None:
                self.auths[auth_id] = {
                    "auth_type": "userpass",
                    "username": auth_username or endpoint,
                    "password": auth_password,
                }
            self.aors[aor_id] = {
                "max_contacts": 1,
                "remove_existing": "yes",
                "default_expiration": 120,
                "maximum_expiration": 120,
            }
            self.endpoints[endpoint] = {
                "transport": "transport-udp",
                "aors": aor_id,
                "auth": auth_id,
                "outbound_auth": None,
                "context": "from-trunk",
                "from_domain": sip_host,
                "dtmf_mode": "rfc4733",
                "allow_transfer": "yes",
            }

        for did in [key for key, row in self.inbound_routes.items() if row["line_id"] == line_id]:
            del self.inbound_routes[did]
        for did, ext in routes:
            self.inbound_routes[did] = {"line_id": line_id, "target_extension": ext}
        if is_default_outbound:
            self.outbound_config[1] = {
                "endpoint": endpoint,
                "caller_id": caller_id,
                "dial_prefix": outbound_format,
                "max_concurrent": max_concurrent,
            }
        elif self.outbound_config.get(1, {}).get("endpoint") == endpoint:
            self.outbound_config.pop(1, None)

    def close(self) -> None:
        self.calls.append(("close", {}))

    def delete_line(self, *, line_id: int) -> None:
        self.calls.append(("delete_line", {"line_id": line_id}))
        self._check_failure("delete_line")
        self._remove_line_rows(line_id)
