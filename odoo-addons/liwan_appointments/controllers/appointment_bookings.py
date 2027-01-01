# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from datetime import UTC, datetime

from odoo import fields, http
from odoo.fields import Domain
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_appointments.controllers.records import (
    MANAGE_CAPABILITY,
    READ_CAPABILITY,
    WRITE_CAPABILITY,
    company_reason,
    company_records,
    confirm_attendance,
    confirm_on_schedule,
    get_company_booking,
    offered_combination,
    require_combination_links,
    require_open_booking,
    slot_conflicts,
)
from odoo.addons.liwan_appointments.models.resource_booking import (
    ATTENDANCE_TRANSITIONS,
)
from odoo.addons.liwan_appointments.serializers.appointment_booking import (
    REQUESTER_FIELDS,
    booking_values,
    check_partner_contact,
    dump_booking,
    dump_booking_rows,
    parse_attendance,
    parse_booking_cancel,
    parse_booking_create,
    parse_booking_patch,
    parse_booking_query,
    parse_booking_schedule,
    requester_values,
    within_deadline,
)
from odoo.addons.liwan_appointments.serializers.appointment_settings import (
    dump_settings,
)
from odoo.addons.liwan_appointments.serializers.appointment_slot import (
    require_slot_alignment,
    type_day_bounds,
)
from odoo.addons.liwan_appointments.serializers.payload import reject_unknown
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

BOOKING = 'resource.booking'
LIST_ORDER = 'start desc nulls last, id desc'


class AppointmentBookingController(http.Controller):
    """Staff booking routes over the engine's public methods.

    Scheduling writes ``start`` (and ``combination_id``) on the booking in the caller's environment:
    ``resource.booking`` takes the per-resource guard itself. A slot the engine refuses answers 409
    ``conflict``; a lost guard race (``ConcurrencyError``) propagates so Odoo replays the request. With ``requester_confirmation`` on, a booking that staff
    create with a start or schedule stays ``scheduled`` until ``/confirm``; with it off, staff
    scheduling confirms it at once. Every route checks its capability in the current company and
    looks the booking up inside it (the ORM write rules are company-blind).

    A walk-in is scheduled now through the same engine path as any scheduled booking (only the notice and
    horizon limits of ``start`` do not apply), is confirmed at once whatever ``requester_confirmation`` says,
    and records ``arrived``. Recording ``arrived`` on a booking that is still ``scheduled`` confirms it:
    the person is here, so the booking happens.
    """

    @http.route('/api/v1/appointments/bookings', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('appointments.enabled', operation='read')
    @requires_capability(READ_CAPABILITY)
    def list_bookings(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        query = parse_booking_query(args)
        domain = self._list_domain(query)
        Booking = request.env[BOOKING]
        if query['state'] == 'canceled':
            Booking = Booking.with_context(active_test=False)
        return {
            'items': dump_booking_rows(Booking.search(domain, limit=limit, offset=offset, order=LIST_ORDER)),
            'total': Booking.search_count(domain),
        }

    @http.route('/api/v1/appointments/bookings/<int:booking_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('appointments.enabled', operation='read')
    @requires_capability(READ_CAPABILITY)
    def get_booking(self, booking_id, **_):
        return self._detail(get_company_booking(booking_id), self._settings())

    @http.route('/api/v1/appointments/bookings', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def create_booking(self, **payload):
        settings = self._settings()
        parsed = parse_booking_create(payload, settings, datetime.now(UTC))
        booking_type = company_records('resource.booking.type', [parsed['type_id']], 'type_id')
        combination = offered_combination(booking_type, parsed['combination_id'])
        partner = self._requester(parsed, settings)
        values = {
            'type_id': booking_type.id,
            'partner_ids': [(6, 0, partner.ids)],
            **booking_values(parsed),
            **self._combination_values(combination),
            'liwan_visit_reason_id': self._visit_reason(parsed['visit_reason_id']),
        }
        if parsed['start']:
            require_combination_links(booking_type)
            if not parsed['walk_in']:
                require_slot_alignment(parsed['start'], booking_type)
            values['start'] = parsed['start']
            if parsed['walk_in']:
                values.update(liwan_walk_in=True, liwan_attendance='arrived' if settings['attendance_tracking'] else False)
            with slot_conflicts():
                booking = request.env[BOOKING].create(values)
            if parsed['walk_in']:
                confirm_attendance(booking)
            else:
                confirm_on_schedule(booking)
        else:
            booking = request.env[BOOKING].create(values)
        return self._detail(booking, settings)

    @http.route('/api/v1/appointments/bookings/<int:booking_id>/schedule', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def schedule_booking(self, booking_id, **payload):
        booking = get_company_booking(booking_id)
        settings = self._settings()
        parsed = parse_booking_schedule(payload, settings, datetime.now(UTC))
        require_open_booking(booking)
        self._require_modifiable(booking, 'start')
        require_combination_links(booking.type_id)
        require_slot_alignment(parsed['start'], booking.type_id)
        combination = offered_combination(booking.type_id, parsed['combination_id'])
        with slot_conflicts():
            booking.write({'start': parsed['start'], **self._combination_values(combination)})
        confirm_on_schedule(booking)
        return self._detail(booking, settings)

    @http.route('/api/v1/appointments/bookings/<int:booking_id>/confirm', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def confirm_booking(self, booking_id, **_):
        booking = get_company_booking(booking_id)
        if booking.state != 'scheduled':
            raise ApiError(422, 'invalid', 'only a scheduled booking can be confirmed')
        confirm_attendance(booking)
        return self._detail(booking, self._settings())

    @http.route('/api/v1/appointments/bookings/<int:booking_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def cancel_booking(self, booking_id, **payload):
        booking = get_company_booking(booking_id)
        settings = self._settings()
        required = request.env['liwan.appointment.reason']._liwan_cancel_reason_required(request.env.company, settings)
        parsed = parse_booking_cancel(payload, required=required)
        require_open_booking(booking)
        self._require_modifiable(booking, None)
        if parsed['reason_id']:
            booking.write({'liwan_cancel_reason_id': company_reason(parsed['reason_id'], 'cancel', 'reason_id').id})
        booking.action_cancel()
        return self._detail(booking, settings)

    @http.route('/api/v1/appointments/bookings/<int:booking_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def patch_booking(self, booking_id, **payload):
        booking = get_company_booking(booking_id)
        settings = self._settings()
        parsed = parse_booking_patch(payload, settings)
        require_open_booking(booking)
        booking.write({'liwan_visit_reason_id': self._visit_reason(parsed['visit_reason_id'])})
        return self._detail(booking, settings)

    @http.route('/api/v1/appointments/bookings/<int:booking_id>/attendance', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def record_attendance(self, booking_id, **payload):
        booking = get_company_booking(booking_id)
        settings = self._settings()
        outcome = parse_attendance(payload)
        if not settings['attendance_tracking']:
            raise ApiError(422, 'invalid', 'attendance tracking is off in the appointment settings')
        self._require_attendance_move(booking, outcome)
        if outcome == 'arrived' and booking.state == 'scheduled':
            confirm_attendance(booking)
        booking.write({'liwan_attendance': outcome})
        return self._detail(booking, settings)

    @http.route('/api/v1/appointments/bookings/<int:booking_id>/invitation', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('appointments.enabled', operation='write')
    @requires_capability(WRITE_CAPABILITY)
    def invite_booking(self, booking_id, **payload):
        """The requester's page path, with the booking's access token (made when missing).

        The answer is a path, not a URL: the browser that shows it knows the tenant's public origin. Sending it is not
        done here. A link past its read validity is not handed out again: the window is the company's privacy policy from
        the appointment's end, or from the booking's creation while it has no time, so the route answers 422 and the
        manager raises ``link_valid_days_after_end`` instead. An invitation to a paying type whose online order would be
        refused is not handed out either: its requester could pick no time. A booking that has its time keeps its link.
        """
        reject_unknown(payload, ())
        booking = get_company_booking(booking_id)
        require_open_booking(booking)
        if request.env['liwan.appointment.guest']._liwan_link_expired(booking, fields.Datetime.now()):
            raise ApiError(422, 'invalid', 'the link validity of this booking has ended; raise the setting to share it again')
        if booking.type_id._liwan_takes_payment() and not booking.start and not booking.sale_order_line_id:
            request.env['liwan.payments.service']._liwan_require_order_invoicing(booking.type_id.company_id, booking.partner_ids[:1])
        return {'path': booking.get_portal_url()}

    @staticmethod
    def _visit_reason(reason_id):
        """The id of the company's active visit reason ``reason_id``, or False when none is given."""
        return company_reason(reason_id, 'visit', 'visit_reason_id').id if reason_id else False

    @staticmethod
    def _require_attendance_move(booking, outcome):
        """422 unless the booking is open and ``outcome`` may follow its current attendance."""
        if booking.state not in ('scheduled', 'confirmed'):
            raise ApiError(422, 'invalid', 'only a scheduled or confirmed booking records attendance')
        current = booking.liwan_attendance or False
        if outcome not in ATTENDANCE_TRANSITIONS.get(current, ()):
            raise ApiError(422, 'invalid', 'attendance cannot move from %s to %s' % (current or 'not recorded', outcome), field='outcome')
        if outcome == 'no_show' and booking.start > fields.Datetime.now():
            raise ApiError(422, 'invalid', 'a booking is a no-show only after its start', field='outcome')

    @staticmethod
    def _settings():
        return dump_settings(request.env['liwan.appointment.settings']._liwan_current())

    @staticmethod
    def _day_domain(first, last):
        """The bookings starting on the days ``first``..``last`` of their own type's calendar timezone."""
        types = request.env['resource.booking.type'].with_context(active_test=False).search(
            [('company_id', '=', request.env.company.id)],
        )
        type_ids_by_bounds = defaultdict(list)
        for booking_type in types:
            type_ids_by_bounds[type_day_bounds(booking_type, first, last)].append(booking_type.id)
        clauses = []
        for (lower, upper), type_ids in type_ids_by_bounds.items():
            clause = [('type_id', 'in', type_ids)]
            if lower:
                clause.append(('start', '>=', lower))
            if upper:
                clause.append(('start', '<', upper))
            clauses.append(Domain(clause))
        return Domain.OR(clauses)

    @staticmethod
    def _list_domain(query):
        domain = [('type_id.company_id', '=', request.env.company.id)]
        if query['state']:
            domain.append(('state', '=', query['state']))
        if query['type_id']:
            domain.append(('type_id', '=', query['type_id']))
        if query['resource_id']:
            domain.append(('combination_id.resource_ids', 'in', [query['resource_id']]))
        if query['first'] or query['last']:
            domain.append(AppointmentBookingController._day_domain(query['first'], query['last']))
        if query['mine']:
            user = request.env.user
            domain += ['|', ('partner_ids', 'in', user.partner_id.ids), ('combination_id.resource_ids.user_id', '=', user.id)]
        return domain

    @staticmethod
    def _combination_values(combination):
        """A pinned combination is kept as is (a taken slot is a conflict), so it turns auto-assign off.

        Without one the booking keeps its setting: a new booking auto-assigns, and a reschedule keeps the
        combination or auto-assignment it already has.
        """
        if not combination:
            return {}
        return {'combination_id': combination.id, 'combination_auto_assign': False}

    @staticmethod
    def _requester(parsed, settings):
        """The requester customer, resolved through ``liwan.customers.service``: the named party, or a new one.

        A new requester whose phone matches customers answers 409 ``conflict`` with ``details.candidates`` until the
        request names one in ``requester_id`` or sets ``create_new``. A ``requester_id`` that is no visible party
        answers 422 ``invalid`` on ``requester_id``; the service's 422 on a requester value (``invalid_phone`` on the
        phone, ``invalid`` on the name or the email) is answered on that value of the form, ``requester.<field>``.
        """
        service = request.env['liwan.customers.service']
        if parsed['requester_id'] is None:
            try:
                return service._liwan_resolve(values=requester_values(parsed), create_new=parsed['create_new'])
            except LiwanAccessRule as error:
                if error.status == 422 and error.field in REQUESTER_FIELDS:
                    raise ApiError(422, error.code, error.message, field=f'requester.{error.field}') from error
                raise
        try:
            partner = service._liwan_resolve(customer_id=parsed['requester_id'])
        except LiwanAccessRule as error:
            if error.status != 404:
                raise
            raise ApiError(422, 'invalid', 'unknown record for the current company', field='requester_id') from error
        check_partner_contact(partner, settings)
        return partner

    @staticmethod
    def _has_capability(key):
        return request.env['liwan.access.service']._liwan_has_capability(request.env.user, key, company=request.env.company)

    def _is_modifiable(self, booking):
        """Past the modification deadline only a manager of the current company may still modify a booking.

        The engine's own ``is_modifiable`` bypasses for ``group_manager``, which aggregates across companies.
        """
        return self._has_capability(MANAGE_CAPABILITY) or within_deadline(booking, fields.Datetime.now())

    def _require_modifiable(self, booking, field):
        if booking.meeting_id and not self._is_modifiable(booking):
            raise ApiError(422, 'invalid', 'the modification deadline of this booking has passed', field=field)

    def _detail(self, booking, settings):
        return dump_booking(
            booking,
            is_modifiable=self._is_modifiable(booking),
            sees_contact=self._has_capability(WRITE_CAPABILITY),
            national_id_hidden=settings['national_id_field'] == 'hidden',
        )
