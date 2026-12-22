# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.credit_limit import (
    CREDIT_LIMIT_KEYS,
    CREDIT_LIMIT_MODE_VALUES,
    credit_limit_mode_for,
    default_credit_limit,
    validate_credit_limit_amount,
)
from odoo.addons.liwan_finance.models.finance_presets import (
    SECTOR_PRESETS,
    preset_matches,
)
from odoo.addons.liwan_finance.models.finance_settings import (
    AGE_KEY,
    CHOICE_KEYS,
    CHOICE_VALUES,
    MODULE_KEYS,
    NO_AGE_LIMIT,
)
from odoo.addons.liwan_finance.models.posting_policy import DEFAULTS
from odoo.addons.liwan_finance.serializers.payment_reminders import (
    REMINDER_KEYS,
    dump_payment_reminders,
    parse_payment_reminders,
)


def dump_sections(modules):
    """The on/off map of the optional sections, readable by any signed-in tenant member."""
    return {'modules': {key: modules[key] for key in MODULE_KEYS}}


def _controls(env, row):
    policies = {}
    by_kind = {item.kind: item for item in row.policy_ids}
    for key, kind in env['account.move']._liwan_policy_kinds().items():
        if kind.adapter and not kind.adapter(env, env.company):
            continue
        item = by_kind.get(key)
        values = dict(DEFAULTS)
        if item:
            process = item.process_id
            if process and row.company_id != env.company:
                # A branch can only refer to its own publication. A disabled section
                # may have no mirror of the latest revision until activation.
                process = process._liwan_local_process(env.company) if env['liwan.finance.settings']._liwan_module_enabled('approvals') else False
            values.update(segregation=item.segregation, approval=item.approval,
                          process_id=process.id if process else None, threshold=item.currency_id.round(item.threshold) + 0.0)
        if key == 'customer_invoice':
            values['invoice_date_on_post'] = item.invoice_date_on_post if item else 'keep'
        policies[key] = values
    age = row[AGE_KEY] if row else NO_AGE_LIMIT
    return {'payment_posting_mode': row.payment_posting_mode if row else 'immediate',
            AGE_KEY: age if age != NO_AGE_LIMIT else None, 'policy': policies}


def dump_settings(settings, modules, choices, revision, can_manage):
    """The settings wire shape; ``can_manage`` is whether the caller passes the authorization of a settings write."""
    env = settings.env
    local = settings._liwan_row(env.company)
    chain = settings._liwan_policy_chain(env.company) if local else local
    current = chain[:1]
    effective = chain[-1:]
    source = effective.company_id or env.company
    inherited = source != env.company
    pending = sum(len(docs.liwan_approval_request_id.filtered(lambda r: r.state == 'pending'))
                  for docs in current._liwan_bound_documents()) if current and can_manage else 0
    return {
        **dump_sections(modules),
        **{key: choices[key] for key in CHOICE_KEYS},
        'credit_limit_mode': credit_limit_mode_for(env.company, local),
        'account_default_credit_limit': default_credit_limit(env, env.company),
        **dump_payment_reminders(settings._liwan_source_row(env.company)),
        **_controls(env, effective),
        'pending_approval_count': pending,
        'scheduled_document_count': current.env['account.move'].search_count(
            current._liwan_periodic_domain(),
        ) if current and can_manage else 0,
        'policy_source': {'id': source.id, 'name': source.name},
        'policy_inherited': inherited,
        'policy_read_only': inherited or not can_manage,
        'effective_source_revision': effective._liwan_source_revision() if effective else (source.id << 31) + revision,
        'own_policy': _controls(env, current) if inherited and can_manage else None,
        'can_manage': can_manage,
        'revision': revision,
    }


def dump_presets(settings):
    """The sector presets: each as the values it would write and whether the settings already hold all of them."""
    items = []
    for key, preset in SECTOR_PRESETS.items():
        values = {name: value for name, value in preset.items() if name != 'policy'} if settings['policy_read_only'] else preset
        items.append({'key': key, 'values': values, 'matches': preset_matches(values, settings)})
    return {'items': items, 'total': len(items)}


def _parse_modules(raw):
    if not isinstance(raw, dict) or not raw:
        raise ApiError(422, 'invalid', 'modules must name the switches to change', field='modules')
    for key, value in raw.items():
        if key not in MODULE_KEYS:
            raise ApiError(422, 'invalid', f'modules.{key} is not a section of Finance', field=f'modules.{key}')
        if not isinstance(value, bool):
            raise ApiError(422, 'invalid', f'modules.{key} must be true or false', field=f'modules.{key}')
    return raw


def _parse_choice(key, raw):
    allowed = CHOICE_VALUES[key]
    if raw not in allowed:
        raise ApiError(
            422, 'invalid', f'{key} must be one of {", ".join(allowed)}',
            field=key,
        )
    return raw


def parse_settings_patch(payload, company=None):
    """Preserve null, zero and omitted age as three different inputs."""
    unknown = sorted(
        set(payload) - {'modules', 'revision', 'effective_source_revision', 'confirm_own', 'policy', AGE_KEY, *CHOICE_KEYS, *CREDIT_LIMIT_KEYS, *REMINDER_KEYS},
    )
    if unknown:
        raise ApiError(422, 'invalid', f'field {unknown[0]!r} is not accepted', field=unknown[0])
    revision = payload.get('revision')
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
    present_choices = [key for key in CHOICE_KEYS if key in payload]
    present_credit = [key for key in CREDIT_LIMIT_KEYS if key in payload]
    reminders = parse_payment_reminders(payload)
    if not {'modules', AGE_KEY, 'policy'} & payload.keys() and not present_choices and not present_credit and not reminders:
        raise ApiError(422, 'invalid', 'nothing to change')
    modules = _parse_modules(payload['modules']) if 'modules' in payload else None
    choices = {key: _parse_choice(key, payload[key]) for key in present_choices}
    credit_limit = {}
    if 'credit_limit_mode' in payload:
        raw_mode = payload['credit_limit_mode']
        if not isinstance(raw_mode, str) or raw_mode not in CREDIT_LIMIT_MODE_VALUES:
            raise ApiError(
                422, 'invalid', f'credit_limit_mode must be one of {", ".join(CREDIT_LIMIT_MODE_VALUES)}',
                field='credit_limit_mode',
            )
        credit_limit['credit_limit_mode'] = raw_mode
    if 'account_default_credit_limit' in payload:
        if not company:
            raise ApiError(422, 'invalid', 'company context is required', field='account_default_credit_limit')
        credit_limit['account_default_credit_limit'] = validate_credit_limit_amount(
            payload['account_default_credit_limit'], 'account_default_credit_limit', company.currency_id,
        )
    if AGE_KEY in payload:
        age = payload[AGE_KEY]
        if age is not None and (type(age) is not int or not 0 <= age <= 2147483647):
            raise ApiError(422, 'invalid', 'expected a nonnegative number of days or null', field=AGE_KEY)
        choices[AGE_KEY] = age if age is not None else NO_AGE_LIMIT
    source = payload.get('effective_source_revision')
    if 'effective_source_revision' in payload and (type(source) is not int or source < 0):
        raise ApiError(422, 'invalid', 'invalid source revision', field='effective_source_revision')
    confirm = payload.get('confirm_own', False)
    if not isinstance(confirm, bool) or ('confirm_own' in payload and choices.get('branch_policy') != 'own'):
        raise ApiError(422, 'invalid', 'confirm the branch policy change', field='confirm_own')
    if 'policy' in payload and not payload['policy']:
        raise ApiError(422, 'invalid', 'expected at least one policy change', field='policy')
    return {
        'revision': revision, 'modules': modules, 'choices': choices, 'policy': payload.get('policy'),
        'effective_source_revision': source, 'confirm_own': confirm, 'credit_limit': credit_limit or None,
        'reminders': reminders or None,
    }
