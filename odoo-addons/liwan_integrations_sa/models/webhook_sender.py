# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one place that signs and sends an outbound event and touches the network (spec section 5).

``liwan.integration.webhook._liwan_open`` is the only method that opens a connection; every test patches it (or
the ``socket`` and ``http.client`` calls under it) and none reaches the network. A failure never leaves this module
as an exception: ``_liwan_send`` answers an ``Outcome`` whose ``error`` is a fixed class (``http_<status>``,
``timeout``, ``tls``, ``connect``, ``dns``, ``blocked_address``). The secret, the signature header and the body are
never logged.
"""
import hashlib
import hmac
import http.client
import ipaddress
import socket
import ssl
import threading
import time
import urllib.request
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from odoo import api, models

from .constants import (
    DNS_TIMEOUT_SECONDS,
    RESPONSE_CHUNK_BYTES,
    RESPONSE_READ_MAX_BYTES,
    SEND_TIMEOUT_SECONDS,
    SIGNATURE_HEADER,
    WEBHOOK_USER_AGENT,
)

# The fixed failure classes of the delivery log (``http_<status>`` is the other one).
TIMEOUT = 'timeout'
TLS = 'tls'
CONNECT = 'connect'
DNS = 'dns'
BLOCKED_ADDRESS = 'blocked_address'
# Why an address or a URL was refused (``AddressRefused.kind``).
INVALID = 'invalid'
BLOCKED = 'blocked'


class Target(NamedTuple):
    """The URL of an endpoint: an https URL with no user information, no fragment and a real host."""
    host: str
    port: int
    path: str
    literal: object


class Request(NamedTuple):
    """What ``_liwan_open`` is asked to do.

    ``address`` is the checked address the connection must go to (None through a proxy, which resolves the host
    itself); ``proxy`` is ``(host, port)`` of the allow-listing forward proxy or None.
    """
    host: str
    port: int
    path: str
    address: object
    proxy: object
    headers: dict
    body: bytes
    deadline: float


class Outcome(NamedTuple):
    """The result of one attempt."""
    delivered: bool
    http_status: object
    error: object
    duration_ms: int


REASON_URL = 'the URL is empty or holds a space or a control character'
REASON_SCHEME = 'the URL must start with https://'
REASON_USERINFO = 'the URL must not hold user information or a fragment'
REASON_HOST = 'the URL has no valid host'
REASON_PORT = 'the port must be 1 to 65535'
REASON_NAME = 'the host is not a valid public host name'
REASON_UNRESOLVED = 'the host does not resolve'
REASON_PRIVATE = 'the host resolves to a loopback, private, link-local, shared, multicast or reserved address'

NAT64 = ipaddress.IPv6Network('64:ff9b::/96')
IPV4_COMPATIBLE = ipaddress.IPv6Network('::/96')
HOST_LABEL_CHARS = frozenset('abcdefghijklmnopqrstuvwxyz0123456789-')
HOST_MAX = 253
LABEL_MAX = 63
PATH_SAFE = "/%:@!$&'()*+,;=-._~"
QUERY_SAFE = PATH_SAFE + '?'
DEFAULT_PORT = 443
PROXY_DEFAULT_PORT = 80


class AddressRefused(Exception):
    """The URL or its host breaks the rules of spec section 5; ``reason`` is a fixed short English text."""

    def __init__(self, reason, kind=BLOCKED):
        super().__init__(reason)
        self.reason = reason
        self.kind = kind


class SendFailure(Exception):
    """An attempt that did not deliver; ``error`` is the fixed class of the delivery log."""

    def __init__(self, error, http_status=None):
        super().__init__(error)
        self.error = error
        self.http_status = http_status


def unix_now():
    return int(time.time())


def signature_header(secrets, body, t):
    """``t=<unix>,v1=<hex>[,v1=<hex>]``: HMAC-SHA256(key = the whole secret, message = ``t.`` + the exact body bytes).

    ``secrets`` is the signing secrets, the newest first: a second ``v1`` is sent during a rotation overlap.
    """
    prefix = f'{t}.'.encode()
    digests = [hmac.new(secret.encode(), prefix + body, hashlib.sha256).hexdigest() for secret in secrets]
    return f't={t},' + ','.join(f'v1={digest}' for digest in digests)


def embedded_ipv4(address):
    """The IPv4 address an IPv6 address carries (mapped, 6to4, NAT64, IPv4-compatible), or None."""
    if address.version != 6:
        return None
    if address.ipv4_mapped:
        return address.ipv4_mapped
    if address.sixtofour:
        return address.sixtofour
    if address in NAT64 or address in IPV4_COMPATIBLE:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return None


def is_blocked(address):
    """Loopback, private, link-local, CGNAT, multicast, unspecified, reserved or cloud-metadata, IPv4 and IPv6 alike.

    Anything that is not a global unicast address is refused (this covers 169.254.169.254 and fd00:ec2::254), and an
    IPv6 address that carries an IPv4 address is judged by the IPv4 address it carries.
    """
    inner = embedded_ipv4(address)
    if inner is not None:
        return is_blocked(inner)
    if address.version == 6 and (address.teredo or address.is_site_local):
        return True
    return address.is_multicast or not address.is_global


def _host_name(host):
    """The ASCII form of a DNS name, or None when it is not a valid public-looking name."""
    try:
        name = host.encode('idna').decode('ascii')
    except UnicodeError:
        return None
    labels = name.split('.')
    valid = (
        len(name) <= HOST_MAX and len(labels) >= 2 and not labels[-1].isdigit()
        and all(
            0 < len(label) <= LABEL_MAX and set(label) <= HOST_LABEL_CHARS and not label.startswith('-')
            and not label.endswith('-') for label in labels
        )
    )
    return name if valid else None


def parse_url(url):
    """The ``Target`` of an endpoint URL, or ``AddressRefused``: ``https`` only, any port 1 to 65535, no user information,
    no fragment, a host name with a dot or a literal IP address. A literal address is judged here, a name when it resolves.
    """
    if not isinstance(url, str) or not url or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise AddressRefused(REASON_URL, INVALID)
    try:
        parts = urlsplit(url)
    except ValueError:
        raise AddressRefused(REASON_HOST, INVALID) from None
    if parts.scheme != 'https':
        raise AddressRefused(REASON_SCHEME, INVALID)
    if '@' in parts.netloc or '#' in url:
        raise AddressRefused(REASON_USERINFO, INVALID)
    host = parts.hostname
    if not host or '%' in host:
        raise AddressRefused(REASON_HOST, INVALID)
    try:
        port = parts.port
    except ValueError:
        raise AddressRefused(REASON_PORT, INVALID) from None
    if port == 0:
        raise AddressRefused(REASON_PORT, INVALID)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
        host = _host_name(host)
        if host is None:
            raise AddressRefused(REASON_NAME, INVALID) from None
    path = quote(parts.path or '/', safe=PATH_SAFE)
    if parts.query:
        path += '?' + quote(parts.query, safe=QUERY_SAFE)
    return Target(host if literal is None else str(literal), port or DEFAULT_PORT, path, literal)


def proxy_for(host):
    """``(host, port)`` of the forward proxy the environment names for an https call to ``host``, or None.

    The ``HTTPS_PROXY`` and ``NO_PROXY`` of the process, as ``requests`` reads them. Credentials in the proxy URL are
    ignored: the allow-listing proxy of the shared deployment takes none.
    """
    if urllib.request.proxy_bypass(host):
        return None
    value = urllib.request.getproxies().get('https')
    parts = urlsplit(value) if value else None
    if not parts or parts.scheme != 'http' or not parts.hostname:
        return None
    return parts.hostname, parts.port or PROXY_DEFAULT_PORT


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise SendFailure(TIMEOUT)
    return left


def resolve_bounded(host, port, timeout):
    """Every address ``host`` resolves to, or ``TimeoutError`` after ``timeout`` seconds.

    ``socket.getaddrinfo`` cannot be interrupted, so it runs on a daemon thread that is abandoned when the time is up
    (it ends by itself when the resolver answers). A resolver error is raised as it came.
    """
    answer = {}

    def lookup():
        try:
            answer['value'] = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as error:
            answer['error'] = error

    worker = threading.Thread(target=lookup, name='liwan-webhook-resolve', daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError
    if 'error' in answer:
        raise answer['error']
    return answer['value']


class Watchdog:
    """One wall-clock deadline for a whole attempt, enforced on the sockets it opens.

    A socket timeout restarts at every read, so a receiver that answers one byte just under it never times out. At the
    deadline this shuts down every watched socket, which wakes a blocked connect, TLS handshake or read; the caller then
    reports ``timeout`` whatever error the woken call raised (``expired``). A watched socket is shadowed by a duplicate
    of its descriptor, because TLS wrapping detaches the original object but keeps the connection.
    """

    def __init__(self, deadline):
        self.expired = False
        self._lock = threading.Lock()
        self._shadows = []
        self._timer = threading.Timer(max(deadline - time.monotonic(), 0), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def watch(self, sock):
        with self._lock:
            if self.expired:
                raise TimeoutError
            self._shadows.append(sock.dup())

    def _fire(self):
        with self._lock:
            self.expired = True
            for shadow in self._shadows:
                try:
                    shadow.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def stop(self):
        self._timer.cancel()
        with self._lock:
            for shadow in self._shadows:
                shadow.close()
            self._shadows = []


def failure_class(error):
    """The fixed failure class of an exception raised on the wire."""
    if isinstance(error, TimeoutError):
        return TIMEOUT
    if isinstance(error, ssl.SSLError):
        return TLS
    if isinstance(error, socket.gaierror):
        return DNS
    return CONNECT


class LiwanIntegrationWebhook(models.AbstractModel):
    """Signs an event body and sends it to an endpoint URL under the address rules of spec section 5."""
    _name = 'liwan.integration.webhook'
    _description = 'LiwanOS outbound event sender'
    _liwan_scope = 'global'

    # --- address rules ---

    @api.model
    def _liwan_resolve(self, host, port):
        """Every address (A and AAAA) ``host`` resolves to, as ``ipaddress`` objects; ``OSError`` when none or when the
        resolver does not answer within ``DNS_TIMEOUT_SECONDS`` (a lookup that late counts as an unresolved name)."""
        found = []
        for *_, sockaddr in resolve_bounded(host, port, DNS_TIMEOUT_SECONDS):
            address = ipaddress.ip_address(sockaddr[0].partition('%')[0])
            if address not in found:
                found.append(address)
        return found

    @api.model
    def _liwan_checked_addresses(self, target, proxy):
        """The addresses ``target`` resolves to, every one of them allowed, or ``AddressRefused``.

        Where a forward proxy carries the call and this process cannot resolve the name itself, the answer is empty:
        the proxy resolves the name and refuses a private range when it connects (``EGRESS_DENY_PRIVATE``).
        """
        if target.literal is not None:
            addresses = [target.literal]
        else:
            try:
                addresses = self._liwan_resolve(target.host, target.port)
            except OSError:
                addresses = []
            if not addresses:
                if proxy:
                    return []
                raise AddressRefused(REASON_UNRESOLVED, DNS)
        if any(is_blocked(address) for address in addresses):
            raise AddressRefused(REASON_PRIVATE)
        return addresses

    @api.model
    def _liwan_validate_url(self, url):
        """Raise ``AddressRefused`` unless ``url`` is an allowed endpoint URL right now (create and URL updates)."""
        target = parse_url(url)
        self._liwan_checked_addresses(target, proxy_for(target.host))

    # --- sending ---

    @api.model
    def _liwan_send(self, url, body, secrets):
        """One attempt: check the address, sign ``body`` (bytes) with a fresh ``t`` and POST it. Always an ``Outcome``."""
        started = time.monotonic()
        try:
            status = self._liwan_post(url, body, secrets, started + SEND_TIMEOUT_SECONDS)
        except SendFailure as failure:
            return Outcome(False, failure.http_status, failure.error, self._liwan_elapsed(started))
        duration = self._liwan_elapsed(started)
        if 200 <= status < 300:
            return Outcome(True, status, None, duration)
        return Outcome(False, status, f'http_{status}', duration)

    @api.model
    def _liwan_elapsed(self, started):
        return int((time.monotonic() - started) * 1000)

    @api.model
    def _liwan_post(self, url, body, secrets, deadline):
        """The HTTP status of the answer; ``SendFailure`` for anything that is not an HTTP answer."""
        try:
            target = parse_url(url)
            proxy = proxy_for(target.host)
            addresses = self._liwan_checked_addresses(target, proxy)
        except AddressRefused as refused:
            raise SendFailure(DNS if refused.kind == DNS else BLOCKED_ADDRESS) from None
        headers = {
            'Content-Type': 'application/json', 'User-Agent': WEBHOOK_USER_AGENT, 'Connection': 'close',
            SIGNATURE_HEADER: signature_header(secrets, body, unix_now()),
        }
        # Through a proxy there is no address to pin: the proxy connects by name and re-checks the destination.
        pinned = [None] if proxy else addresses
        for index, address in enumerate(pinned):
            request = Request(target.host, target.port, target.path, address, proxy, headers, body, deadline)
            try:
                status = self._liwan_open(request)
            except SendFailure as failure:
                if failure.error == CONNECT and index + 1 < len(pinned):
                    continue
                raise
            if not 100 <= status <= 599:
                raise SendFailure(CONNECT)
            return status
        raise SendFailure(CONNECT)

    @api.model
    def _liwan_open(self, request):
        """Open the connection, send the request and answer the HTTP status. The only method that touches the network.

        The connection goes to the checked ``request.address`` while the TLS handshake names the host (SNI) and the
        certificate is verified against it; the ``Host`` header is the original one. Redirects are never followed.
        The answer is read only up to a bound and discarded. The whole attempt, the TLS handshake and the answer
        included, ends at ``request.deadline`` (a ``Watchdog``), however slowly the receiver sends. Two phases cannot be
        cut: the name lookup of a forward proxy's own host and a connect to several addresses of it, each of which
        only gets the time that is left when it starts.
        """
        context = ssl.create_default_context()
        connection = None
        watchdog = Watchdog(request.deadline)
        try:
            connection = self._liwan_connection(request, context, watchdog)
            connection.request('POST', request.path, body=request.body, headers=request.headers)
            connection.sock.settimeout(_remaining(request.deadline))
            response = connection.getresponse()
            status = response.status
            _remaining(request.deadline)
            self._liwan_discard(connection, response, request.deadline)
            return status
        except SendFailure:
            raise
        except (OSError, http.client.HTTPException) as error:
            # A call woken by the watchdog fails with whatever error a closed socket gives: it is a timeout.
            raise SendFailure(TIMEOUT if watchdog.expired else failure_class(error)) from None
        finally:
            watchdog.stop()
            if connection is not None:
                connection.close()

    @api.model
    def _liwan_connection(self, request, context, watchdog):
        left = _remaining(request.deadline)
        if request.proxy:
            connection = http.client.HTTPSConnection(*request.proxy, timeout=left, context=context)
            connection.set_tunnel(request.host, request.port)
            # ``http.client`` opens the socket through this attribute: watch it before the tunnel and the handshake.
            connection._create_connection = self._liwan_watched_connect(watchdog)
            return connection
        connection = http.client.HTTPSConnection(request.host, request.port, timeout=left, context=context)
        sock = self._liwan_watched_connect(watchdog)((str(request.address), request.port), left)
        try:
            connection.sock = context.wrap_socket(sock, server_hostname=request.host)
        except BaseException:
            sock.close()
            raise
        return connection

    @api.model
    def _liwan_watched_connect(self, watchdog):
        def connect(address, timeout=None, source_address=None):
            sock = socket.create_connection(address, timeout=timeout, source_address=source_address)
            try:
                watchdog.watch(sock)
            except BaseException:
                sock.close()
                raise
            return sock
        return connect

    @api.model
    def _liwan_discard(self, connection, response, deadline):
        """Read and drop at most ``RESPONSE_READ_MAX_BYTES`` of the answer; the status line is what counts."""
        read = 0
        try:
            while read < RESPONSE_READ_MAX_BYTES:
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                connection.sock.settimeout(left)
                chunk = response.read1(RESPONSE_CHUNK_BYTES)
                if not chunk:
                    return
                read += len(chunk)
        except (OSError, http.client.HTTPException, AttributeError):
            return
