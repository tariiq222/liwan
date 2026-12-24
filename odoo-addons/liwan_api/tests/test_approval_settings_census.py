# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import SUPPORT_ROLE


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


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestApprovalSettingsCensus(TransactionCase):

    def test_every_settings_model_of_an_application_support_administers_declares_or_says_why(self):
        self.assertFalse(
            undeclared_settings(self.env),
            'Set _liwan_approval_fields on the model, or _liwan_approval_exempt with the reason (liwan_core/README.md).',
        )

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
