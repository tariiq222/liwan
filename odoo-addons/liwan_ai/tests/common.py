# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Test-only tools for liwan_ai's own tests.

liwan_ai knows no application, so its tests register probe tools for the length
of one test (``self.patch`` on the registry), gated by the platform probe
feature and by capability keys the test grants through a patched
``_liwan_has_capability``. The tests behave the same with or without an
application installed.
"""
import os
from unittest.mock import patch

from odoo import fields
from odoo.fields import Command

from odoo.addons.liwan_ai.models import consent_text
from odoo.addons.liwan_ai.models.access_service import AI_SETTINGS_MANAGE
from odoo.addons.liwan_ai.models.knowledge_indexer import KNOWLEDGE_FEATURE
from odoo.addons.liwan_ai.models.tool_registry import ASSIST_KINDS
from odoo.addons.liwan_ai.models.usage_key import USAGE_KEY_ENV, usage_bearer
from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    register_probe_feature,
    set_probe_feature,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

# The deployment root the tests configure: bytes 0x00..0x1f, the vector shared with apps/web.
USAGE_TEST_ROOT = bytes(range(32)).hex()
READ_CAP = 'probe.things.read'
WRITE_CAP = 'probe.things.write'
CREATE_CAP = 'probe.things.create'


def configure_usage_root(case, root=USAGE_TEST_ROOT):
    """Set ``LIWAN_AI_USAGE_KEY`` to ``root`` (``None`` removes it) for the length of one test."""
    patcher = patch.dict(os.environ)
    patcher.start()
    case.addCleanup(patcher.stop)
    if root is None:
        os.environ.pop(USAGE_KEY_ENV, None)
    else:
        os.environ[USAGE_KEY_ENV] = root


def usage_key(case):
    """The bearer the usage recorder presents for the database of ``case`` under the configured root."""
    return usage_bearer(case.env.cr.dbname)


PROBE_AGENT = {
    'key': 'probe',
    'owner': 'liwan_probe',
    'feature_key': PROBE_FEATURE,
    'name_ar': 'وكيل التجربة',
    'name_en': 'Probe agent',
    'description_ar': 'يجيب عن الأشياء',
    'description_en': 'Answers about things',
    'instructions_ar': 'أجب عن الأشياء فقط.',
    'instructions_en': 'Answer about things only.',
    'pages': ['things'],
    'sensitive_fields': ['secret_note'],
}

# The preview methods of the probe write and draft tools, installed on the registry for the length of one test.
PROBE_PREVIEWS = {
    '_liwan_probe_preview_rename': lambda model, tool_input: {
        'ar': f"سأعيد تسمية الشيء رقم {tool_input['thing_id']} إلى «{tool_input['name']}»",
        'en': f"I will rename thing #{tool_input['thing_id']} to \"{tool_input['name']}\"",
    },
    '_liwan_probe_preview_draft': lambda model, tool_input: {
        'ar': f"مسودة شيء باسم «{tool_input['name']}»", 'en': f"Thing draft named \"{tool_input['name']}\"",
    },
}

PROBE_TOOLS = (
    {
        'name': 'probe.list_things',
        'owner': 'liwan_probe',
        'kind': 'read',
        'capability': READ_CAP,
        'feature_key': PROBE_FEATURE,
        'route': {'method': 'GET', 'path': '/api/v1/probe/things'},
        'input_schema': {
            'type': 'object',
            'properties': {'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50}},
            'additionalProperties': False,
        },
        'input_map': {'query': {'limit': '$limit', 'filter': 'mine'}},
        'description_ar': 'يعرض الأشياء',
        'description_en': 'List things',
        'result_summary': ['items[].id', 'items[].name', 'total'],
    },
    {
        'name': 'probe.rename_thing',
        'owner': 'liwan_probe',
        'kind': 'write_light',
        'capability': WRITE_CAP,
        'feature_key': PROBE_FEATURE,
        'route': {'method': 'PATCH', 'path': '/api/v1/probe/things/{thing_id}'},
        'input_schema': {
            'type': 'object',
            'properties': {'thing_id': {'type': 'integer'}, 'name': {'type': 'string'}},
            'required': ['thing_id', 'name'],
            'additionalProperties': False,
        },
        'input_map': {'path': {'thing_id': '$thing_id'}, 'body': {'name': '$name'}},
        'description_ar': 'يعيد تسمية شيء',
        'description_en': 'Rename a thing',
        'result_summary': ['id', 'name'],
        'preview': '_liwan_probe_preview_rename',
    },
    {
        'name': 'probe.draft_thing',
        'owner': 'liwan_probe',
        'kind': 'draft',
        'capability': CREATE_CAP,
        'feature_key': PROBE_FEATURE,
        'draft_target': '/things/new',
        # The model an approved draft's record lives in, which the audit verifies the approval against.
        'draft_model': 'res.partner',
        'input_schema': {
            'type': 'object',
            'properties': {'name': {'type': 'string'}},
            'required': ['name'],
            'additionalProperties': False,
        },
        'description_ar': 'يجهّز مسودة شيء',
        'description_en': 'Draft a thing',
        'preview': '_liwan_probe_preview_draft',
    },
)


PROBE_SOURCE = {
    'model': 'res.partner',
    'owner': 'liwan_probe',
    'feature_key': PROBE_FEATURE,
    'title_field': 'name',
    'indexer_capabilities': ['ai.use'],
    'fields': ['function', 'comment', 'type', 'parent_id'],
    'label_ar': 'جهات الاتصال',
    'label_en': 'Contacts',
}

# The queue and its check function, copied verbatim from CREATE_KNOWLEDGE in
# apps/ai-service/src/liwan_ai_service/knowledge.py (the service bootstrap creates them in schema liwan_ai). Only the
# index table is left out: it needs pgvector, which Odoo never touches. Keep this in step with that file.
KNOWLEDGE_QUEUE_STATEMENTS = (
    # A CHECK cannot hold a subquery, so the shape of the chunk array (1 to 20 strings of 1 to 2000 characters, the
    # limits of Odoo's chunker) is one immutable function. Odoo's insert of a malformed row fails; nothing is dropped.
    """
CREATE OR REPLACE FUNCTION ai_knowledge_chunks_ok(chunks jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE AS $check$
SELECT CASE WHEN jsonb_typeof(chunks) = 'array' THEN
    jsonb_array_length(chunks) BETWEEN 1 AND 20
    AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(chunks) AS chunk
                    WHERE jsonb_typeof(chunk) <> 'string' OR char_length(chunk #>> '{}') NOT BETWEEN 1 AND 2000)
ELSE false END
$check$
""",
    # Written by Odoo's database role (INSERT only, granted below); drained by the service, which deletes what it indexed.
    ("CREATE TABLE IF NOT EXISTS ai_knowledge_queue (id BIGSERIAL PRIMARY KEY,"
    " kind TEXT NOT NULL CHECK (kind IN ('upsert', 'delete', 'reset')),"
    " model TEXT, res_id BIGINT, company_id BIGINT, chunks JSONB,"
    " created_at TIMESTAMPTZ NOT NULL DEFAULT now(),"
    " CHECK (kind <> 'reset' OR (model IS NULL AND res_id IS NULL AND chunks IS NULL)),"
    " CHECK (kind <> 'delete' OR (model IS NOT NULL AND res_id IS NOT NULL AND chunks IS NULL)),"
    " CHECK (kind <> 'upsert' OR (model IS NOT NULL AND res_id IS NOT NULL AND company_id IS NOT NULL"
    " AND chunks IS NOT NULL AND ai_knowledge_chunks_ok(chunks))))"),
)


def create_knowledge_queue(cr):
    """Create schema ``liwan_ai`` and the service's queue in it, as the service does with ``search_path`` on that schema."""
    cr.execute('CREATE SCHEMA IF NOT EXISTS liwan_ai')
    cr.execute("SELECT current_setting('search_path')")
    previous = cr.fetchone()[0]
    cr.execute("SELECT set_config('search_path', 'liwan_ai', true)")
    try:
        for statement in KNOWLEDGE_QUEUE_STATEMENTS:
            cr.execute(statement)
    finally:
        cr.execute("SELECT set_config('search_path', %s, true)", [previous])


class AiProbe:
    """Mixin for TransactionCase and HttpCase classes; call ``_install_probe`` in ``setUp``.

    ``self.granted`` is the set of capability keys the patched access service
    grants to every user; tests add and remove keys to shape what a user sees.
    """

    def _start_run(self, user, conversation_id, kind='message', company=None, at=None, billing='platform'):
        """The id of the message row that started a turn of ``user`` in ``company`` (``at``, naive UTC, defaults to now), the
        turn's existing row when it already has one: the proof every usage receipt of the turn names in ``turn_id``
        (``liwan.ai.usage._liwan_ai_require_turns``). A ``message`` row is billed ``billing``, a free agent's ``setup``.
        Written in SQL because a test of the recorder is not about the gates a real start passes."""
        company = company or user.company_id
        billing = 'setup' if kind in ASSIST_KINDS else billing
        self.env.cr.execute(
            'SELECT id FROM liwan_ai_audit WHERE company_id = %s AND user_id = %s AND conversation_id = %s AND kind = %s AND billing = %s',
            [company.id, user.id, conversation_id, kind, billing],
        )
        existing = self.env.cr.fetchone()
        if existing:
            return existing[0]
        at = at or fields.Datetime.now()
        self.env.cr.execute(
            'INSERT INTO liwan_ai_audit (company_id, user_id, conversation_id, kind, billing, result, create_uid, create_date, write_uid, write_date)'
            " VALUES (%s, %s, %s, %s, %s, 'ok', %s, %s, %s, %s) RETURNING id",
            [company.id, user.id, conversation_id, kind, billing, user.id, at, user.id, at],
        )
        return self.env.cr.fetchone()[0]

    def _grant_ai_use(self, user):
        """Give ``user`` the capability group that the ACL and record rule of ``liwan.ai.audit`` follow."""
        user.write({'group_ids': [Command.link(self.env.ref('liwan_ai.group_cap_ai_use').id)]})

    def _grant_ai_settings(self, user):
        """Make ``user`` an AI settings manager: the ACL group, and the capability for that user alone."""
        user.write({'group_ids': [Command.link(self.env.ref('liwan_ai.group_cap_ai_settings_manage').id)]})
        self.settings_managers |= user

    def _install_knowledge(self, queue=True, sources=(PROBE_SOURCE,)):
        """Declare ``sources`` (none: keep the installed applications' own) and turn the knowledge on: the queue table, a signed
        acknowledgement, the setting and the feature."""
        if sources is not None:
            self.patch(type(self.env['liwan.ai.knowledge.registry']), '_liwan_ai_knowledge_sources', lambda model: list(sources))
        if queue:
            create_knowledge_queue(self.env.cr)
        self.env['liwan.ai.consent'].create({
            'user_id': self.env.uid, 'signed_at': fields.Datetime.now(),
            'text_version': consent_text.CONSENT_VERSION, 'text_hash': consent_text.CONSENT_TEXT_HASH,
        })
        self.env['liwan.ai.settings']._liwan_current().knowledge_enabled = True
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), KNOWLEDGE_FEATURE: True},
        })

    def _queue(self, model=None):
        """The queue rows (kind, res_id, chunks) of the test's own records; pass the model to leave other rows out."""
        self.env.cr.execute('SELECT kind, model, res_id, company_id, chunks FROM liwan_ai.ai_knowledge_queue ORDER BY id')
        return [row for row in self.env.cr.fetchall() if model is None or row[1] in (model, None)]

    def _install_probe(self, tools=PROBE_TOOLS, agents=(PROBE_AGENT,)):
        configure_usage_root(self)
        self.granted = set()
        self.patch(type(self.env['liwan.ai.agent.registry']), '_liwan_ai_agent_definitions', lambda model: agents)
        self.settings_managers = self.env['res.users']
        self.branch_settings_managers = self.env['res.users']
        registry = type(self.env['liwan.ai.tool.registry'])
        self.patch(registry, '_liwan_ai_tool_definitions', lambda model: tools)
        for name, method in PROBE_PREVIEWS.items():
            self.startPatcher(patch.object(registry, name, method, create=True))
        access = type(self.env['liwan.access.service'])
        original = access._liwan_has_capability

        def has_capability(model, user, key, record=None, company=None):
            if key == AI_SETTINGS_MANAGE:
                # A branch manager holds the capability everywhere but in the tenant's root company.
                root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
                if user in self.branch_settings_managers:
                    return company != root
                return user in self.settings_managers
            if key in {READ_CAP, WRITE_CAP, CREATE_CAP}:
                return key in self.granted
            return original(model, user, key, record=record, company=company)

        self.patch(access, '_liwan_has_capability', has_capability)
        register_probe_feature(self)
        set_probe_feature(self)


def lend_probe(case):
    """Give ``case`` the helpers of ``AiProbe`` without inheriting it.

    A test module of an application must import without liwan_ai, so it cannot name ``AiProbe`` as a base class. Its
    knowledge tests skip without the engine first, then import this function and call it in ``setUp``."""
    for name in ('_grant_ai_use', '_install_knowledge', '_queue', '_install_probe'):
        setattr(case, name, getattr(AiProbe, name).__get__(case))
