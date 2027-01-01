"""Read-only, operator-pinned proof for the one staging web selector.

prepared/<runId>/route-proof.json is a root-owned mode-0600 artifact bound to
the independent origin-policy.json, never hook input.
Its three artifact pairs pin command-generated, independently reviewed OpenShip
bytes and device/inode identities. This is deliberately not an Nginx parser.
The caller supplies only the already admitted guard.tenant['host'].
"""
from __future__ import annotations

import hashlib
import http.client
import io
import os
import re
import socket
import ssl
import time

from deploy.release.common import ReleaseError
from deploy.release.web_staging import _json
from deploy.shared.assets import HASH

REFUSED = 'web_route_probe_refused'
MAX_BODY = 2 * 1024 * 1024
TIMEOUT = 5
GENERATION_PATH = '/_nuxt/builds/latest.json'
APEX = 'stg.liwanos.com'


def _require(value):
    if not value:
        raise ReleaseError(REFUSED, 2)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def proof_directory(layout, run_id):
    """One trusted run-bound namespace for preparation, activation and recovery."""
    _require(type(run_id) is int and 0 < run_id < 2 ** 53)
    return layout.operator / 'prepared' / str(run_id)


def _hex(value):
    return type(value) is str and re.fullmatch('[a-f0-9]{64}', value) is not None


class _DeadlineReader(io.RawIOBase):
    def __init__(self, sock, deadline):
        self.sock, self.deadline = sock, deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        remaining = self.deadline - time.monotonic()
        _require(remaining > 0)
        self.sock.settimeout(remaining)
        return self.sock.recv_into(buffer)


class _ResponseSocket:
    def __init__(self, sock, deadline):
        self.sock, self.deadline = sock, deadline

    def makefile(self, mode):
        _require(mode == 'rb')
        return io.BufferedReader(_DeadlineReader(self.sock, self.deadline))


def _get(host, port, path, *, tls):
    """GET only, fixed loopback connection, verified host/SNI, no redirects/cookies.

    No proxy, DNS resolution of host, environment, authentication or URL override.
    A single deadline includes handshake, headers and bounded response body.
    """
    _require(port in (443, 18080, 18181, 18182) and tls == (port == 443)
             and re.fullmatch(r'[a-z0-9-]+\.stg\.liwanos\.com|stg\.liwanos\.com', host)
             and path.startswith('/') and re.fullmatch(r'/[a-zA-Z0-9_./-]+', path))
    deadline = time.monotonic() + TIMEOUT
    sock = socket.create_connection(('127.0.0.1', port), timeout=TIMEOUT)
    try:
        if tls:
            sock.settimeout(max(0.001, deadline - time.monotonic()))
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        remaining = deadline - time.monotonic()
        _require(remaining > 0)
        sock.settimeout(remaining)
        sock.sendall(('GET ' + path + ' HTTP/1.1\r\nHost: ' + host
                      + '\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n').encode('ascii'))
        response = http.client.HTTPResponse(_ResponseSocket(sock, deadline))
        try:
            response.begin()
            _require(response.status == 200 and not response.getheader('Location')
                     and response.getheader('Content-Encoding', 'identity') == 'identity'
                     and response.getheader('Set-Cookie') is None)
            length = response.getheader('Content-Length')
            _require(length is None or (length.isascii() and length.isdigit() and 0 < int(length) <= MAX_BODY))
            body = response.read(MAX_BODY + 1)
            _require(0 < len(body) <= MAX_BODY and (length is None or len(body) == int(length))
                     and time.monotonic() < deadline)
            return body
        finally:
            response.close()
    finally:
        sock.close()


class RouteProbe:
    """Read-only proofs for original, candidate and independent recovery.

    before/after include recovery health. recovery proves direct baseline+union;
    restored also proves active baseline+union. original is emergency direct-only;
    unexposed proves the unchanged original active route before any exposure.

    Fixed evidence fields: schemaVersion=1, host, artifacts (exact/apex/wildcard,
    each route/conf: sha256/device/inode), original/candidate (asset: path/sha256,
    generationSha256), unaffectedSha256. Assets are distinct immutable hashed
    Nuxt paths; generation hashes at GENERATION_PATH must differ. Missing proof
    refuses. `get` is an internal local-test transport seam, never job input.
    """
    def __init__(self, layout, host, *, run_id, get=_get):
        self.layout, self.host, self._get = layout, host, get
        self.proofs = proof_directory(layout, run_id)

    def _artifact(self, path, pin):
        _require(type(pin) is dict and set(pin) == {'sha256', 'device', 'inode'}
                 and _hex(pin['sha256']) and type(pin['device']) is int and pin['device'] >= 0
                 and type(pin['inode']) is int and pin['inode'] > 0)
        fd = self.layout.open(path)
        try:
            info = os.fstat(fd)
            _require((info.st_dev, info.st_ino) == (pin['device'], pin['inode']) and info.st_nlink == 1)
            raw = self.layout.read(path)
            again = self.layout.open(path)
            try:
                after = os.fstat(again)
                _require((after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                         == (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
            finally:
                os.close(again)
            _require(_sha(raw) == pin['sha256'])
            return raw
        finally:
            os.close(fd)

    def _artifacts(self, artifacts):
        _require(type(artifacts) is dict and set(artifacts) == {'exact', 'apex', 'wildcard'})
        identities = []
        for name, domain, target in (('exact', self.host, 'http://127.0.0.1:18180'),
                                     ('apex', APEX, 'http://127.0.0.1:18080'),
                                     ('wildcard', '*.' + APEX, 'http://127.0.0.1:18080')):
            pair = artifacts[name]
            _require(type(pair) is dict and set(pair) == {'route', 'conf'})
            # OpenShip domainSlug; suffixed collision resolution is deliberately
            # unsupported. Domain equality below binds this file to this host.
            stem = re.sub('-+', '-', re.sub('[^a-zA-Z0-9-]', '-', domain))
            folder = self.layout.path('/var/lib/openship/edge/sites-enabled')
            route_raw = self._artifact(folder / (stem + '.route.json'), pair['route'])
            identities.extend((route_raw, self._artifact(folder / (stem + '.conf'), pair['conf'])))
            route = _json(route_raw)
            expected = {'domain': domain, 'tls': True, 'terminatesTlsLocally': True, 'targetUrl': target,
                        'proxy': {'clientMaxBodySize': '256m', 'clientBodyTimeout': '600s',
                                  'proxyRequestBuffering': False, 'proxyReadTimeout': '600s', 'proxySendTimeout': '600s'},
                        'protection': None, 'edgePages': None}
            _require(route == expected and type(route['tls']) is bool and type(route['terminatesTlsLocally']) is bool
                     and type(route['proxy']['proxyRequestBuffering']) is bool)
        return identities

    def origin(self, policy):
        """Prove pinned original route/generation before candidate startup."""
        _require(type(policy) is dict and policy.get('host') == self.host
                 and _hex(policy.get('originalGenerationSha256')) and _hex(policy.get('unaffectedSha256')))
        identities = self._artifacts(policy['artifacts'])
        for port in (18080, 443):
            self._fingerprint(self.host, port, GENERATION_PATH, policy['originalGenerationSha256'])
        for port in (18080, 443):
            self._fingerprint('app.' + APEX, port, '/favicon.ico', policy['unaffectedSha256'])
        _require(self._artifacts(policy['artifacts']) == identities)

    def _observe(self):
        raw = self.layout.read(self.proofs / 'route-proof.json', mode=0o600, maximum=32768)
        proof = _json(raw)
        _require(type(proof) is dict and set(proof) == {'schemaVersion', 'host', 'artifacts',
                  'original', 'candidate', 'unaffectedSha256'}
                 and type(proof['schemaVersion']) is int and proof['schemaVersion'] == 1
                 and self.host == proof['host'] and type(self.host) is str
                 and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.stg\.liwanos\.com', self.host)
                 and '--' not in self.host
                 and self.host.split('.')[0] not in {'app', 'admin', 'restore', 'demo'}
                 and not self.host.startswith(('demo-', 'r-')) and _hex(proof['unaffectedSha256']))
        policy_raw = self.layout.read(self.layout.operator / 'origin-policy.json', mode=0o600, maximum=32768)
        policy = _json(policy_raw)
        _require(type(policy) is dict and policy.get('host') == self.host
                 and policy.get('artifacts') == proof['artifacts']
                 and policy.get('originalGenerationSha256') == proof['original']['generationSha256']
                 and policy.get('unaffectedSha256') == proof['unaffectedSha256'])
        identities = [raw, policy_raw, *self._artifacts(proof['artifacts'])]
        for name in ('original', 'candidate'):
            version = proof[name]
            _require(type(version) is dict and set(version) == {'asset', 'generationSha256'}
                     and _hex(version['generationSha256']))
            asset = version['asset']
            _require(type(asset) is dict and set(asset) == {'path', 'sha256'} and _hex(asset['sha256'])
                     and type(asset['path']) is str
                     and re.fullmatch(r'/_nuxt/[a-zA-Z0-9_.-]+\.js', asset['path'])
                     and HASH.fullmatch(asset['path'].rsplit('/', 1)[-1][:-3].rsplit('.', 1)[-1]))
        _require(proof['original']['generationSha256'] != proof['candidate']['generationSha256']
                 and proof['original']['asset']['path'] != proof['candidate']['asset']['path']
                 and proof['original']['asset']['sha256'] != proof['candidate']['asset']['sha256'])
        return proof, identities

    def _fingerprint(self, host, port, path, expected):
        body = self._get(host, port, path, tls=port == 443)
        _require(type(body) is bytes and 0 < len(body) <= MAX_BODY and _sha(body) == expected)

    def __call__(self, phase):
        try:
            _require(phase in ('before', 'after', 'recovery', 'restored', 'original', 'unexposed'))
            proof, identities = self._observe()
            origins = [('original', 18080, False)]
            if phase in ('before', 'after'):
                origins.append(('candidate', 18181, True))
            if phase in ('before', 'after', 'recovery', 'restored'):
                origins.append(('original', 18182, True))
            if phase not in ('recovery', 'original'):
                origins.append(('candidate' if phase == 'after' else 'original', 443,
                                phase in ('after', 'restored')))
            for name, port, retained in origins:
                version = proof[name]
                assets = ('original', 'candidate') if retained else (name,)
                for generation in assets:
                    asset = proof[generation]['asset']
                    self._fingerprint(self.host, port, asset['path'], asset['sha256'])
                self._fingerprint(self.host, port, GENERATION_PATH, version['generationSha256'])
            for port in ((18080,) if phase in ('recovery', 'original') else (18080, 443)):
                self._fingerprint('app.' + APEX, port, '/favicon.ico', proof['unaffectedSha256'])
            _require(self._observe() == (proof, identities))
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError,
                http.client.HTTPException, ReleaseError):
            raise ReleaseError(REFUSED, 2) from None
