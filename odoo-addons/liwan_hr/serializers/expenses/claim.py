# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.attachment import dump_attachment
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_approval_service.serializers.operations import dump_request_steps

CLAIMS_ROUTE = '/api/v1/hr/expenses/claims'


def receipts_route(claim_id, line_id):
    return f'{CLAIMS_ROUTE}/{claim_id}/lines/{line_id}/attachments'


def receipts_of(lines):
    """``{line id: receipts}``: the binary attachments on ``lines``, in upload order."""
    attachments = lines.env['ir.attachment'].search(
        [('res_model', '=', lines._name), ('res_id', 'in', lines.ids), ('type', '=', 'binary')], order='id',
    )
    return {line.id: attachments.filtered(lambda attachment: attachment.res_id == line.id) for line in lines}


def dump_claim_summary(claim):
    return {
        'id': claim.id,
        'name': claim.name,
        'employee': ref(claim.employee_id),
        'date': claim.date.isoformat(),
        'state': claim.state,
        'funding': claim.funding,
        'custody': ref(claim.custody_id),
        'total': claim.total,
        'currency': claim.currency_id.name,
        'line_count': claim.line_count,
        'approval_mode': claim.approval_mode or None,
        'submitted_at': iso(claim.submitted_at),
        'revision': claim.revision,
    }


def _dump_line(claim, line, receipts):
    return {
        'id': line.id,
        'date': line.date.isoformat(),
        'category': ref(line.category_id),
        'description': line.description,
        'merchant': line.merchant or None,
        'amount': line.amount,
        'attachments': [dump_attachment(receipt, receipts_route(claim.id, line.id)) for receipt in receipts],
    }


def _dump_approval(claim, allowed):
    """How the claim is being approved; in ``process`` mode the steps and the review right come from its request."""
    if not claim.approval_mode:
        return None
    request = claim._liwan_approval_request()
    reviewing = bool(request) and request._operations_allowed_actions()['approve']
    return {
        'mode': claim.approval_mode,
        'request_id': request.id or None,
        'state': request.state or None,
        'can_review': reviewing if claim.approval_mode == 'process' else 'approve' in allowed,
        'steps': dump_request_steps(request) if request else [],
    }


def dump_claim(claim):
    """The whitelisted shape of one claim with its lines and receipts, and what the caller may do with it now."""
    allowed = claim._liwan_allowed_actions()
    receipts = receipts_of(claim.line_ids)
    return {
        **dump_claim_summary(claim),
        'lines': [_dump_line(claim, line, receipts[line.id]) for line in claim.line_ids],
        'approval': _dump_approval(claim, allowed),
        'decided_by': ref(claim.decided_by_id),
        'decided_at': iso(claim.decided_at),
        'refused_by': ref(claim.refused_by_id),
        'refused_at': iso(claim.refused_at),
        'refusal_reason': claim.refusal_reason or None,
        'allowed_actions': allowed,
        'finance': claim._liwan_finance_view(),
    }
