# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .telephony_call import _dt


def dump_line_number(row):
    """One DID row on a line, with the internal extension it routes to (if any)."""
    extension = row.extension_id
    return {
        'number': row.number,
        'extension': (
            {
                'id': extension.id,
                'number': extension.number,
                'userName': extension.user_id.name if extension.user_id else None,
            }
            if extension
            else None
        ),
    }


def dump_line(line):
    """The one wire shape of a line (packages/contracts/src/telephony/line.ts). No provider password exists here."""
    return {
        'id': line.id,
        'name': line.name,
        'kind': line.kind,
        'mode': line.mode,
        'authMethod': line.auth_method,
        'providerHost': line.provider_host or None,
        'providerPort': line.provider_port,
        'authUsername': line.auth_username or None,
        'numbers': [dump_line_number(row) for row in line.number_ids],
        'outboundFormat': line.outbound_format or None,
        'callerId': line.caller_id or None,
        'maxConcurrent': line.max_concurrent,
        'state': line.state,
        'stateDetail': line.state_detail or None,
        'lastTestedAt': _dt(line.last_tested_at),
        'isDefaultOutbound': bool(line.is_default_outbound),
    }


def dump_line_write(line, provisioning=None):
    """The response of a line create, patch, or credential rotation, carrying one-time gateway provisioning when minted."""
    return {**dump_line(line), 'provisioning': provisioning}


def dump_lines(lines):
    return [dump_line(line) for line in lines]
