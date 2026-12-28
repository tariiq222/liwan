# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Private attribution of an actual audit row to its verified support request."""
from dataclasses import dataclass, field

from odoo import api, fields, models
from odoo.http import request

from .support_visit import _refuse


@dataclass(frozen=True, slots=True)
class SupportAuditRequest:
    """Installed only after the HTTP gate admits this exact request."""
    visit_id: int
    worker_user_id: int
    database: str
    http_request: object = field(repr=False, compare=False)


class LiwanSupportVisitAudit(models.Model):
    _name = 'liwan.support.visit.audit'
    _description = 'Private support visit audit attribution'
    _liwan_scope = 'tenant'
    _order = 'id desc'

    visit_id = fields.Many2one('liwan.support.visit', required=True, index=True, ondelete='restrict')
    audit_model = fields.Char(required=True)
    audit_id = fields.Many2oneReference(model_field='audit_model', required=True)
    _event_unique = models.Constraint('UNIQUE(audit_model, audit_id)', 'An audit event has one support visit.')
    _event_positive = models.Constraint('CHECK(audit_id > 0)', 'An audit event must be persisted.')

    @api.model_create_multi
    def create(self, vals_list):
        _refuse()

    def write(self, vals):
        _refuse()

    def unlink(self):
        _refuse()

    @api.model
    def _liwan_bind_request(self, visit):
        """The successful HTTP gate binds its operator-read visit to this request."""
        visit.ensure_one()
        visit._liwan_require_operator()
        if (
            not request
            or not getattr(request, '_liwan_support_checked', False)
            or visit.entry_id != getattr(request, '_liwan_support_entry', None)
            or visit.worker_user_id.id != request.session.uid
            or visit.env.cr.dbname != request.env.cr.dbname
        ):
            _refuse()
        request._liwan_support_audit = SupportAuditRequest(
            visit.id, request.session.uid, request.env.cr.dbname, request._get_current_object(),
        )

    @api.model
    def _liwan_link_event(self, event):
        """Link the row just created by its owning logger, in that row's transaction.

        Ordinary ORM calls and user context never supply attribution. The original
        HTTP request remains bound during postcommit hooks too, so a refusal logger
        can create its event and attribution together on its own cursor.
        """
        proof = getattr(request, '_liwan_support_audit', None) if request else None
        if not isinstance(proof, SupportAuditRequest):
            return
        if (
            proof.http_request is not request._get_current_object()
            or proof.database != self.env.cr.dbname
            or event.env.cr is not self.env.cr
            or event.env.uid != proof.worker_user_id
            or self.env.uid != proof.worker_user_id
            or request.env.uid != proof.worker_user_id
            or request.session.uid != proof.worker_user_id
            or not getattr(event, '_liwan_support_audit_event', False)
            or len(event) != 1
            or not isinstance(event.id, int)
            or event.id <= 0
            or event.exists() != event
        ):
            _refuse()
        # Reuse the existing narrow operator environment. Neither customers nor
        # support users receive an ACL on this model or its linked private visit.
        visits = self.env['liwan.support.visit']._liwan_operator_visits()
        visits._liwan_require_operator()
        visit = visits.browse(proof.visit_id).exists()
        if not visit or visit.worker_user_id.id != proof.worker_user_id:
            _refuse()
        links = visits.env['liwan.support.visit.audit']
        if links.search_count([('audit_model', '=', event._name), ('audit_id', '=', event.id)]):
            _refuse()
        super(LiwanSupportVisitAudit, links).create([{
            'visit_id': visit.id, 'audit_model': event._name, 'audit_id': event.id,
        }])


class LiwanSupportAccessAudit(models.Model):
    _inherit = 'liwan.access.audit'
    _liwan_support_audit_event = True

    @api.model
    def _liwan_log(self, action, target, before=None, after=None, reason=None, actor=None, company=None):
        # A caught attribution error must not leave an apparently ordinary event.
        with self.env.cr.savepoint():
            event = super()._liwan_log(action, target, before=before, after=after, reason=reason, actor=actor, company=company)
            self.env['liwan.support.visit.audit']._liwan_link_event(event)
            return event
