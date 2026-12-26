# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .access_service import ORDERS_APPROVE, SETTINGS_MANAGE
from .purchase_approval_constants import KIND
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# The operation scope of the settings right alone: what shows the settings manager the process of a company.
SETTINGS_SCOPE = (((SETTINGS_MANAGE,), 'all'),)


class PurchaseSettingsApproval(models.Model):
    """The approval process side of the Purchasing settings: the process the gate uses, and the policy that needs one."""

    _inherit = 'liwan.purchase.settings'

    @api.model
    def _liwan_governing_process(self):
        """The working company's published purchase approval process the caller may see, else an empty recordset."""
        return self.env['liwan.operation.process']._purchase_governing_process(self.env.company)

    @api.model
    def _liwan_process_by_company(self):
        """``{company: its published purchase process, or an empty recordset}`` for the root company and every active
        branch, by company id; None unless the caller holds ``purchase.settings.manage`` in all of them. A read-only
        branch is left out: nobody orders there, and it can be given neither a role nor a process.

        Each process is read in the session that proved the right: the record rules hide it in any other, and a hidden
        process would pass for a missing one.
        """
        processes = {}

        def holds(access, company):
            if not access._liwan_has_capability(access.env.user, SETTINGS_MANAGE, company=company):
                return False
            scoped = access.env['liwan.operation.process'].with_context(liwan_capability_scope=SETTINGS_SCOPE)
            processes[company] = scoped._purchase_governing_process(company)
            return True

        read_only = self.env['liwan.entitlement.service']._liwan_branches().filtered('read_only').company_id.filtered('active')
        if not self.env['liwan.access.service']._liwan_holds_in_every_branch(holds, leave_out=read_only):
            return None
        return dict(sorted(processes.items(), key=lambda item: item[0].id))

    def _liwan_blocked_companies(self):
        """``[{id, name, reason}]``: the companies whose orders cannot be approved, for want of a published process
        (``no_process``) or of a holder of ``purchase.orders.approve`` at one of its stages (``no_approver``); None unless
        the caller manages the settings in every company.
        """
        processes = self._liwan_process_by_company()
        if processes is None:
            return None
        blocked = []
        for company, process in processes.items():
            if not process:
                blocked.append({'id': company.id, 'name': company.name, 'reason': 'no_process'})
                continue
            # An order is sent in its own company's session, which knows no inherited approver.
            access = self.env['liwan.access.service'].with_company(company)
            if not process._purchase_decided_by(access._liwan_users_with_capability(company, ORDERS_APPROVE)):
                blocked.append({'id': company.id, 'name': company.name, 'reason': 'no_approver'})
        return blocked

    def _liwan_approval_wire(self):
        self.ensure_one()
        process = self._liwan_governing_process()
        blocked = self._liwan_blocked_companies()
        if not process:
            ready = False
        elif blocked is None or self.env.company.liwan_read_only:
            ready = process._purchase_ready()
        else:
            # Judged with the others already: the approvers of a company are read once.
            ready = self.env.company.id not in {company['id'] for company in blocked}
        return {
            'process': {'id': process.id, 'name': process.name} if process else None,
            'ready': ready,
            'blocked_companies': blocked,
        }

    def _liwan_validate_changes(self, changes):
        super()._liwan_validate_changes(changes)
        if changes.get('order_approval', 'off') == 'off':
            return
        processes = self._liwan_process_by_company()
        if processes is None:
            code = 'approval_branches_unverified'
            raise LiwanAccessRule(
                code, 'only a manager of the Purchasing settings in the root company and in every branch that is not read-only switches order approval on',
                field='order_approval', status=422,
            )
        missing = [{'id': company.id, 'name': company.name} for company, process in processes.items() if not process]
        if missing:
            code = 'approval_process_missing'
            raise LiwanAccessRule(
                code, 'order approval needs a published purchase approval process in every company',
                field='order_approval', status=422, details={'companies': missing},
            )

    def _liwan_create_default_process(self):
        """Create, configure and publish the default two-stage process of the working company, as the caller.

        403 ``forbidden`` unless the caller passes ``_liwan_can_manage``; 409 ``conflict`` when the company already has
        a published purchase approval process.
        """
        self.ensure_one()
        if not self._liwan_can_manage():
            code = 'forbidden'
            raise LiwanAccessRule(code, 'the Purchasing settings belong to the managers of the root company', status=403)
        if self._liwan_governing_process():
            code = 'conflict'
            raise LiwanAccessRule(code, 'the company already has a purchase approval process', status=409)
        processes = self.env['liwan.operation.process']
        values, steps = processes._purchase_default_process()
        process = processes.create({'name': values['name'], 'execution_kind': KIND})
        process.action_configure(0, values['name'], values['description'], KIND, steps, purpose=values['purpose'])
        process.action_publish(process.revision)
        return process
