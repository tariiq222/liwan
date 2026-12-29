# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The state changes of an opportunity: sale, loss, reopening, reassignment and the bell.

Every method taking a ``user`` judges that actor: only the agent of the opportunity, or a
holder of ``crm.leads.assign``, may change it. Writes that assign an agent never send the
stock assignment mail (``mail_auto_subscribe_no_notify``): LiwanOS tells the agent through
the bell instead.

Two extension points serve an application that sells by order (the Sales bridge): ``_liwan_win_with_amount`` wins an
opportunity for an amount with no package, and ``_liwan_win_by_order`` / ``_liwan_can_quote`` say, as the opportunity shape's
``win_by_order`` and ``can_quote``, that an order wins now (``_liwan_mark_won`` then refuses with 409 ``crm_win_by_order``)
and whether the caller may write it. CRM names no other application.
"""
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import UserError

from .visibility import ASSIGN_CAPABILITY
from odoo.addons.liwan_api.controllers.common import ApiError

APPROVE_DISCOUNT = 'crm.discount.approve'
CLEARED_FOLLOW_UP = {'liwan_next_call_at': False, 'liwan_needs_manager': False}


class CrmLeadFlow(models.Model):
    _inherit = 'crm.lead'

    def _liwan_visibility(self):
        return self.env['liwan.crm.visibility']

    def _liwan_require_open(self):
        """409 unless the opportunity is still pending (neither won nor lost)."""
        if not self.active or self.won_status != 'pending':
            raise ApiError(409, 'conflict', 'the opportunity is closed')

    def _liwan_require_assigner(self, user):
        if not self._liwan_visibility()._liwan_can_assign(user, self.company_id):
            raise ApiError(403, 'forbidden', f'{ASSIGN_CAPABILITY} capability is required')

    def _liwan_package_price(self, package):
        """The unit price of ``package`` as typed on the product, in this opportunity's company (plan D6)."""
        return self.env['liwan.products.service']._liwan_price(package, company=self.company_id)['unit_price']

    def _liwan_discount(self, list_price, final_price, declared_percent, user):
        """The discount the sale grants, derived from the prices alone, after the company's policy.

        A declared percentage must equal it (rounded to two decimals): the stored discount is one
        fact, the difference between the package price and the final price. ``None`` declares nothing.
        """
        discount = round((list_price - final_price) * 100 / list_price, 2) if final_price < list_price else 0
        if declared_percent is not None and round(declared_percent, 2) != discount:
            raise ApiError(422, 'invalid', 'the discount does not match the prices', field='discount_percent')
        if final_price > list_price:
            self._liwan_check_price_above_list(user)
        if not discount:
            return 0
        settings = self.env['liwan.crm.settings'].with_company(self.company_id)._liwan_effective()
        if not settings['discount_allowed']:
            raise ApiError(422, 'invalid', 'discounts are not allowed', field='discount_percent')
        if discount > settings['discount_max_percent']:
            service = self.env['liwan.access.service']
            service._liwan_require_decider()
            if not service._liwan_has_capability(user, APPROVE_DISCOUNT, company=self.company_id):
                raise ApiError(403, 'forbidden', f'{APPROVE_DISCOUNT} capability is required')
        return discount

    def _liwan_check_price_above_list(self, user):
        """A sale above the package price follows the company's policy: refused, a manager decision, or open."""
        policy = self.env['liwan.crm.settings'].with_company(self.company_id)._liwan_effective()['price_above_list']
        if policy == 'managers':
            self.env['liwan.access.service']._liwan_require_decider()
        if policy == 'forbid' or (policy == 'managers' and not self.env['liwan.access.service']._liwan_has_capability(
            user, APPROVE_DISCOUNT, company=self.company_id,
        )):
            raise ApiError(
                422, 'invalid', 'the final price is above the package price', field='final_price',
                details={'reason': f'crm_price_above_list_{policy}'},
            )

    def _liwan_mark_won(self, package, final_price, discount_percent, user, customer_id=None, create_new=False):
        """Sell ``package`` at ``final_price``: won stage, prices set, follow-up cleared, and the lead linked to a
        customer at the latest now (``_liwan_link_customer``: the one named, a new one, or one made from the lead)."""
        self.ensure_one()
        if self._liwan_win_by_order():
            raise ApiError(409, 'conflict', 'this opportunity is won with an order', details={'reason': 'crm_win_by_order'})
        self._liwan_visibility()._liwan_check_write(self, user)
        self._liwan_require_open()
        list_price = self._liwan_package_price(package)
        discount = self._liwan_discount(list_price, final_price, discount_percent, user)
        self._liwan_link_on_win(customer_id, create_new)
        self.write({
            'liwan_package_id': package.id,
            'liwan_list_price': list_price,
            'liwan_discount_percent': discount,
            'liwan_final_price': final_price,
            'liwan_recycle_at': False,
            **CLEARED_FOLLOW_UP,
        })
        self.action_set_won()

    @api.model
    def _liwan_win_by_order(self):
        """Whether opportunities are won with an order instead of a package: ``False`` here. An application that sells by
        order answers ``True`` while it does. Then the package win is refused (``_liwan_mark_won``) and the opportunity
        page steps its package form aside. A tenant fact, never the caller's rights: see ``_liwan_can_quote``."""
        return False

    @api.model
    def _liwan_can_quote(self):
        """Whether the caller may write what wins an opportunity by order (a quotation): ``False`` here. Only meaningful
        while ``_liwan_win_by_order`` is true; the page tells a caller who cannot to ask someone who can."""
        return False

    @api.model
    def _liwan_win_shape(self):
        """The two answers above as the opportunity wire shape carries them, read once for a whole list."""
        by_order = self._liwan_win_by_order()
        return {'win_by_order': by_order, 'can_quote': by_order and self._liwan_can_quote()}

    def _liwan_win_with_amount(self, amount):
        """Win this opportunity for ``amount`` (in the company's currency) instead of a package: the extension point of an
        application that sells by order (the order is the sale, so no package, list price or discount stays on the record).

        The caller has authorised the sale elsewhere, so no user is judged and no customer is linked. A pending
        opportunity is closed as won with ``amount`` as its final price and loses its follow-up (``UserError`` when the
        company has no won stage). A won one only takes the new ``amount``, and any package sale it carried is cleared
        with it. A lost or archived opportunity is left as it is. Returns whether it is won afterwards.
        """
        self.ensure_one()
        if not self.active or self.won_status == 'lost':
            return False
        pending = self.won_status == 'pending'
        if pending and not self.env['crm.stage'].search_count([('is_won', '=', True)], limit=1):
            raise UserError(self.env._('There is no won stage to close the opportunity in.'))
        self.write({
            'liwan_final_price': amount,
            'liwan_package_id': False,
            'liwan_list_price': 0,
            'liwan_discount_percent': 0,
            **({'liwan_recycle_at': False, **CLEARED_FOLLOW_UP} if pending else {}),
        })
        if pending:
            self.action_set_won()
        return True

    def _liwan_link_on_win(self, customer_id, create_new):
        """A win never relinks a linked lead: one linked to a customer the caller cannot see keeps it, untouched and
        unnamed, when the request makes no customer choice. A choice is still 409 ``already_linked``
        (``_liwan_link_customer``), before anything is written."""
        keeps_hidden = customer_id is None and not create_new and self.env['liwan.customers.service']._liwan_is_hidden(
            self.partner_id,
        )
        if not keeps_hidden:
            self._liwan_link_customer(customer_id, create_new)

    def _liwan_close_lost(self, reason):
        """Close as lost with ``reason`` (may be empty), clearing the pending follow-up."""
        self.ensure_one()
        self._liwan_require_open()
        self.write({'liwan_recycle_at': False, **CLEARED_FOLLOW_UP})
        self.action_set_lost(lost_reason_id=reason.id)

    def _liwan_mark_lost(self, reason, user):
        self.ensure_one()
        self._liwan_visibility()._liwan_check_write(self, user)
        self._liwan_close_lost(reason)

    def _liwan_release_agent(self):
        """Take the opportunities back from their agents, to the pool until the distribution assigns them.

        The company is kept as it is: stock blanks the company of an opportunity left without an
        assignee when its team has no company, or when it has no team and no partner of that company.
        It is not written with the agent, because that write also judges the stored customer and team,
        and fails an opportunity whose customer has moved to another company since.
        """
        with self.env.protecting([self._fields['company_id']], self):
            self.with_context(mail_auto_subscribe_no_notify=True).write({'user_id': False})

    def _liwan_first_stage(self):
        """The stage a new or restarted opportunity starts in: the company's chosen start stage when
        it picked one, else the seeded "new" stage while active and then the first open stage by
        sequence — the same rule the setting leaves in place by default."""
        stage = self.env['liwan.crm.settings']._liwan_chosen_start_stage()
        if stage.active and not stage.is_won:
            return stage
        new = self.env.ref('liwan_crm.stage_new', raise_if_not_found=False)
        if new and new.active and not new.is_won:
            return new
        return self.env['crm.stage'].search([('is_won', '=', False)], limit=1)

    def _liwan_reset_followup_values(self):
        """A fresh sales request stays due through restart or reassignment until an actual call is recorded."""
        self.ensure_one()
        values = dict(CLEARED_FOLLOW_UP)
        if self.liwan_sales_hot:
            now = fields.Datetime.now()
            values['liwan_next_call_at'] = min(self.liwan_next_call_at, now) if self.liwan_next_call_at else now
        return values

    def _liwan_restart(self, cycles=0):
        """Back to the first stage with a fresh attempt count, for the same agent when still eligible.

        An agent who can no longer take opportunities releases it to the current distribution.
        """
        self.ensure_one()
        agent = self.user_id
        if not self.active:
            self._liwan_unarchive()
        self.with_context(mail_auto_subscribe_no_notify=True).write({
            'stage_id': self._liwan_first_stage().id,
            'liwan_cycle': self.liwan_cycle + cycles,
            'liwan_attempt_count': 0,
            'liwan_recycle_at': False,
            **self._liwan_reset_followup_values(),
        })
        distribution = self.env['liwan.crm.distribution']
        if agent in distribution._liwan_eligible_agents(self.company_id):
            self._liwan_notify_assigned()
        else:
            self._liwan_release_agent()
            distribution._liwan_assign(self)

    def _liwan_unarchive(self):
        """Unarchive; 422 ``duplicate_phone`` when another open opportunity holds the phone since it was closed."""
        try:
            with self.env.cr.savepoint():
                self.action_unarchive()
                self.env.flush_all()
        except UniqueViolation as error:
            if not self._liwan_is_duplicate_phone(error):
                raise
            raise self._liwan_duplicate_phone_error() from None

    def _liwan_reopen(self, user):
        """Reopen a lost opportunity, or the cycle of one waiting for a manager's decision."""
        self.ensure_one()
        self._liwan_require_assigner(user)
        if self.won_status == 'won' or (self.active and not self.liwan_needs_manager):
            raise ApiError(409, 'conflict', 'only a lost or flagged opportunity can be reopened')
        self._liwan_restart()

    def _liwan_reassign(self, agent, user):
        """Hand the opportunity to ``agent`` (422 unless eligible) and start its follow-up afresh."""
        self.ensure_one()
        self._liwan_require_assigner(user)
        self._liwan_require_open()
        self.env['liwan.crm.distribution']._liwan_assign(self, mode='on_import', agent=agent)
        self.write({'liwan_attempt_count': 0, **self._liwan_reset_followup_values()})

    def _liwan_notify_assigned(self):
        """Tell each agent about the opportunities given to them, unless they did it themselves.

        One bell per agent and company, however many opportunities: it opens the first one (lowest id)
        and carries the number of opportunities, which the UI words.
        """
        service = self.env['liwan.notify.service']
        groups = {}
        for lead in self.filtered('user_id').sorted('id'):
            if lead.user_id != self.env.user:
                groups.setdefault((lead.user_id, lead.company_id), []).append(lead)
        for (user, _company), leads in groups.items():
            service._liwan_deliver(
                'crm.lead', leads[0].id, 'crm.assigned', user.partner_id, leads[0].name,
                values={'liwan_crm_count': len(leads)},
            )

    def _liwan_notify_managers(self):
        """Tell the tenant's holders of ``crm.leads.assign`` that this opportunity waits for a decision (never vendor support)."""
        service = self.env['liwan.notify.service']
        access = self.env['liwan.access.service']
        for lead in self:
            managers = access._liwan_users_with_capability(lead.company_id, ASSIGN_CAPABILITY) - self.env.user
            service._liwan_deliver('crm.lead', lead.id, 'crm.needs_manager', managers.partner_id, lead.name)
