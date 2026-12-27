# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.models import MAGIC_COLUMNS
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import SUPPORT_ROLE
from odoo.addons.liwan_core.models.account_fence import ALL_FIELDS
from odoo.addons.liwan_core.models.approval_fence import SCOPE_FIELDS

# The models a record of new work is given to, whose members then read it.
READER_MODELS = ('res.users', 'helpdesk.ticket.team', 'liwan.inbox.department')
# What sends new work to its readers without being a settings model or an intake.
ROUTING_FIELDS = {('liwan.helpdesk.request.type', 'team_id'), ('liwan.inbox.channel', 'department_id')}
# Where the round robin stands: the application writes it, and it chooses nobody the pool does not hold.
ROUTING_CURSORS = {('liwan.inbox.settings', 'round_robin_user_id')}


def undeclared_routing(env):
    """The ``(model, field)`` that sends new work to its readers and is not an approval field: any field of a settings model
    or an intake that names people, a team or a department, and the ones above, in the models that declare approval fields."""
    found = {(model, name) for model, name in ROUTING_FIELDS if model in env.registry}
    for model in env.registry:
        if model.endswith('.intake') or (model.endswith('.settings') and env[model]._liwan_approval_fields is not None):
            found |= {
                (model, name) for name, field in env[model]._fields.items()
                if field.store and not field.compute and field.comodel_name in READER_MODELS and name not in MAGIC_COLUMNS
            }
    return sorted(
        (model, name) for model, name in found - ROUTING_CURSORS
        if (declared := env[model]._liwan_approval_declared()) is not ALL_FIELDS and name not in declared
    )


def undeclared_settings(env):
    """The settings models of the applications vendor support administers that neither declare an approval field nor say why.

    An application counts when it owns a permission the support role is granted, so granting support a new application
    fails here until its settings answer. A bridge that extends the settings of another addon declares on that model.
    """
    service = env['liwan.access.service']
    granted = service._liwan_builtin_role_grants()[SUPPORT_ROLE]
    addons = {item['owner'] for key, item in service._liwan_capability_map().items() if key in granted}
    return sorted(
        name for name in env.registry
        if name.startswith('liwan.') and name.endswith('.settings') and env.registry[name]._original_module in addons
        and not env[name]._liwan_approval_declared() and not (env[name]._liwan_approval_exempt or '').strip()
    )


def unanswered_scope(env):
    """The ``(model, field)`` of every model with approval fields that neither protects the company or the archiving of its
    rows nor says why that is open."""
    missing = []
    for name in env.registry:
        model = env[name]
        declared = model._liwan_approval_declared()
        if not declared or declared is ALL_FIELDS:
            continue
        opened = model._liwan_approval_reasons('_liwan_approval_open')
        missing += [
            (name, field) for field in SCOPE_FIELDS
            if field in model._fields and field not in declared and not (opened.get(field) or '').strip()
        ]
    return sorted(missing)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestApprovalSettingsCensus(TransactionCase):

    def test_every_settings_model_of_an_application_support_administers_declares_or_says_why(self):
        self.assertFalse(
            undeclared_settings(self.env),
            'Set _liwan_approval_fields on the model, or _liwan_approval_exempt with the reason (liwan_core/README.md).',
        )

    def test_every_field_that_routes_new_work_to_its_readers_is_declared(self):
        self.assertFalse(undeclared_routing(self.env), 'Add the field to _liwan_approval_fields (liwan_core/README.md).')

    def test_every_model_with_approval_fields_answers_for_the_company_and_the_archiving_of_its_rows(self):
        self.assertFalse(
            unanswered_scope(self.env), 'Give the field a reason in _liwan_approval_open, or leave it protected (liwan_core/README.md).',
        )

    def test_the_scope_census_reports_a_model_that_stops_answering(self):
        """``res.partner``, which every install has, opens both fields."""
        partner = type(self.env['res.partner'])
        both = [('res.partner', name) for name in sorted(SCOPE_FIELDS)]
        with mock.patch.object(partner, '_liwan_approval_reasons', lambda model, attribute: dict.fromkeys(SCOPE_FIELDS, ' ')):
            self.assertEqual(unanswered_scope(self.env), both)
        with mock.patch.object(partner, '_liwan_approval_reasons', lambda model, attribute: {}):
            self.assertFalse(unanswered_scope(self.env), 'a field nobody opens is protected')
            self.assertLessEqual(set(SCOPE_FIELDS), self.env['res.partner']._liwan_approval_declared())

    def test_a_reason_names_a_field_it_can_open(self):
        for name in self.env.registry:
            model = self.env[name]
            opened = model._liwan_approval_reasons('_liwan_approval_open')
            self_opened = model._liwan_approval_reasons('_liwan_approval_self_open')
            if not opened and not self_opened:
                continue
            with self.subTest(model=name):
                self.assertTrue(all(reason.strip() for reason in (*opened.values(), *self_opened.values())))
                self.assertLessEqual(set(opened), set(SCOPE_FIELDS) & set(model._fields))
                declared = model._liwan_approval_declared()
                self.assertIsNot(declared, ALL_FIELDS)
                self.assertFalse(declared & set(opened), 'a field is either protected or open')
                self.assertLessEqual(set(self_opened), declared)
                self.assertEqual({model._fields[field].comodel_name for field in self_opened} - {'res.users'}, set())

    def test_the_census_reports_a_model_that_stops_answering(self):
        """Every application's own answer is what keeps the census quiet, whichever of them are installed."""
        service = self.env['liwan.access.service']
        granted = service._liwan_builtin_role_grants()[SUPPORT_ROLE]
        addons = {item['owner'] for key, item in service._liwan_capability_map().items() if key in granted}
        for name in self.env.registry:
            model = type(self.env[name])
            if not (name.startswith('liwan.') and name.endswith('.settings') and model._original_module in addons):
                continue
            with (
                self.subTest(model=name),
                mock.patch.object(model, '_liwan_approval_declared', lambda record: frozenset()),
                mock.patch.object(model, '_liwan_approval_exempt', ' '),
            ):
                self.assertEqual(undeclared_settings(self.env), [name])
