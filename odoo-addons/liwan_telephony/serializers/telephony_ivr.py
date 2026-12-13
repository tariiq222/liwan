# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Explicit public wire shapes. Binary media is available only from the protected preview route."""
EMPTY_CONFIG = {'menus': [], 'bindings': [], 'closedPromptId': None}


def dump_prompt(prompt):
    return {'id': prompt.id, 'name': prompt.name, 'durationMs': prompt.duration_ms}


def dump_ivr_destination(row):
    if row.destination_type == 'menu':
        return {'type': 'menu', 'menuKey': row.target_menu_id.key}
    if row.destination_type == 'hangup':
        return {'type': 'hangup'}
    return {'type': row.destination_type, f'{row.destination_type}Id': row.extension_id.id if row.destination_type == 'extension' else row.queue_id.id}


def dump_ivr_config(snapshot):
    if not snapshot:
        return {'menus': [], 'bindings': [], 'closedPromptId': None}
    snapshot.ensure_one()
    return {
        'menus': [{
            'key': menu.key, 'name': menu.name, 'promptId': menu.prompt_id.id,
            'timeoutSeconds': menu.timeout_seconds, 'attempts': menu.attempts,
            'options': [{'digit': option.digit, 'destination': dump_ivr_destination(option)} for option in menu.option_ids],
            'fallback': dump_ivr_destination(menu),
        } for menu in snapshot.menu_ids],
        'bindings': [{'lineId': row.number_id.line_id.id, 'number': row.number_id.number, 'menuKey': row.menu_key} for row in snapshot.binding_ids],
        'closedPromptId': snapshot.closed_prompt_id.id or None,
    }


def dump_ivr(publication):
    return {
        'revision': publication.revision if publication else 0,
        'draft': dump_ivr_config(publication.draft_id) if publication else dict(EMPTY_CONFIG),
        'active': dump_ivr_config(publication.active_id) if publication else dict(EMPTY_CONFIG),
        'pending': bool(publication and publication.pending_id),
    }
