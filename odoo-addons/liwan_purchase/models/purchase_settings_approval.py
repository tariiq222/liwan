# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .purchase_approval_constants import KIND
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class PurchaseSettingsApproval(models.Model):
    """The approval process side of the Purchasing settings: the process the gate uses, and the policy that needs one."""

    _inherit = 'liwan.purchase.settings'

    @api.model
    def _liwan_governing_process(self):
        """The working company's published purchase approval process the caller may see, else an empty recordset."""
        return self.env['liwan.operation.process']._purchase_governing_process(self.env.company)

    def _liwan_approval_wire(self):
        self.ensure_one()
        process = self._liwan_governing_process()
        return {
            'process': {'id': process.id, 'name': process.name} if process else None,
            'ready': bool(process) and process._purchase_ready(),
        }

    def _liwan_validate_changes(self, changes):
        super()._liwan_validate_changes(changes)
        if changes.get('order_approval', self.order_approval) != 'off' and not self._liwan_governing_process():
            code = 'approval_process_missing'
            raise LiwanAccessRule(
                code, 'order approval needs a published purchase approval process; create one first',
                field='order_approval', status=422,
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
