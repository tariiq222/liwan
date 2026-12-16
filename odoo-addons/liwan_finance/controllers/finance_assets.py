# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, http
from odoo.exceptions import MissingError
from odoo.http import request

from .analytic_support import distribution_values
from .common import (
    list_page,
    parse_choice,
    require_capability,
    require_finance_module,
    state_summary,
)
from .finance_partners import company_partners_domain
from .idempotency import delivery_id, idempotent, require_delivery_capability
from .write_support import company_records, require_state
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.posting_gate import (
    attempt,
    is_period_locked,
    period_locked,
)
from odoo.addons.liwan_finance.serializers.analytic import has_combined_keys
from odoo.addons.liwan_finance.serializers.asset import (
    CORRECT_ESTIMATE_FIELDS,
    dump_asset_detail,
    dump_assets,
    parse_asset_correct,
    parse_asset_create,
    parse_asset_dispose,
    parse_asset_reverse_line,
    parse_asset_update,
    parse_compute_depreciation,
    require_salvage_within_purchase,
)
from odoo.addons.liwan_finance.serializers.common import dump_day, dump_ref
from odoo.addons.liwan_finance.serializers.parsing import reject_unknown


def _find_asset(asset_id):
    asset = request.env['account.asset'].search(
        [('id', '=', asset_id), ('company_id', 'in', request.env.companies.ids)], limit=1,
    )
    if not asset:
        raise MissingError(request.env._('account.asset %(id)s does not exist', id=asset_id))
    require_finance_module('assets', asset.company_id)
    return asset


def _locked_lines_details(lines):
    """The ``details`` of a ``period_locked`` refusal naming the depreciation lines a lock date covers."""
    return {'lines': [{'asset_id': line.asset_id.id, 'line_id': line.id, 'date': dump_day(line.line_date)} for line in lines]}


def _guard_asset_delivery(body, asset=None, *_, **__):
    """The caller still has access to the asset returned by the stored answer."""
    result_id = delivery_id(body)
    if asset is None or asset.id != result_id:
        asset = _find_asset(result_id)
    else:
        require_finance_module('assets', asset.company_id)
    require_delivery_capability(asset.company_id, 'finance.assets.manage')


def _asset_values(parsed, company=None, *, stored_analytic=()):
    """ORM values of the parsed keys; related records are resolved in ``company`` (the session's for a creation)."""
    company = company or request.env.company
    values = {key: parsed[key] for key in ('name', 'code', 'purchase_value', 'salvage_value', 'date_start', 'note') if key in parsed}
    if 'profile_id' in parsed:
        values['profile_id'] = company_records(
            'account.asset.profile', [parsed['profile_id']], 'profile_id', [('company_id', '=', company.id)],
        ).id
    if 'partner_id' in parsed:
        values['partner_id'] = parsed['partner_id'] and company_records(
            'res.partner', [parsed['partner_id']], 'partner_id', company_partners_domain(company),
        ).id
    if 'opening_date' in parsed:
        values['liwan_opening_date'] = parsed['opening_date'] or False
    if 'analytic_distribution' in parsed:
        values['analytic_distribution'] = distribution_values(
            parsed['analytic_distribution'], 'analytic_distribution', company=company, stored=stored_analytic,
        )
    return values


def _normalize_distribution(distribution):
    return {str(key): float(percent) for key, percent in (distribution or {}).items()}


def _format_distribution(distribution):
    return ','.join(f'{key}:{distribution[key]:g}' for key in sorted(distribution, key=int))


def _asset_correction_diff(asset, values):
    """Return ``(sorted_changed_fields, before_after_entries)`` for a validated-asset correction."""
    changed = []
    entries = []
    for field in sorted(values):
        new = values[field]
        if field in ('name', 'code', 'note'):
            old = asset[field] or ''
            if old != new:
                changed.append(field)
                entries.append(f'{field}: {old[:40]}>{new[:40]}')
        elif field == 'partner_id':
            old = asset.partner_id.id or None
            norm_new = new or None
            if old != norm_new:
                changed.append(field)
                entries.append(f'{field}: {old or ""}>{norm_new or ""}')
        elif field == 'analytic_distribution':
            old_dist = _normalize_distribution(asset.analytic_distribution)
            new_dist = _normalize_distribution(new)
            if old_dist != new_dist:
                changed.append(field)
                entries.append(f'{field}: {_format_distribution(old_dist)}>{_format_distribution(new_dist)}')
        elif field == 'salvage_value':
            if asset.currency_id.compare_amounts(asset.salvage_value, new) != 0:
                changed.append(field)
                entries.append(f'{field}: {asset.salvage_value:.2f}>{new:.2f}')
        elif field == 'method':
            if asset.method != new:
                changed.append(field)
                entries.append(f'{field}: {asset.method}>{new}')
        elif field == 'method_number':
            if asset.method_number != new:
                changed.append(field)
                entries.append(f'{field}: {asset.method_number}>{new}')
        elif field == 'method_progress_factor':
            old_factor = asset.method_progress_factor or 0.0
            if abs(old_factor - new) > 1e-9:
                changed.append(field)
                entries.append(f'{field}: {old_factor:g}>{new:g}')
    return changed, entries


def _require_plain_asset_distribution(asset):
    if has_combined_keys(asset):
        raise ApiError(
            422, 'invalid',
            'analytic_distribution has combined keys that the API cannot rewrite',
            field='analytic_distribution',
        )


def _require_opening_date_manage(company):
    """Setting or changing an asset's opening date creates unposted opening entries and needs ``finance.setup.manage``."""
    if not request.env['liwan.access.service']._liwan_has_capability(
        request.env.user, 'finance.setup.manage', company=company,
    ):
        raise ApiError(403, 'forbidden', 'finance.setup.manage is required to set an asset opening date')


def _assets_domain(args, *, include_state=True):
    domain = [('company_id', 'in', request.env.companies.ids)]
    state = parse_choice(args.get('state'), request.env['account.asset']._fields['state'].get_values(request.env), 'state')
    if state and include_state:
        domain.append(('state', '=', state))
    if args.get('profile_id'):
        domain.append(('profile_id', '=', parse_positive_int(args['profile_id'], 'profile_id')))
    query = (args.get('q') or '').strip()
    if query:
        domain += ['|', ('name', 'ilike', query), ('code', 'ilike', query)]
    return domain


class FinanceAssetController(http.Controller):
    """Fixed assets over OCA account_asset_management: the asset, its profile and the depreciation board."""

    @http.route('/api/v1/finance/assets', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_assets(self, **_):
        """Fixed assets, filtered by ``state``, ``profile_id`` and ``q``."""
        require_capability('finance.assets.read')
        require_finance_module('assets')
        return list_page('account.asset', _assets_domain(request.httprequest.args), dump_assets)

    @http.route('/api/v1/finance/assets/summary', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def summary_assets(self, **_):
        """All tile counts for the list filters, independently of its selected state and page."""
        require_capability('finance.assets.read')
        require_finance_module('assets')
        args = request.httprequest.args
        return state_summary('account.asset', _assets_domain(args, include_state=False), ('draft', 'open', 'close'))

    @http.route('/api/v1/finance/assets/<int:asset_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_asset(self, asset_id, **_):
        """An asset with its depreciation board."""
        require_capability('finance.assets.read')
        return dump_asset_detail(_find_asset(asset_id))

    @http.route('/api/v1/finance/assets', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.assets.manage')
    def create_asset(self, **payload):
        """Create a draft asset on a profile, or return the first result for a repeated idempotency key."""
        require_finance_module('assets')
        return self._create_asset(**payload)

    @idempotent(guard=_guard_asset_delivery)
    def _create_asset(self, **payload):
        parsed = parse_asset_create(payload)
        if parsed.get('opening_date') is not None:
            _require_opening_date_manage(request.env.company)
        values = _asset_values(parsed)
        asset = attempt(lambda: request.env['account.asset'].create(values))
        request.env['liwan.finance.audit.event']._liwan_log('asset_created', asset, fields_written=tuple(values), outcome=asset.state)
        return request.make_json_response(dump_asset_detail(asset), status=201)

    @http.route('/api/v1/finance/assets/<int:asset_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_asset(self, asset_id, **payload):
        """Corrects a draft asset: the keys of a creation body, any of them. The profile (so the method) can change too.

        The acquisition line of the board follows the new value, salvage and start date. Setting or changing
        ``opening_date`` needs ``finance.setup.manage``. In ``refuse`` mode, a start date in a locked period on an
        ordinary asset is 422 ``period_locked``.
        """
        require_capability('finance.assets.manage')
        asset = _find_asset(asset_id)
        require_delivery_capability(asset.company_id, 'finance.assets.manage')
        require_state(asset, 'draft', 'not_draft')
        parsed = parse_asset_update(payload)
        if asset._liwan_is_bill_linked():
            for field in ('purchase_value', 'profile_id'):
                if field not in parsed:
                    continue
                if field == 'profile_id' and parsed[field] != asset.profile_id.id:
                    raise ApiError(
                        422, 'asset_linked_to_bill',
                        'profile_id cannot be changed on an asset linked to a vendor bill',
                        field='profile_id',
                    )
                if field == 'purchase_value' and asset.currency_id.compare_amounts(parsed[field], asset.purchase_value) != 0:
                    raise ApiError(
                        422, 'asset_linked_to_bill',
                        'purchase_value cannot be changed on an asset linked to a vendor bill',
                        field='purchase_value',
                    )
        if 'opening_date' in parsed and (parsed['opening_date'] or False) != asset.liwan_opening_date:
            _require_opening_date_manage(asset.company_id)
        if 'purchase_value' in parsed or 'salvage_value' in parsed:
            require_salvage_within_purchase(
                parsed.get('purchase_value', asset.purchase_value), parsed.get('salvage_value', asset.salvage_value),
            )
        if 'analytic_distribution' in parsed:
            _require_plain_asset_distribution(asset)
        values = _asset_values(parsed, asset.company_id, stored_analytic=(asset.analytic_distribution,))
        written = tuple(values)

        def change():
            asset.write(values)
            asset._liwan_sync_acquisition_line()

        attempt(change)
        request.env['liwan.finance.audit.event']._liwan_log('asset_changed', asset, fields_written=written, outcome=asset.state)
        return dump_asset_detail(asset)

    @http.route('/api/v1/finance/assets/<int:asset_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def delete_asset(self, asset_id, **_):
        """Removes a draft asset; OCA refuses any other (422 ``invalid``)."""
        require_capability('finance.assets.manage')
        asset = _find_asset(asset_id)
        require_state(asset, 'draft', 'not_draft')
        company = asset.company_id
        attempt(asset.unlink)
        request.env['liwan.finance.audit.event']._liwan_log(
            'asset_deleted', asset, fields_written=('unlink',), outcome='deleted', company=company,
        )
        return request.make_json_response('', status=204)

    @http.route('/api/v1/finance/assets/<int:asset_id>/validate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def validate_asset(self, asset_id, **_):
        """Runs the asset (draft to running) and computes its depreciation board."""
        require_capability('finance.assets.manage')
        asset = _find_asset(asset_id)
        if asset.state != 'draft':
            raise ApiError(422, 'not_draft', f'only a draft asset can be validated, it is {asset.state}')
        attempt(asset.validate)
        request.env['liwan.finance.audit.event']._liwan_log('asset_validated', asset, fields_written=('state',), outcome=asset.state)
        return dump_asset_detail(asset)

    @http.route('/api/v1/finance/assets/compute-depreciation', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def compute_depreciation(self, **payload):
        """Posts the entry of every running asset's due depreciation line up to ``date`` (not in the future).

        This is the OCA wizard's job, done with its ``_compute_entries`` (recompute triggers included) in the
        caller's rights: the wizard itself needs the full Accountant group. A line that cannot be posted
        refuses the whole request (422 ``invalid``): nothing is posted. A line due in a locked period is 422
        ``period_locked`` on ``date``, ``details.lines`` naming it.
        """
        require_capability('finance.assets.manage')
        require_finance_module('assets')
        day = parse_compute_depreciation(payload)['date']
        if day > fields.Date.context_today(request.env['account.asset']):
            raise ApiError(422, 'invalid', 'date must not be in the future', field='date')
        assets = request.env['account.asset'].search([('company_id', 'in', request.env.companies.ids), ('state', '=', 'open')])
        locked = assets._liwan_locked_due_lines(day)
        if locked:
            raise period_locked(field='date', details=_locked_lines_details(locked))
        move_ids, error_log = attempt(lambda: assets._compute_entries(day, check_triggers=True), day=day, company=assets.company_id)
        if error_log:
            raise ApiError(422, 'invalid', error_log.strip())
        moves = request.env['account.move'].browse(move_ids)
        for company in assets.company_id:
            request.env['liwan.finance.audit.event']._liwan_log(
                'asset_depreciation_computed', company, outcome=f'{len(moves.filtered(lambda move: move.company_id == company))} entries',
            )
        return {'date': dump_day(day), 'entries': [dump_ref(move) for move in moves]}

    @http.route('/api/v1/finance/assets/<int:asset_id>/dispose', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.assets.manage')
    def dispose_asset(self, asset_id, **payload):
        """Sells or scraps a running asset: the OCA removal wizard books the last depreciation up to the date, clears the
        asset and its accumulated depreciation, and books the proceeds and the gain or loss. The entry is posted.

        The gain account (``plus_account_id``) and loss account (``min_account_id``) default to the profile's; a missing one
        that the result needs is 422 ``invalid``. ``sale_value`` above zero needs ``sale_account_id`` (where the proceeds
        are debited: a bank, cash or receivable account). A repeated ``Idempotency-Key`` answers with the first result
        instead of booking a second removal.
        """
        asset = _find_asset(asset_id)
        return self._dispose_asset(asset, **payload)

    @idempotent(guard=_guard_asset_delivery)
    def _dispose_asset(self, asset, /, **payload):
        if asset.state not in ('open', 'close'):
            raise ApiError(422, 'invalid_state', f'only a running or fully depreciated asset can be disposed of, it is {asset.state}')
        parsed = parse_asset_dispose(payload)
        if is_period_locked(parsed['date_remove'], asset.profile_id.journal_id, company=asset.company_id):
            raise period_locked(field='date_remove')
        # The removal books the depreciation due up to its date first.
        locked = asset._liwan_locked_due_lines(parsed['date_remove'])
        if locked:
            raise period_locked(field='date_remove', details=_locked_lines_details(locked))
        accounts = {}
        for field, profile_field, wizard_field in (
            ('sale_account_id', None, 'account_sale_id'),
            ('plus_account_id', 'account_plus_value_id', 'account_plus_value_id'),
            ('min_account_id', 'account_min_value_id', 'account_min_value_id'),
        ):
            if field in parsed:
                accounts[wizard_field] = company_records(
                    'account.account', [parsed[field]], field, request.env['account.account']._check_company_domain(asset.company_id),
                ).id
            elif profile_field and asset.profile_id[profile_field]:
                accounts[wizard_field] = asset.profile_id[profile_field].id
        for field, wizard_field in (('min_account_id', 'account_min_value_id'), ('plus_account_id', 'account_plus_value_id')):
            if wizard_field not in accounts and (field == 'min_account_id' or parsed['sale_value']):
                raise ApiError(422, 'invalid', f'{field} is required: the profile names no account for it', field=field)
        early = asset.value_residual != (asset.salvage_value if asset.method in ('linear-limit', 'degr-limit') else 0)
        context = {'active_id': asset.id, 'active_ids': asset.ids, **({'early_removal': True} if early else {})}

        def dispose():
            wizard = request.env['account.asset.remove'].with_context(**context).create({
                'date_remove': parsed['date_remove'], 'sale_value': parsed['sale_value'], 'posting_regime': 'gain_loss_on_sale',
                'note': parsed.get('note') or False, **accounts,
            })
            wizard.remove()
            removal = asset.depreciation_line_ids.filtered(lambda line: line.type == 'remove').move_id
            removal.filtered(lambda move: move.state == 'draft').action_post()

        attempt(dispose, day=parsed['date_remove'], journal=asset.profile_id.journal_id, company=asset.company_id)
        request.env['liwan.finance.audit.event']._liwan_log('asset_disposed', asset, outcome=f'sold for {parsed["sale_value"]}')
        return dump_asset_detail(asset)

    @http.route('/api/v1/finance/assets/<int:asset_id>/correct', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.assets.manage')
    def correct_asset(self, asset_id, **payload):
        """Correct a validated (``open``) asset: metadata edits apply directly and estimate revisions spread prospectively.

        Estimate changes (``salvage_value``, ``method``, ``method_number``, ``method_progress_factor``) require a
        non-empty ``reason``, keep posted moves and opening entries immutable, respect ``locked_depreciation`` on
        ``asset.company_id``, and close the asset if remaining depreciable value reaches zero.
        """
        asset = _find_asset(asset_id)
        require_delivery_capability(asset.company_id, 'finance.assets.manage')
        return self._correct_asset(asset, **payload)

    @idempotent(guard=_guard_asset_delivery)
    def _correct_asset(self, asset, /, **payload):
        require_state(asset, 'open', 'invalid_state')
        parsed = parse_asset_correct(payload, bill_linked=asset._liwan_is_bill_linked())
        reason = parsed.pop('reason', '')
        if 'analytic_distribution' in parsed:
            _require_plain_asset_distribution(asset)
        values = _asset_values(parsed, asset.company_id, stored_analytic=(asset.analytic_distribution,))
        for field in ('method', 'method_number', 'method_progress_factor'):
            if field in parsed:
                values[field] = parsed[field]
        changed_fields, before_after = _asset_correction_diff(asset, values)
        if not changed_fields:
            return dump_asset_detail(asset)
        estimate_changed = bool(set(changed_fields) & CORRECT_ESTIMATE_FIELDS)
        if estimate_changed and not reason:
            raise ApiError(422, 'reason_required', 'reason is required when changing depreciation estimates', field='reason')
        if 'salvage_value' in values:
            require_salvage_within_purchase(asset.purchase_value, values['salvage_value'])
        changed_values = {key: values[key] for key in changed_fields}
        attempt(
            lambda: asset._liwan_apply_correction(changed_values, recompute=estimate_changed),
            company=asset.company_id,
        )
        if reason:
            asset.message_post(body=request.env._('Asset corrected: %(reason)s', reason=reason))
        request.env['liwan.finance.audit.event']._liwan_log(
            'asset_corrected',
            asset,
            fields_written=tuple(changed_fields),
            outcome='; '.join(before_after),
            company=asset.company_id,
        )
        return dump_asset_detail(asset)

    @http.route('/api/v1/finance/assets/<int:asset_id>/reset-to-draft', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.assets.manage')
    def reset_asset_to_draft(self, asset_id, **payload):
        """Return an open asset with zero posted depreciation entries back to draft."""
        asset = _find_asset(asset_id)
        require_delivery_capability(asset.company_id, 'finance.assets.manage')
        reject_unknown(payload, ())
        require_state(asset, 'open', 'invalid_state')
        if asset.liwan_opening_date:
            _require_opening_date_manage(asset.company_id)
        if asset._liwan_posted_depreciate_lines():
            raise ApiError(
                422, 'has_posted_depreciation',
                'cannot reset an asset to draft while it has posted depreciation entries',
            )
        attempt(asset._liwan_reset_to_draft, company=asset.company_id)
        request.env['liwan.finance.audit.event']._liwan_log(
            'asset_reset_to_draft',
            asset,
            fields_written=('state',),
            outcome='open>draft',
            company=asset.company_id,
        )
        return dump_asset_detail(asset)

    @http.route(
        '/api/v1/finance/assets/<int:asset_id>/lines/<int:line_id>/reverse',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.assets.manage')
    def reverse_asset_line(self, asset_id, line_id, **payload):
        """Reverse the latest open-period posted depreciation line via a balanced reversal journal entry."""
        asset = _find_asset(asset_id)
        require_delivery_capability(asset.company_id, 'finance.assets.manage')
        return self._reverse_asset_line(asset, line_id, **payload)

    @idempotent(guard=_guard_asset_delivery)
    def _reverse_asset_line(self, asset, line_id, /, **payload):
        if asset.state not in ('open', 'close'):
            raise ApiError(
                422, 'invalid_state',
                f'only a running or fully depreciated asset can reverse a depreciation line, it is {asset.state}',
            )
        parsed = parse_asset_reverse_line(payload)
        line = asset.depreciation_line_ids.filtered(lambda row: row.id == line_id)
        if not line:
            raise MissingError(request.env._('account.asset.line %(id)s does not exist', id=line_id))
        if line.type != 'depreciate' or not line.move_check or not line.move_id:
            raise ApiError(422, 'invalid_state', 'only a posted depreciation line can be reversed')
        posted = asset._liwan_posted_depreciate_lines()
        if not posted or posted[-1] != line:
            raise ApiError(422, 'not_latest_posted_line', 'only the latest posted depreciation line can be reversed')
        move = line.move_id
        reversal_date = parsed.get('date') or move.date
        today = fields.Date.context_today(asset)
        if reversal_date < move.date or reversal_date > today:
            raise ApiError(
                422, 'invalid',
                'reversal date must be on or after the depreciation entry date and not in the future',
                field='date',
            )
        if is_period_locked(move.date, move.journal_id, company=asset.company_id) or is_period_locked(
            line.line_date, asset.profile_id.journal_id, company=asset.company_id,
        ):
            raise period_locked(field='date')
        if is_period_locked(reversal_date, move.journal_id, company=asset.company_id):
            raise period_locked(field='date')
        reason = parsed.get('reason') or False
        line_date_str = dump_day(line.line_date)
        attempt(
            lambda: line._liwan_reverse_move(reversal_date, reason=reason),
            day=reversal_date, journal=move.journal_id, company=asset.company_id,
        )
        request.env['liwan.finance.audit.event']._liwan_log(
            'asset_line_reversed',
            asset,
            fields_written=('depreciation_line_ids',),
            outcome=f'line {line.id} ({line_date_str})>{dump_day(reversal_date)}',
            company=asset.company_id,
        )
        return dump_asset_detail(asset)
