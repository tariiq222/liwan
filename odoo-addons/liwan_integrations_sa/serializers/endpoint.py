# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso


def dump_endpoint(endpoint):
    """Whitelist one endpoint as `IntegrationEndpointSchema`; the secret never appears."""
    return {
        'id': endpoint.id,
        'company_id': endpoint.company_id.id,
        'name': endpoint.name,
        'url': endpoint.url,
        'event_types': list(endpoint.event_types),
        'active': endpoint.state == 'active',
        'state': endpoint.state,
        'consecutive_failures': endpoint.consecutive_failures,
        'last_success_at': iso(endpoint.last_success_at),
        'disabled_at': iso(endpoint.disabled_at),
    }


def dump_endpoint_with_secret(endpoint, secret):
    """`IntegrationEndpointWithSecretSchema`: the answer of create and rotate, the only one that carries the secret."""
    return {'endpoint': dump_endpoint(endpoint), 'secret': secret}


def dump_delivery(delivery):
    """Whitelist one log row as `IntegrationDeliverySchema`: a fixed error class and numbers, never response bytes."""
    return {
        'id': delivery.id,
        'event_id': delivery.event_uuid,
        'endpoint_id': delivery.endpoint_id.id,
        'event_type': delivery.event_type,
        'attempt': delivery.attempt,
        'manual': delivery.manual,
        'attempted_at': iso(delivery.attempted_at),
        'status': delivery.status,
        'http_status': delivery.http_status or None,
        'duration_ms': delivery.duration_ms,
        'error': delivery.error or None,
        'next_attempt_at': iso(delivery.next_attempt_at),
    }


def dump_event_type(definition):
    """One registered event type the tenant may subscribe to."""
    return {'type': definition['type'], 'owner': definition['owner']}
