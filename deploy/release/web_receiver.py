"""Read-only preparation for one operator-pinned internal staging web delivery.

No hook input is admitted. The host supplies reviewed evidence, audience, key,
Docker config and its persisted last accepted run ID independently. Returning a
payload neither activates a tenant nor issues/persists any approval or receipt.
The activation caller must recheck origin and freshness at its own commit point.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import queue
import re
import time
import threading
from typing import Callable
from urllib.parse import quote

from deploy.ci.lib import ci_gate
from . import web_delivery
from .common import ReleaseError
from .web_registry import Registry

INVALID = 'web_receiver_refused'
REPOSITORY = 'tariiq222/liwan'
WORKFLOW = '.github/workflows/staging-web-publish.yml'
WORKFLOW_API = 'actions/workflows/staging-web-publish.yml'
MAX_RESPONSE = 2 * 1024 * 1024
API_TIMEOUT = 30
# 6h publication job budget + 15m signature lifetime + 1h45m margin.
LOOKBACK = 8 * 60 * 60
ENDPOINT = re.compile(r'(?:git/ref/heads/main|actions/workflows/staging-web-publish\.yml'
    r'(?:/runs\?branch=main&created=%3E%3D[0-9TZ%ACF:-]+&per_page=100)?'
    r'|actions/runs/[1-9][0-9]*/attempts/1)')
IDENTITY = ('id', 'run_attempt', 'workflow_id', 'path', 'head_sha', 'head_branch',
            'event', 'created_at', 'run_started_at', 'repository', 'head_repository')


def _require(condition):
    if not condition:
        raise ValueError(INVALID)


def _positive(value):
    return type(value) is int and 0 < value <= web_delivery.MAX_SAFE


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


class Api:
    """Anonymous public-repository GET, fixed TLS origin, bounded, no redirects."""

    def __call__(self, endpoint):
        _require(type(endpoint) is str and ENDPOINT.fullmatch(endpoint))
        result = queue.Queue(maxsize=1)
        def fetch():
            try:
                result.put(self._request(endpoint))
            except Exception:
                result.put(ValueError(INVALID))
        # DNS resolution is not covered by socket timeouts. Bound the caller
        # independently as in proof.fetch; a stuck resolver thread is daemonized.
        threading.Thread(target=fetch, name='liwan-web-origin', daemon=True).start()
        try:
            value = result.get(timeout=API_TIMEOUT + 1)
        except queue.Empty:
            raise ValueError(INVALID) from None
        _require(not isinstance(value, Exception))
        return value

    def _request(self, endpoint):
        connection = None
        try:
            _require(type(endpoint) is str and ENDPOINT.fullmatch(endpoint))
            connection = http.client.HTTPSConnection('api.github.com', timeout=10)
            deadline = time.monotonic() + API_TIMEOUT
            connection.request('GET', f'/repos/{REPOSITORY}/{endpoint}', headers={
                'Accept': 'application/vnd.github+json', 'Accept-Encoding': 'identity',
                'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'liwan-web-receiver'})
            response = connection.getresponse()
            _require(response.status == 200 and response.getheader('Content-Encoding', 'identity') == 'identity'
                     and not response.getheader('Link'))
            length = response.getheader('Content-Length')
            _require(length is None or (re.fullmatch(r'[0-9]+', length)
                     and 0 < int(length) <= MAX_RESPONSE))
            raw = bytearray()
            while True:
                remaining = deadline - time.monotonic()
                _require(remaining > 0)
                if connection.sock is not None:
                    connection.sock.settimeout(min(10, remaining))
                block = response.read1(min(65536, MAX_RESPONSE + 1 - len(raw)))
                if not block:
                    break
                raw.extend(block)
                _require(len(raw) <= MAX_RESPONSE)
            _require(raw and (length is None or len(raw) == int(length)))
            return json.loads(raw, object_pairs_hook=_pairs,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError(INVALID)))
        except (ValueError, TypeError, OSError, http.client.HTTPException, RecursionError, UnicodeError):
            raise ValueError(INVALID) from None
        finally:
            if connection is not None:
                connection.close()


def _stamp(value):
    _require(type(value) is str and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value))
    return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())


def _identity(row, workflow_id, cutoff, observed_at):
    _require(type(row) is dict and all(_positive(row.get(k)) for k in ('id', 'run_attempt', 'workflow_id'))
             and row['workflow_id'] == workflow_id and row.get('path') == WORKFLOW
             and type(row.get('head_sha')) is str and re.fullmatch('[0-9a-f]{40}', row['head_sha'])
             and row.get('head_branch') == 'main' and type(row.get('event')) is str)
    _require(cutoff <= _stamp(row.get('created_at')) <= observed_at)
    for key in ('repository', 'head_repository'):
        repository = row.get(key)
        _require(type(repository) is dict and repository.get('full_name') == REPOSITORY
                 and repository.get('private') is False)


def _ready(row, sha, observed_at):
    _require(row['head_sha'] == sha and row['event'] == 'workflow_dispatch' and row['run_attempt'] == 1
             and _stamp(row['created_at']) <= _stamp(row.get('run_started_at')) <= observed_at)
    _require((row.get('status'), row.get('conclusion')) in {('in_progress', None), ('completed', 'success')})


def _observe(api, sha, listing_endpoint, cutoff, observed_at):
    main = api('git/ref/heads/main')
    _require(type(main) is dict and main.get('ref') == 'refs/heads/main' and type(main.get('object')) is dict
             and main['object'].get('type') == 'commit' and main['object'].get('sha') == sha)
    workflow = api(WORKFLOW_API)
    _require(type(workflow) is dict and _positive(workflow.get('id'))
             and workflow.get('path') == WORKFLOW and workflow.get('state') == 'active')
    rows, reason = ci_gate.read_list(api(listing_endpoint), 'workflow_runs', 'publisher run list')
    _require(reason is None and rows and len(rows) <= 100)
    seen_ids, seen_times = set(), set()
    for row in rows:
        _identity(row, workflow['id'], cutoff, observed_at)
        stamp = _stamp(row['created_at'])
        _require(row['id'] not in seen_ids and stamp not in seen_times)
        seen_ids.add(row['id'])
        seen_times.add(stamp)
    ordered = sorted(rows, key=lambda row: _stamp(row['created_at']))
    _require(all(older['id'] < newer['id'] for older, newer in zip(ordered, ordered[1:])))
    latest = ordered[-1]
    _ready(latest, sha, observed_at)
    attempt = api(f'actions/runs/{latest["id"]}/attempts/1')
    _identity(attempt, workflow['id'], cutoff, observed_at)
    _require(all(attempt.get(key) == latest.get(key) for key in IDENTITY))
    _ready(attempt, sha, observed_at)
    # A completed success cannot turn back into in_progress in one attempt.
    _require(latest['status'] != 'completed' or attempt['status'] == 'completed')
    return attempt


def receive_delivery(*, expected_evidence: dict, audience: str, public_key: Path,
                     docker_config: Path, now: Callable[[], int], last_run_id: int) -> dict:
    """Verify independent source/registry pins and fresh signature, return only payload."""
    try:
        _require(type(last_run_id) is int and 0 <= last_run_id <= web_delivery.MAX_SAFE)
        evidence = copy.deepcopy(expected_evidence)
        _require(type(evidence) is dict and type(evidence.get('source')) is dict)
        sha = evidence['source'].get('mainCommit')
        _require(type(sha) is str and re.fullmatch('[0-9a-f]{40}', sha) and sha != '0' * 40)
        observed_at = now()
        _require(_positive(observed_at) and observed_at > LOOKBACK)
        cutoff = observed_at - LOOKBACK
        encoded = quote(datetime.fromtimestamp(cutoff, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), safe='')
        endpoint = WORKFLOW_API + '/runs?branch=main&created=%3E%3D' + encoded + '&per_page=100'
        api = Api()
        initial = _observe(api, sha, endpoint, cutoff, observed_at)
        _require(initial['id'] > last_run_id)
        registry = Registry(docker_config)
        raw = registry.delivery(initial['id'])
        images = registry.images(initial['id'])
        _require(registry.images(initial['id']) == images)
        current = _observe(api, sha, endpoint, cutoff, observed_at)
        _require(all(current.get(key) == initial.get(key) for key in IDENTITY))
        _require(initial['status'] != 'completed' or current['status'] == 'completed')
        return web_delivery.verify_delivery(raw, public_key=public_key, expected_evidence=evidence,
            expected_images=images, audience=audience, run_id=initial['id'], now=now())
    except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError, UnicodeError,
            ReleaseError, http.client.HTTPException):
        raise ValueError(INVALID) from None
