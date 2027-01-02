# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who a request comes from: the one reader of the visitor's address, for every limit that counts clients."""
import ipaddress
import os

# The visitor's address as the edge set it and the shared stack's guard relays it on the hops to Odoo that count clients.
CLIENT_ADDRESS_HEADER = 'X-Liwan-Client-Ip'
# The shared stack's Odoo container sets this variable to ``shared`` (``liwan_shared_dbselect`` reads it the same way; this
# addon does not depend on that one, so it reads the variable itself).
TENANCY_MODE_ENV = 'LIWAN_TENANCY_MODE'
SHARED_TENANCY = 'shared'
IPV6_BUCKET_PREFIX = 64


def through_guard():
    """Whether this Odoo runs on the shared stack, where every request comes through the platform's guard.

    The deployment decides it, never the request: a direct caller can send any ``Host`` or header it likes, so nothing
    in the request can say a guard was passed. Where it is not ``shared`` the header is never read.
    """
    return os.environ.get(TENANCY_MODE_ENV) == SHARED_TENANCY


def client_bucket(value):
    """The per-client bucket of the address ``value``, or None for anything that is not an address.

    An IPv4 address is its own bucket; an IPv6 address is bucketed by its /64 (one subscriber holds a whole /64, so
    its addresses must not each count as a client); an IPv4-mapped IPv6 address is the IPv4 address it carries.
    """
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if '%' in value:
        # A scoped address names an interface of the proxy, never a client.
        return None
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 4:
        return str(address)
    return str(ipaddress.ip_network((address, IPV6_BUCKET_PREFIX), strict=False).network_address)


def client_address(httprequest):
    """The client address of HTTPREQUEST, or the empty string when it has none.

    On the shared stack it is the ``X-Liwan-Client-Ip`` header: the edge (Caddy) sets it from the socket peer, and the
    guard relays a valid IP it receives from its trusted peer. Only a plain address counts; a missing or malformed one
    names no client, and the caller decides what that means. On every other deployment (dedicated, development) it is
    ``REMOTE_ADDR``, with Odoo's ``proxy_mode`` set by the operator so that the proxy's ``X-Forwarded-For`` applies, and
    the header is ignored whatever the request claims.
    """
    if not through_guard():
        return httprequest.environ.get('REMOTE_ADDR') or ''
    address = httprequest.headers.get(CLIENT_ADDRESS_HEADER) or ''
    return address if client_bucket(address) else ''
