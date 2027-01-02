# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

OWNER = 'liwan_platform'
CUTOFF = datetime(2026, 10, 1, 12)
FALLBACK_DIGEST = 'b' * 64
ROOT, BASIC, NEEDS_BASIC, NEEDS_BOTH = (
    'zz_app.enabled', 'zz_app.basic', 'zz_app.advanced', 'zz_app.expert',
)
MODULE_KEYS = (BASIC, NEEDS_BASIC, NEEDS_BOTH)
ALL_KEYS = (ROOT, *MODULE_KEYS)
ALL_OFF = dict.fromkeys(ALL_KEYS, False)
ALL_ON = dict.fromkeys(ALL_KEYS, True)
SMALL = {'id': 'small', 'label_ar': 'صغيرة', 'label_en': 'Small', 'features': (BASIC,)}
FULL = {'id': 'full', 'label_ar': 'كاملة', 'label_en': 'Full', 'features': MODULE_KEYS}
WARNINGS = {'off_warning_ar': 'ستتوقف الرسائل', 'off_warning_en': 'Messages will stop'}


def _boolean(key, **fields):
    return {'key': key, 'type': 'boolean', 'owner': OWNER, 'module': OWNER, **fields}


def _module(key, **fields):
    return _boolean(key, **{'parent': ROOT, 'label_ar': 'وحدة', 'label_en': 'Module', **fields})


def _application():
    """A valid application: a root with two presets and three modules, two of them with dependencies."""
    return (
        _boolean(ROOT, presets=(SMALL, FULL)),
        _module(BASIC),
        _module(NEEDS_BASIC, requires=(BASIC,)),
        _module(NEEDS_BOTH, requires=(BASIC, NEEDS_BASIC)),
    )


class FeatureHierarchyCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.features = cls.env['liwan.feature.registry']
        cls.service = cls.env['liwan.entitlement.service'].sudo()
        cls.record = cls.env.ref('liwan_platform.tenant_profile')
        cls.record._liwan_initialize_legacy_policy(cls.features._liwan_installed_module_ids())
        cls.operator = cls.record.with_context(**{OPERATOR_CONTEXT: True})

    def _grow_registry(self, *extra):
        registry = type(self.features)
        definitions = registry._liwan_feature_definitions
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *extra))


@tagged('post_install', '-at_install', 'liwan')
class TestFeatureHierarchyDefinitions(FeatureHierarchyCase):
    """The registry refuses an application tree that contradicts itself, naming the key at fault."""

    def _assert_refused(self, message, *definitions):
        grown = (*self.features._liwan_feature_definitions(), *definitions)
        with self.assertRaisesRegex(ValidationError, message):
            self.features._liwan_validate_definitions(grown, 'feature')

    def test_a_consistent_application_loads_and_is_readable(self):
        self._grow_registry(*_application())
        self.assertIsNone(self.features._liwan_feature_parent(ROOT))
        self.assertEqual(self.features._liwan_feature_parent(BASIC), ROOT)
        self.assertEqual(self.features._liwan_feature_requires(BASIC), ())
        self.assertEqual(self.features._liwan_feature_requires(NEEDS_BOTH), (BASIC, NEEDS_BASIC))
        self.assertEqual(self.features._liwan_feature_children(ROOT), MODULE_KEYS)
        self.assertEqual(self.features._liwan_feature_children(BASIC), ())
        self.assertEqual(self.features._liwan_feature_presets(ROOT), (SMALL, FULL))
        self.assertEqual(self.features._liwan_feature_presets(BASIC), ())

    def test_a_definition_without_the_hierarchy_fields_stays_valid(self):
        self._grow_registry(_boolean(ROOT))
        self.assertIsNone(self.features._liwan_feature_parent(ROOT))
        self.assertEqual(self.features._liwan_feature_children(ROOT), ())
        self.assertIsNone(self.features._liwan_feature_parent('users.limit'))

    def test_a_module_may_be_defined_before_its_parent(self):
        self._grow_registry(_module(BASIC), _boolean(ROOT))
        self.assertEqual(self.features._liwan_feature_children(ROOT), (BASIC,))

    def test_an_unknown_parent_is_refused(self):
        self._assert_refused(f'{BASIC} has an unknown parent {ROOT}', _module(BASIC))

    def test_a_limit_parent_is_refused(self):
        self._assert_refused(
            f'{BASIC} has a parent users.limit that is not a boolean', _module(BASIC, parent='users.limit'),
        )

    def test_a_parent_that_has_a_parent_is_refused(self):
        self._assert_refused(
            f'{NEEDS_BASIC} has a parent {BASIC} that has a parent itself',
            _boolean(ROOT), _module(BASIC), _module(NEEDS_BASIC, parent=BASIC),
        )

    def test_a_parent_of_another_owner_is_refused(self):
        self._assert_refused(
            f'{BASIC} has a parent {ROOT} of another owner', _boolean(ROOT), _module(BASIC, owner='zz_other'),
        )

    def test_requires_without_a_parent_is_refused(self):
        self._assert_refused(f'{ROOT} has requires but no parent', _boolean(ROOT, requires=(BASIC,)), _module(BASIC))

    def test_an_unknown_required_feature_is_refused(self):
        self._assert_refused(
            f'{NEEDS_BASIC} requires an unknown feature {BASIC}',
            _boolean(ROOT), _module(NEEDS_BASIC, requires=(BASIC,)),
        )

    def test_a_required_feature_of_another_parent_is_refused(self):
        self._assert_refused(
            f'{NEEDS_BASIC} requires {BASIC}, which has a different parent',
            _boolean(ROOT), _boolean('zz_other.enabled'),
            _module(BASIC, parent='zz_other.enabled'), _module(NEEDS_BASIC, requires=(BASIC,)),
        )

    def test_a_required_root_is_refused(self):
        self._assert_refused(
            f'{BASIC} requires {ROOT}, which has a different parent', _boolean(ROOT), _module(BASIC, requires=(ROOT,)),
        )

    def test_a_dependency_cycle_is_refused(self):
        self._assert_refused(
            'requires itself through a dependency cycle',
            _boolean(ROOT), _module(BASIC, requires=(NEEDS_BOTH,)),
            _module(NEEDS_BASIC, requires=(BASIC,)), _module(NEEDS_BOTH, requires=(NEEDS_BASIC,)),
        )

    def test_a_feature_requiring_itself_is_refused(self):
        self._assert_refused(
            f'{BASIC} requires itself', _boolean(ROOT), _module(BASIC, requires=(BASIC,)),
        )

    def test_a_module_without_an_arabic_label_is_refused(self):
        self._assert_refused(f'{BASIC} .* needs both label_ar and label_en', _boolean(ROOT), _module(BASIC, label_ar=''))

    def test_a_module_without_an_english_label_is_refused(self):
        self._assert_refused(f'{BASIC} .* needs both label_ar and label_en', _boolean(ROOT), _module(BASIC, label_en=''))

    def test_presets_on_a_module_are_refused(self):
        self._assert_refused(
            f'{BASIC} has a parent and cannot have presets', _boolean(ROOT), _module(BASIC, presets=(SMALL,)),
        )

    def test_a_repeated_preset_id_is_refused(self):
        self._assert_refused(
            f'{ROOT} repeats the preset small', _boolean(ROOT, presets=(SMALL, SMALL)), _module(BASIC),
        )

    def test_a_preset_feature_that_is_not_a_child_is_refused(self):
        for feature in ('zz_app.missing', 'users.limit', ROOT):
            with self.subTest(feature=feature):
                self._assert_refused(
                    f'preset small of {ROOT} lists {feature}, which is not its child',
                    _boolean(ROOT, presets=({**SMALL, 'features': (feature,)},)), _module(BASIC),
                )

    def test_a_preset_that_omits_a_dependency_is_refused(self):
        self._assert_refused(
            f'preset small of {ROOT} lists {NEEDS_BASIC} without {BASIC}',
            _boolean(ROOT, presets=({**SMALL, 'features': (NEEDS_BASIC,)},)),
            _module(BASIC), _module(NEEDS_BASIC, requires=(BASIC,)),
        )

    def test_a_preset_without_a_text_field_is_refused(self):
        for field, name in (('id', '#1'), ('label_ar', 'small'), ('label_en', 'small')):
            missing = {other: value for other, value in SMALL.items() if other != field}
            for preset in (missing, {**SMALL, field: ''}):
                with self.subTest(preset=preset):
                    self._assert_refused(
                        f'preset {name} of {ROOT} needs a text {field}', _boolean(ROOT, presets=(preset,)), _module(BASIC),
                    )

    def test_a_preset_field_that_is_not_text_is_refused(self):
        for field, name in (('id', '7'), ('label_ar', 'small'), ('label_en', 'small')):
            with self.subTest(field=field):
                self._assert_refused(
                    f'preset {name} of {ROOT} needs a text {field}',
                    _boolean(ROOT, presets=({**SMALL, field: 7},)), _module(BASIC),
                )

    def test_a_preset_without_a_list_of_features_is_refused(self):
        missing = {name: value for name, value in SMALL.items() if name != 'features'}
        for preset in (missing, {**SMALL, 'features': BASIC}, {**SMALL, 'features': None}):
            with self.subTest(preset=preset):
                self._assert_refused(
                    f'preset small of {ROOT} needs a list of features', _boolean(ROOT, presets=(preset,)), _module(BASIC),
                )

    def test_a_module_with_both_switch_off_warnings_is_accepted(self):
        self._grow_registry(_boolean(ROOT), _module(BASIC, **WARNINGS))
        self.assertEqual(self.features._liwan_feature_children(ROOT), (BASIC,))

    def test_a_switch_off_warning_in_one_language_is_refused(self):
        for field, text in WARNINGS.items():
            for warnings in ({field: text}, {**WARNINGS, field: ''}, {**WARNINGS, field: 7}):
                with self.subTest(warnings=warnings):
                    self._assert_refused(
                        f'{BASIC} needs both off_warning_ar and off_warning_en',
                        _boolean(ROOT), _module(BASIC, **warnings),
                    )

    def test_a_switch_off_warning_without_a_parent_is_refused(self):
        limit = _boolean('zz_app.max_items', type='limit', **WARNINGS)
        for definition in (_boolean(ROOT, **WARNINGS), limit):
            with self.subTest(definition=definition):
                self._assert_refused(f"{definition['key']} has a switch-off warning but no parent", definition)

    def test_a_limit_label_in_one_language_is_refused(self):
        for labels in ({'label_ar': 'حد'}, {'label_en': 'Limit'}, {'label_ar': 'حد', 'label_en': ''}):
            with self.subTest(labels=labels):
                self._assert_refused(
                    'zz_app.max_items needs both label_ar and label_en',
                    _boolean('zz_app.max_items', type='limit', **labels),
                )

    def test_a_limit_with_both_labels_is_accepted(self):
        self._grow_registry(_boolean('zz_app.max_items', type='limit', label_ar='حد', label_en='Limit'))
        self.assertIn('zz_app.max_items', self.features._liwan_limit_keys())

    def test_a_limit_cannot_carry_the_hierarchy_fields(self):
        self._assert_refused(
            f'{BASIC} is a limit', _boolean(ROOT), _module(BASIC, type='limit'),
        )


@tagged('post_install', '-at_install', 'liwan')
class TestFeatureMapCache(FeatureHierarchyCase):
    """The definitions are composed and validated once per registry, and nobody can change the kept map."""

    def _count_compositions(self):
        registry = type(self.features)
        definitions = registry._liwan_feature_definitions
        calls = []

        def counted(model):
            calls.append(model._name)
            return definitions(model)

        self.patch(registry, '_liwan_feature_definitions', counted)
        return calls

    def test_the_definitions_are_validated_once_and_reused(self):
        calls = self._count_compositions()
        first = self.features._liwan_feature_map()
        self.env.registry.clear_cache()  # the frequent access-rights invalidation leaves the map in place
        self.assertIs(self.features._liwan_feature_map(), first)
        self.assertIs(self.features.with_user(self.env.ref('base.public_user'))._liwan_feature_map(), first)
        self.assertEqual(len(calls), 1)

    def test_a_model_setup_validates_again(self):
        # Every module install, upgrade and uninstall sets the models up again.
        calls = self._count_compositions()
        first = self.features._liwan_feature_map()
        calls.clear()
        self.registry._setup_models__(self.env.cr, [])
        self.assertIsNot(self.env['liwan.feature.registry']._liwan_feature_map(), first)
        self.assertTrue(calls)

    def test_patched_definitions_are_seen_only_while_patched(self):
        registry = type(self.features)
        definitions = registry._liwan_feature_definitions
        self.assertNotIn(ROOT, self.features._liwan_feature_map())
        with patch.object(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *_application())):
            self.assertIn(ROOT, self.features._liwan_feature_map())
        self.assertNotIn(ROOT, self.features._liwan_feature_map())

    def test_a_refused_tree_is_refused_on_every_read(self):
        self._grow_registry(_module(BASIC))
        for _attempt in range(2):
            with self.assertRaisesRegex(ValidationError, 'has an unknown parent'):
                self.features._liwan_feature_map()

    def test_the_kept_map_cannot_be_changed(self):
        preset = {**SMALL, 'features': [BASIC]}
        self._grow_registry(_boolean(ROOT, presets=[preset]), _module(BASIC, requires=[]))
        kept = self.features._liwan_feature_map()
        for holder in (kept, kept[ROOT], kept[ROOT]['presets'][0]):
            with self.assertRaises(NotImplementedError):
                holder['zz'] = True
        self.assertEqual(self.features._liwan_feature_requires(BASIC), ())
        self.assertEqual(kept[ROOT]['presets'][0]['features'], (BASIC,))
        preset['features'].append('zz_app.missing')
        self.assertEqual(self.features._liwan_feature_presets(ROOT)[0]['features'], (BASIC,))


@tagged('post_install', '-at_install', 'liwan')
class TestModuleMapCache(TransactionCase):
    """Only immutable module descriptors are kept; installed modules remain an independent live input."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.features = cls.env['liwan.feature.registry']

    def _count_compositions(self, *extra):
        registry = type(self.features)
        definitions = registry._liwan_module_definitions
        calls = []

        def counted(model):
            calls.append(model._name)
            return (*definitions(model), *extra)

        self.patch(registry, '_liwan_module_definitions', counted)
        return calls

    def test_the_definitions_are_validated_once_and_reused(self):
        calls = self._count_compositions()
        first = self.features._liwan_module_map()
        self.env.registry.clear_cache()
        self.assertIs(self.features._liwan_module_map(), first)
        public = self.env.ref('base.public_user')
        self.assertIs(self.features.with_user(public)._liwan_module_map(), first)
        self.assertIs(self.features.with_context(allowed_company_ids=[], lang='ar_001')._liwan_module_map(), first)
        self.assertEqual(len(calls), 1)

    def test_a_model_setup_validates_again(self):
        calls = self._count_compositions()
        first = self.features._liwan_module_map()
        calls.clear()
        self.registry._setup_models__(self.env.cr, [])
        self.assertIsNot(self.env['liwan.feature.registry']._liwan_module_map(), first)
        self.assertTrue(calls)

    def test_patched_definitions_are_seen_only_while_patched(self):
        registry = type(self.features)
        definitions = registry._liwan_module_definitions
        self.assertNotIn('zz_module', self.features._liwan_module_map())
        with patch.object(registry, '_liwan_module_definitions', lambda model: (*definitions(model), {'id': 'zz_module'})):
            self.assertIn('zz_module', self.features._liwan_module_map())
        self.assertNotIn('zz_module', self.features._liwan_module_map())

    def test_invalid_definitions_are_refused_on_every_read(self):
        self._count_compositions({'id': 'zz_module'}, {'id': 'zz_module'})
        for _attempt in range(2):
            with self.assertRaisesRegex(ValidationError, 'duplicate module key zz_module'):
                self.features._liwan_module_map()

    def test_the_kept_map_cannot_be_changed(self):
        descriptor = {'id': 'zz_module', 'metadata': {'labels': ['Module']}}
        self._count_compositions(descriptor)
        kept = self.features._liwan_module_map()
        for holder in (kept, kept['zz_module'], kept['zz_module']['metadata']):
            with self.assertRaises(NotImplementedError):
                holder['zz'] = True
        self.assertEqual(kept['zz_module']['metadata']['labels'], ('Module',))
        descriptor['metadata']['labels'].append('Changed')
        self.assertEqual(kept['zz_module']['metadata']['labels'], ('Module',))

    def test_installed_modules_are_rechecked_after_the_map_is_warm(self):
        self._count_compositions({'id': 'zz_module_a'}, {'id': 'zz_module_b'})
        self.features._liwan_module_map()
        installed = type(self.env['ir.module.module'])
        with patch.object(installed, '_installed', lambda model: {'zz_module_b': 2, 'zz_unregistered': 3}):
            self.assertEqual(self.features._liwan_installed_module_ids(), ('zz_module_b',))
        with patch.object(installed, '_installed', lambda model: {'zz_module_a': 1}):
            self.assertEqual(self.features._liwan_installed_module_ids(), ('zz_module_a',))


@tagged('post_install', '-at_install', 'liwan')
class TestFeatureHierarchyWrites(FeatureHierarchyCase):
    """A stored policy never holds a module without its application or without a module it requires."""

    def setUp(self):
        super().setUp()
        self._grow_registry(*_application())

    def _write(self, **changes):
        self.operator.write({'features': {**self.record.features, **ALL_OFF, **changes}})

    def _install_probe_application(self):
        """Count one more application as installed, so the test needs no real one."""
        registry = type(self.features)
        installed = registry._liwan_installed_module_ids
        self.patch(registry, '_liwan_installed_module_ids', lambda model: (*installed(model), 'zz_late'))
        return 'zz_late'

    def _keys(self, *enabled):
        return {**ALL_OFF, **dict.fromkeys(enabled, True)}

    def _trial(self, fallback):
        # A trial belongs to a SaaS tenant; the stored mode is immutable through the ORM.
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane' WHERE id = %s",
            [self.record.id],
        )
        self.record.invalidate_recordset()
        self.patch(type(self.service), '_liwan_trial_now', lambda service: datetime(2026, 9, 1))
        self.operator.write({
            'trial_ends_at': CUTOFF, 'post_trial_features': fallback,
            'post_trial_modules': [], 'post_trial_digest': FALLBACK_DIGEST,
        })

    def test_a_module_without_its_application_is_refused(self):
        self._write()
        before = dict(self.record.features)
        with self.assertRaisesRegex(ValidationError, f'{BASIC} is on but needs these keys on: {ROOT}'):
            self._write(**self._keys(BASIC))
        self.assertEqual(self.record.features, before)

    def test_a_module_whose_application_key_is_absent_is_refused(self):
        # The keys of an application that is not installed may be absent: absent is not on.
        self._grow_registry(
            _boolean('zz_gone.enabled', owner='zz_gone', module='zz_gone'),
            _module('zz_gone.part', parent='zz_gone.enabled', owner='zz_gone', module='zz_gone'),
        )
        self._write()
        with self.assertRaisesRegex(ValidationError, 'zz_gone.part is on but needs these keys on: zz_gone.enabled'):
            self._write(**{'zz_gone.part': True})

    def test_a_module_without_a_required_module_is_refused(self):
        with self.assertRaisesRegex(ValidationError, f'{NEEDS_BASIC} is on but needs these keys on: {BASIC}'):
            self._write(**self._keys(ROOT, NEEDS_BASIC))

    def test_every_missing_key_of_a_module_is_named(self):
        with self.assertRaisesRegex(ValidationError, f'{NEEDS_BOTH} is on .*: {ROOT}, {BASIC}, {NEEDS_BASIC}'):
            self._write(**self._keys(NEEDS_BOTH))

    def test_a_consistent_set_is_stored_as_given(self):
        for enabled in ((ROOT,), (ROOT, BASIC), (ROOT, BASIC, NEEDS_BASIC), ALL_KEYS):
            with self.subTest(enabled=enabled):
                self._write(**self._keys(*enabled))
                self.assertEqual({key: self.record.features[key] for key in ALL_KEYS}, self._keys(*enabled))

    def test_everything_off_is_accepted(self):
        self._write(**ALL_ON)
        self._write(**ALL_OFF)
        self.assertEqual({key: self.record.features[key] for key in ALL_KEYS}, ALL_OFF)

    def test_closing_unlisted_keys_gives_an_accepted_policy(self):
        app = self._install_probe_application()
        self._grow_registry(
            _boolean('zz_late.enabled', owner=app, module=app),
            _module('zz_late.part', parent='zz_late.enabled', owner=app, module=app),
        )
        completed = self.service._liwan_close_unlisted_features({**self.record.features, **ALL_OFF})
        self.assertIs(completed['zz_late.enabled'], False)
        self.assertIs(completed['zz_late.part'], False)
        self.assertEqual(self.service._liwan_validate_features(completed), completed)

    def test_a_module_registered_late_stays_closed_under_a_closed_application(self):
        app = self._install_probe_application()
        self._write()
        self._grow_registry(_boolean('zz_late.enabled', owner=app, module=app))
        self.assertTrue(self.record._liwan_register_missing_features())
        self._grow_registry(_module('zz_late.part', parent='zz_late.enabled', owner=app, module=app))
        self.assertTrue(self.record._liwan_register_missing_features())
        self.assertIs(self.record.features['zz_late.enabled'], False)
        self.assertIs(self.record.features['zz_late.part'], False)

    def test_the_legacy_grants_are_consistent(self):
        for selected in ((), self.features._liwan_installed_module_ids()):
            with self.subTest(selected=selected):
                features = self.service._liwan_legacy_features_for(selected)
                self.assertEqual(self.service._liwan_validate_features(features), features)

    def test_a_switched_off_module_stays_readable(self):
        self._write(**ALL_ON)
        self._write(**self._keys(ROOT))
        self.assertIn(BASIC, self.record.retained_read_features)
        self.service.require_read(BASIC)
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require(BASIC)
        self.assertEqual(error.exception.code, 'feature_not_included')
        self._write(**ALL_OFF)
        self.service.require_read(ROOT)
        self.service.require_read(BASIC)

    def test_the_retained_list_is_not_subject_to_the_rule(self):
        self.operator.write({
            'features': {**self.record.features, **ALL_OFF}, 'retained_read_features': [NEEDS_BASIC],
        })
        self.assertEqual(self.record.retained_read_features, [NEEDS_BASIC])

    def test_an_inconsistent_trial_fallback_is_refused(self):
        self._write(**ALL_ON)
        for enabled, needed in (((BASIC,), ROOT), ((ROOT, NEEDS_BASIC), BASIC)):
            with self.subTest(enabled=enabled), self.assertRaisesRegex(ValidationError, f'needs these keys on: {needed}'):
                self._trial({**self.record.features, 'branches.extra_limit': 0, **self._keys(*enabled)})
        self.assertFalse(self.record.post_trial_features)

    def test_a_consistent_trial_fallback_is_applied(self):
        self._write(**ALL_ON)
        for enabled in ((), (ROOT, BASIC)):
            fallback = {**self.record.features, 'branches.extra_limit': 0, **self._keys(*enabled)}
            self._trial(fallback)
            self.assertEqual({key: self.record.post_trial_features[key] for key in ALL_KEYS}, self._keys(*enabled))
        self.patch(type(self.service), '_liwan_trial_now', lambda service: CUTOFF)
        self.assertTrue(self.operator._liwan_apply_post_trial())
        self.assertEqual({key: self.record.features[key] for key in ALL_KEYS}, self._keys(ROOT, BASIC))
