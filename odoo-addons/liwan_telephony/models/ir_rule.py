# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

from .feature_registry import EVENTS_FEATURE, QUEUES_FEATURE
from .telephony_ivr import IVR_MODELS

# The machine identity the event route acts as. It holds the one capability its group backs and reads and writes the
# call of the company its event names, in every company it belongs to; it is nobody's person scope, so the person
# fence below never applies to it. The group is assignable to no role and its account is out of every access
# administrator's reach (models/access_service.py).
EVENTS_GROUP = 'liwan_telephony.group_telephony_events'


class LiwanTelephonyIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if model_name in ('liwan.telephony.report.schedule', 'liwan.telephony.report.attempt') and not self.env.su:
            service = self.env['liwan.access.service']
            use = service._liwan_operation_capability_company_ids('telephony.use')
            supervise = service._liwan_operation_capability_company_ids('telephony.supervise')
            entitlements = self.env['liwan.entitlement.service']
            features = all(entitlements._liwan_feature_included(key) for key in (EVENTS_FEATURE, QUEUES_FEATURE))
            return domain & Domain('company_id', 'in', list(set(use) & set(supervise)) if features else [])
        if model_name in IVR_MODELS and not self.env.su:
            return domain & Domain('company_id', 'in', self.env['liwan.access.service']._liwan_operation_capability_company_ids('telephony.manage'))
        if (model_name != 'liwan.telephony.call' or mode != 'read' or self.env.su
                or self.env.user.has_group('base.group_system') or self.env.user.has_group(EVENTS_GROUP)):
            return domain
        # A user's capability groups are unioned across every company they belong to, so the whole-log rule
        # (security/telephony_rules.xml) admits every call row of the working company once any one company grants the
        # capability. Recheck each branch in the company that grants it: the phone in the companies where the caller
        # may use it, and other users' calls only in the companies where the caller may read the whole log.
        service = self.env['liwan.access.service']
        use_companies = service._liwan_operation_capability_company_ids('telephony.use')
        read_all_companies = service._liwan_operation_capability_company_ids('telephony.calls.read_all')
        return domain & Domain('company_id', 'in', use_companies) & (
            Domain('user_id', '=', self.env.uid) | Domain('company_id', 'in', read_all_companies))
