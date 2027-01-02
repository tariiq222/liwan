# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The seller's actions on a subscription.

Each action locks the row, settles the due timer step first (so it judges the state as it is today), checks the state it
needs and writes through the guards. The caller of a route has passed its capability gate; a refusal is 409 ``conflict``
with ``details.reason``, a bad value 422 ``invalid``, and a refusal changes nothing (the request's savepoint).
"""
from datetime import timedelta
from decimal import Decimal

from odoo import api, models

from . import gate
from .access_service import READ
from .errors import conflict, invalid
from .integration_registry import EVENT_CREATED
from .periods import CYCLE_MONTHS, CYCLES, next_period
from .subscription import NAME_MAX, REF_MAX, clean_login, clean_text
from .subscription_line import sorted_options
from .subscription_timers import SETTLE_FREE
from .subscription_workspace import clean_workspace_slug
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

REASON_MAX = 500
# What may name a person or the customer (an address often is the company's name): kept out of the append-only log.
PERSONAL_FIELDS = ('admin_name', 'admin_login', 'workspace_slug')


def _shown(value):
    return '-' if value is False or value is None else value


def _shown_options(options):
    return 'whole application' if options is False else ', '.join(options) or 'base only'


def _shown_limits(limits):
    return ', '.join(f'{key}={value}' for key, value in sorted(limits.items())) if limits else 'default'


# How the log shows the old and new value of a line field; any other field is shown by ``_shown``.
SHOWN = {'options': _shown_options, 'limits': _shown_limits}


def clean_reason(reason):
    return clean_text(reason, 'reason', REASON_MAX, required=True)


class LiwanSubscriptionActions(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_begin(self, expected_revision=None, expected_lines=None):
        """Lock and check the reviewed revision before the due timer step writes its own changes."""
        self.ensure_one()
        self._liwan_lock()
        if expected_revision is not None and expected_revision != self.revision:
            conflict('revision_changed', 'the subscription changed since it was reviewed')
        if expected_lines is not None:
            self.line_ids.invalidate_recordset(['product_id', 'quantity', 'unit_price', 'free_until', 'options', 'limits'])

            def canonical(rows):
                return sorted((
                    row['id'], row['product_id'], row['quantity'], Decimal(str(row['unit_price'])),
                    row['free_until'] or None,
                    None if row['options'] is None else tuple(sorted(row['options'])),
                ) for row in rows)

            if canonical(expected_lines) != canonical(self._liwan_reviewed_lines()):
                conflict('revision_changed', 'the subscription lines changed since they were reviewed')
        self._liwan_settle_timers()
        return self

    def _liwan_reviewed_lines(self):
        """Editable values and row identity, excluding usage observations and derived labels."""
        self.ensure_one()
        return [{
            'id': line.id, 'product_id': line.product_id.product_tmpl_id.id,
            'quantity': line.quantity, 'unit_price': line.unit_price,
            'free_until': line.free_until or None, 'options': None if line.options is False else line.options,
        } for line in self.line_ids]

    # ---- creating ----

    @api.model
    def _liwan_resolve_product(self, product_id, company):
        """The variant of the service product ``product_id`` (a template the caller can pick) with the code a snapshot
        needs; 422 on ``lines`` otherwise."""
        template = self.env['liwan.products.service']._liwan_usable_product(product_id, company, 'lines')
        variant = template.product_variant_id
        if not (variant.default_code or '').strip():
            invalid('lines', f'the product {template.name} has no code', 'product_code_missing')
        return variant

    @api.model
    def _liwan_price_of(self, variant, partner, company):
        """The price of one unit of ``variant`` for ``partner``, as the product service states it."""
        return self.env['liwan.products.service']._liwan_price(
            variant.product_tmpl_id, 1.0, company=company, customer=partner,
        )['unit_price']

    @api.model
    def _liwan_line_values(self, specs, partner, company, existing=None):
        """``[(variant, {quantity, unit_price, free_until, options, limits})]`` for the line ``specs``; one line per product, a price
        left out is the line's current price or the product's price. Options left out are the line's current ones, or not chosen
        on a new line; ``None`` is not chosen. Limits left out are the line's current ones, or none on a new line; ``{}`` is none."""
        if not specs:
            invalid('lines', 'a subscription has at least one line')
        existing = existing or {}
        resolved, seen = [], set()
        for spec in specs:
            variant = self._liwan_resolve_product(spec['product_id'], company)
            if variant.id in seen:
                invalid('lines', 'a product appears once in a subscription')
            seen.add(variant.id)
            current = existing.get(variant.id)
            price = spec.get('unit_price')
            if price is None:
                price = current.unit_price if current else self._liwan_price_of(variant, partner, company)
            options = spec.get('options', current.options if current else None)
            limits = spec.get('limits', current.limits if current else None)
            resolved.append((variant, {
                'quantity': spec['quantity'], 'unit_price': price, 'free_until': spec.get('free_until') or False,
                'options': False if options is None else sorted_options(options), 'limits': limits or False,
            }))
        return resolved

    @api.model
    def _liwan_check_line_options(self, variant, options):
        """Hook: refuse (422 on ``lines``) the modules ``options``, a sorted list that is never empty, chosen for a line of the
        product ``variant``. Called before anything is written, for each line whose options are set or changed. This addon does
        not know which modules an application has, so it refuses them all. An extension that knows the feature registry turns
        modules on by overriding this method on ``liwan.subscription`` without ``super()``: it raises for a list it does not
        accept and returns for one it does."""
        invalid('lines', 'choosing modules for a line needs the platform extension')

    @api.model
    def _liwan_check_line_limits(self, variant, limits):
        """Hook: refuse (422 on ``lines``) the numbers ``limits``, a map that is never empty, set for a line of the product
        ``variant``. Called before anything is written, for each line whose limits are set or changed. This addon does not know
        which limits an application has, so it refuses them all; an extension overrides it as it does
        ``_liwan_check_line_options``."""
        invalid('lines', 'setting limits for a line needs the platform extension')

    @api.model
    def _liwan_check_external_ref(self, external_ref, company, exclude=None):
        if external_ref and self.search_count([
            ('company_id', '=', company.id), ('external_ref', '=', external_ref), ('status', '!=', 'ended'),
            ('id', '!=', exclude.id if exclude else 0),
        ]):
            conflict('external_ref_taken', 'another live subscription uses this external reference')

    @api.model
    def _liwan_create_subscription(self, values):
        """A new founding subscription. ``values``: ``customer_id``, ``lines`` (``product_id`` of the product service,
        ``quantity``, optional ``unit_price``, ``free_until``, ``options`` and ``limits``), ``admin_name``, ``admin_login``, and
        optionally ``workspace_slug``, ``cycle``, ``founding_ends_on``, ``external_ref``, ``user_id``. The customer must be a
        commercial party the caller can pick; the first billing day is not before today; with the setting on, a customer has one live subscription."""
        customers = self.env['liwan.customers.service']
        customers._liwan_require_pick()
        try:
            partner = customers._liwan_customer(values['customer_id'])
        except LiwanAccessRule as error:
            if error.status == 404:
                invalid('customer_id', 'the customer does not exist')
            raise
        if partner.commercial_partner_id != partner:
            invalid('customer_id', 'choose the company, not one of its contacts', 'customer_not_commercial')
        settings = self.env['liwan.subscriptions.settings']._liwan_current()
        company = self.env.company
        if partner.company_id and partner.company_id not in company.parent_ids:
            invalid('customer_id', 'the customer belongs to another company')
        today = self._liwan_today(company)
        founding_ends_on = values.get('founding_ends_on') or today + timedelta(days=settings.default_founding_days)
        if founding_ends_on < today:
            invalid('founding_ends_on', 'the first billing day is not before today')
        if settings.one_live_per_customer:
            settings._liwan_fence()
        if settings.one_live_per_customer and self.search_count([('partner_id', '=', partner.id), ('status', '!=', 'ended')]):
            conflict('customer_has_live_subscription', 'this customer already has a live subscription')
        cycle = values.get('cycle') or settings.default_cycle
        if cycle not in CYCLES:
            invalid('cycle', f'cycle must be one of {CYCLES}')
        external_ref = clean_text(values.get('external_ref'), 'external_ref', REF_MAX)
        self._liwan_check_external_ref(external_ref, company)
        lines = self._liwan_line_values(values['lines'], partner, company)
        for variant, line in lines:
            if line['options']:
                self._liwan_check_line_options(variant, line['options'])
            if line['limits']:
                self._liwan_check_line_limits(variant, line['limits'])
        seller = self._liwan_seller(values.get('user_id'), company, partner=partner)
        subscription = self.create({
            'company_id': company.id, 'partner_id': partner.id, 'currency_id': company.currency_id.id,
            'user_id': seller.id, 'external_ref': external_ref, **self._liwan_clean_workspace_terms(values),
            'cycle': cycle, 'founding_ends_on': founding_ends_on,
        })
        with gate.opened('liwan.subscription.line'):
            self.env['liwan.subscription.line'].create([
                {'subscription_id': subscription.id, 'product_id': variant.id, **line} for variant, line in lines
            ])
        subscription._liwan_emit_revision(EVENT_CREATED)
        subscription._liwan_log('created', 'seller')
        return subscription

    @api.model
    def _liwan_valid_seller(self, user_id, company):
        """The internal user ``user_id`` names when they belong to ``company`` and read its subscriptions, else empty."""
        user = self.env['res.users'].search(
            [('id', '=', user_id), ('share', '=', False), ('company_ids', 'in', company.id)], limit=1,
        )
        if user and self.env['liwan.access.service']._liwan_has_capability(user, READ, company=company):
            return user
        return self.env['res.users']

    @api.model
    def _liwan_seller(self, user_id, company, partner=None):
        """The salesperson: when ``user_id`` is given, that internal user in ``company`` who reads its subscriptions
        (422 on ``user_id`` otherwise); when omitted, the customer's responsible user if they pass the same rule,
        otherwise the caller."""
        if user_id is not None:
            user = self._liwan_valid_seller(user_id, company)
            if not user:
                invalid('user_id', 'the salesperson does not exist or cannot read subscriptions')
            return user
        responsible = self._liwan_valid_seller(partner.user_id.id, company) if partner and partner.user_id else None
        return responsible or self.env.user

    # ---- the state ----

    def _liwan_set_founding_end(self, new_date, reason):
        """Move the first billing day, extending or ending the founding period early. Only while founding and before any
        invoice; the new day is not before today."""
        reason = clean_reason(reason)
        self._liwan_begin()
        if self.status != 'founding':
            conflict('not_founding', 'only a founding subscription has a founding period')
        if self._liwan_has_invoice():
            conflict('charge_invoiced', 'the first charge already has an invoice')
        if new_date == self.founding_ends_on:
            invalid('founding_ends_on', 'the first billing day is already this day', 'unchanged')
        if new_date < self._liwan_today(self.company_id):
            invalid('founding_ends_on', 'the first billing day is not before today')
        old = self.founding_ends_on
        self._liwan_write({'founding_ends_on': new_date, 'grace_ends_on': False})
        self._liwan_log('founding_end', 'seller', reason, old_date=old, new_date=new_date)
        return self

    def _liwan_end(self, reason):
        """End the subscription now."""
        reason = clean_reason(reason)
        self._liwan_begin()
        if self.status == 'ended':
            conflict('ended', 'the subscription has ended')
        self._liwan_transition('ended', 'seller', reason)
        return self

    def _liwan_stop_renewal(self, reason):
        reason = clean_reason(reason)
        self._liwan_begin()
        if self.status not in ('founding', 'active'):
            conflict('not_billing', 'only a founding or active subscription renews')
        if self.renewal_stopped:
            conflict('already_stopped', 'the renewal is already stopped')
        if self._liwan_is_overdue(self._liwan_today(self.company_id)):
            conflict('overdue', 'a payment is overdue; settle it before stopping the renewal')
        self._liwan_write({'renewal_stopped': True})
        self._liwan_log('renewal', 'seller', reason, detail='stopped')
        return self

    def _liwan_resume_renewal(self, reason):
        reason = clean_reason(reason)
        self._liwan_begin()
        if self.status not in ('founding', 'active'):
            conflict('not_billing', 'only a founding or active subscription renews')
        if not self.renewal_stopped:
            conflict('not_stopped', 'the renewal is not stopped')
        self._liwan_write({'renewal_stopped': False})
        self._liwan_log('renewal', 'seller', reason, detail='resumed')
        return self

    def _liwan_settle_answer(self, today, step=None):
        """What a manual settlement on ``today`` meets once the due timer ``step`` is performed: ``(refusals, period)``.
        ``refusals`` holds the ``(reason, message)`` that refuses ``activate`` and ``cover``, None for the one that is
        accepted; ``period`` is the ``(start, end)`` that one covers, None when both are refused. The one judge of the
        two actions and of the detail. A pure read."""
        self.ensure_one()
        status, overdue = self._liwan_state_after(step, today)
        activate = cover = blocked = None
        if status == 'founding' and today < self.founding_ends_on:
            activate = ('founding_not_ended', 'the founding period has not ended')
        elif status not in ('founding', 'suspended'):
            activate = ('not_activatable', 'only a founding or suspended subscription is activated')
        if status != 'active':
            cover = ('not_active', 'only an active subscription is covered')
        elif not overdue:
            cover = ('nothing_due', 'no payment is overdue')
        if activate and cover:
            return {'activate': activate, 'cover': cover}, None
        charge = self._liwan_unsettled_charge()
        expected = self._liwan_expected_period(strict=False)
        if step == SETTLE_FREE:
            # Overdue still, so the free period kept its past dates: the one after it is due.
            charge = charge.browse()
            expected = next_period(self.anchor_date or self.founding_ends_on, CYCLE_MONTHS[self.cycle], expected[1])
        if expected is None or (charge.invoice_id and (charge.period_start, charge.period_end) != expected):
            blocked = ('period_mismatch', 'the due charge is not the period after the coverage')
        elif not charge.invoice_id and not self._liwan_due_charge(today):
            blocked = ('nothing_due', 'no payment is due')
        period = None if blocked else self._liwan_covered_period(charge, *expected, today, status == 'suspended')[:2]
        return {'activate': activate or blocked, 'cover': cover or blocked}, period

    def _liwan_offered_period(self):
        """The period a manual settlement asked for now would cover, for the reader to name in the request; None when both
        actions would be refused. The action first performs the due timer step, so that step already counts."""
        self.ensure_one()
        today = self._liwan_today(self.company_id)
        return self._liwan_settle_answer(today, self._liwan_timer_decision(today))[1]

    def _liwan_manual_settle(self, reason, mode, period_start, period_end):
        """Settle the due period by hand. ``activate``: a founding subscription after its first billing day, or a
        suspended one, becomes active; ``cover``: an active subscription whose payment is overdue is covered.
        ``period_start`` and ``period_end`` name the period the caller means: 409 ``period_changed`` when the settlement
        would cover another one, so a repeated or stale request never settles an unnamed period. The ``details`` of every
        409 name the requested period and the one a settlement would cover now (both days None when there is none)."""
        reason = clean_reason(reason)
        self._liwan_begin()
        today = self._liwan_today(self.company_id)
        refusals, period = self._liwan_settle_answer(today)
        refused = refusals[mode]
        if not refused and period != (period_start, period_end):
            refused = ('period_changed', 'the settlement would cover another period than the one the request names')
        if refused:
            start, end = period or (None, None)
            conflict(
                *refused, requested_period_start=period_start.isoformat(), requested_period_end=period_end.isoformat(),
                period_start=start and start.isoformat(), period_end=end and end.isoformat(),
            )
        charge = self._liwan_unsettled_charge()
        if not charge.invoice_id:
            # No live invoice: the charge row, if a voided invoice left one, is rebuilt from today's lines and period.
            charge = self._liwan_new_charge(self._liwan_due_charge(today))
        self._liwan_settle_charge(charge, 'manual', 'seller', reason, today)
        return self

    # ---- the content ----

    def _liwan_edit(self, values, reason):
        """Change the administrator, the chosen address, the external reference or the salesperson. Never the customer. A login
        sent back as it is stored is no change, so one from before the email rule does not stop the others."""
        reason = clean_reason(reason)
        values = dict(values)
        self._liwan_begin(expected_revision=values.pop('expected_revision', None))
        if self.status == 'ended':
            conflict('ended', 'an ended subscription cannot change')
        if 'customer_id' in values:
            conflict('customer_fixed', 'the customer of a subscription does not change')
        vals = {}
        if 'admin_name' in values:
            vals['admin_name'] = clean_text(values['admin_name'], 'admin_name', NAME_MAX, required=True)
        if 'admin_login' in values and (values['admin_login'] or '').strip() != self.admin_login:
            vals['admin_login'] = clean_login(values['admin_login'])
        if 'workspace_slug' in values:
            vals['workspace_slug'] = clean_workspace_slug(values['workspace_slug'])
        if 'external_ref' in values:
            vals['external_ref'] = clean_text(values['external_ref'], 'external_ref', REF_MAX)
            self._liwan_check_external_ref(vals['external_ref'], self.company_id, exclude=self)
        if 'user_id' in values:
            vals['user_id'] = self._liwan_seller(values['user_id'], self.company_id).id
        changed = {
            name: value for name, value in vals.items()
            if (self[name].id if name == 'user_id' else self[name] or None) != (value or None)
        }
        if changed:
            # The log is append only and outlives an erase: it names a personal field that changed, never its values.
            detail = '; '.join(
                f'{name} changed' if name in PERSONAL_FIELDS else
                f'{name}: {self[name].id if name == "user_id" else self[name]} -> {value}'
                for name, value in changed.items()
            )
            self.write(changed)
            self._liwan_log('edit', 'seller', reason, detail=detail)
        return self

    def _liwan_set_lines(self, specs, reason, *, expected_revision, expected_lines):
        """Make the lines exactly ``specs``. Allowed while founding (before any invoice) and while active (it bills from
        the next charge: an invoice's lines never change). A change of the options or the limits alone bills nothing, so an
        invoice does not stop it. A change of a product, a quantity, a free day, the options or the limits raises the revision, once
        for the whole call; a price alone does not. A line with a choice of modules, the base alone included, never goes back to no
        choice: a receiver holds a choice whose ``options`` disappear. Every change is logged with its old and new value."""
        reason = clean_reason(reason)
        if (not isinstance(expected_lines, list) or not expected_lines or not isinstance(expected_revision, int)
                or isinstance(expected_revision, bool) or expected_revision < 1):
            invalid('expected_lines', 'the reviewed revision and lines are required')
        self._liwan_begin(expected_revision=expected_revision, expected_lines=expected_lines)
        if self.status not in ('founding', 'active'):
            conflict('not_editable', 'only a founding or active subscription changes its lines')
        existing = {line.product_id.id: line for line in self.line_ids}
        resolved = self._liwan_line_values(specs, self.partner_id, self.company_id, existing)
        plan = []
        for variant, values in resolved:
            line = existing.pop(variant.id, None)
            plan.append((variant, line, {name: value for name, value in values.items() if line is None or line[name] != value}))
        changed = {name for _variant, _line, changes in plan for name in changes}
        bills_nothing = changed and changed <= {'options', 'limits'} and not existing
        if self.status == 'founding' and self._liwan_has_invoice() and not bills_nothing:
            conflict('charge_invoiced', 'the first charge already has an invoice')
        for variant, line, changes in plan:
            if line is not None and changes.get('options') is False:
                invalid('lines', f'{variant.default_code} keeps a choice of modules: list the modules instead', 'module_choice_kept')
            if changes.get('options'):
                self._liwan_check_line_options(variant, changes['options'])
            if changes.get('limits'):
                self._liwan_check_line_limits(variant, changes['limits'])
        notes, bump = [], bool({'quantity', 'free_until', 'options', 'limits'} & changed)
        with gate.opened('liwan.subscription.line'):
            for variant, line, changes in plan:
                code = variant.default_code
                if line is None:
                    self.env['liwan.subscription.line'].create({'subscription_id': self.id, 'product_id': variant.id, **changes})
                    notes.append(
                        f'{code}: added quantity {changes["quantity"]} price {changes["unit_price"]} '
                        f'free until {_shown(changes["free_until"])} options {_shown_options(changes["options"])} '
                        f'limits {_shown_limits(changes["limits"])}',
                    )
                elif changes:
                    for name, value in changes.items():
                        shown = SHOWN.get(name, _shown)
                        notes.append(f'{code}: {name} {shown(line[name])} -> {shown(value)}')
                    line.write(changes)
            for line in existing.values():
                notes.append(f'{line.product_id.default_code}: removed')
                line.unlink()
                bump = True
        if bump:
            self._liwan_bump_revision()
        for note in notes:
            self._liwan_log('line', 'seller', reason, detail=note)
        self.invalidate_recordset(['line_ids'])
        return self

    def _liwan_change_cycle(self, cycle, prices, reason):
        """Change the billing cycle while founding, with the new unit price of every line (``prices`` is
        ``{product id of the product service: unit_price}``)."""
        reason = clean_reason(reason)
        self._liwan_begin()
        if cycle not in CYCLES:
            invalid('cycle', f'cycle must be one of {CYCLES}')
        if self.status != 'founding':
            conflict('not_founding', 'the cycle changes only while the subscription is founding')
        if cycle == self.cycle:
            invalid('cycle', 'the subscription already has this cycle', 'unchanged')
        by_variant = {
            self._liwan_resolve_product(product_id, self.company_id).id: price for product_id, price in prices.items()
        }
        if set(by_variant) != set(self.line_ids.product_id.ids):
            invalid('prices', 'give the new price of every line, and of no other product')
        old = self.cycle
        self.write({'cycle': cycle})
        notes = []
        with gate.opened('liwan.subscription.line'):
            for line in self.line_ids:
                price = by_variant[line.product_id.id]
                if price != line.unit_price:
                    notes.append(f'{line.product_id.default_code}: unit_price {line.unit_price} -> {price}')
                    line.write({'unit_price': price})
        self._liwan_log('cycle', 'seller', reason, detail=f'{old} -> {cycle}')
        for note in notes:
            self._liwan_log('line', 'seller', reason, detail=note)
        return self
