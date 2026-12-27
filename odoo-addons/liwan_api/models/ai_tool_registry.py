# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
import unicodedata

from odoo import api, models
from odoo.exceptions import ValidationError

TOOL_KINDS = ('read', 'write_light', 'draft')
ROUTE_METHODS = ('GET', 'POST', 'PATCH')
MAP_SECTIONS = ('path', 'query', 'body')
TOOL_NAME = re.compile(r'^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$')
SUMMARY_PATH = re.compile(r'^[a-z_][a-z0-9_]*(\[\])?(\.[a-z_][a-z0-9_]*(\[\])?)*$')
PLACEHOLDER = re.compile(r'\{([a-z_][a-z0-9_]*)\}')
REQUIRED_TEXT = ('owner', 'capability', 'feature_key', 'description_ar', 'description_en')
# Platform constant, the outbound data policy (spec 2026-11-04 §6.12): these fields never reach any model provider,
# whoever's provider or key it is and whatever an application declares. A result_summary path with one of these segments
# is refused when the registry loads; phase 5 refuses them as indexable sources too. The groups follow the PDPL sensitive
# categories, then official ID documents, then the identifiers the owner blocked (identity, bank, compensation), then private
# contact data, free text and file content. Mobile and email stay blocked here and the Nuxt content scan tokenizes whatever
# free text still carries.
SENSITIVE_FIELDS = frozenset({
    # health
    'health', 'medical', 'medical_notes', 'diagnosis', 'disease', 'illness', 'sick', 'sick_leave', 'disability',
    'blood_type', 'pregnancy', 'medication', 'allergies', 'insurance_class', 'treatment', 'treatments', 'therapy',
    'mental_health', 'psychiatric',
    # clinical records and patient identity
    'complaint', 'complaints', 'symptoms', 'vitals', 'prescription', 'prescriptions', 'treatment_plan', 'treatment_plans',
    'lab_result', 'lab_results', 'risk_level', 'safety_plan', 'therapy_notes', 'report_body', 'medical_report',
    'medical_reports', 'identity_number', 'l10n_sa_edi_additional_identification_number',
    # biometric and genetic
    'biometric', 'fingerprint', 'face_image', 'face_template', 'genetic', 'dna',
    # credit
    # (an accounting line's debit/credit amount is not credit data and stays allowed)
    'credit_score', 'credit_history', 'credit_rating', 'credit_limit', 'debt', 'loan', 'loans',
    # religious, intellectual or political belief, ethnic origin, unknown parentage
    'religion', 'belief', 'sect', 'political', 'political_view', 'political_opinion', 'political_affiliation', 'ideology',
    'ethnicity', 'ethnic_origin', 'race', 'tribe', 'parentage',
    # security and criminal
    'criminal', 'criminal_record', 'conviction', 'convictions', 'police_record', 'security_check',
    # official ID documents and their copies
    'passport', 'passport_copy', 'id_card', 'id_copy', 'id_document', 'iqama_copy', 'national_id_copy', 'residence_permit',
    # identity numbers
    'identification_id', 'ssnid', 'passport_id', 'iqama', 'iqama_number', 'national_id', 'permit_no', 'visa_no',
    'border_number',
    # bank
    'iban', 'acc_number', 'bank_account', 'bank_account_id', 'bank_ids', 'partner_bank_id',
    # compensation
    'wage', 'salary', 'payslip', 'payslips', 'gosi', 'allowance', 'allowances', 'net_wage', 'gross_wage', 'compensation',
    # private contact data
    'private_phone', 'private_email', 'private_street', 'phone', 'mobile', 'email',
    # free text (``description`` stays allowed: it is scanned as prose)
    'notes', 'memo', 'note', 'reason', 'comment', 'comments', 'body', 'remarks',
    # file content
    'attachment', 'attachments', 'datas', 'image', 'image_1920', 'avatar', 'file', 'file_data', 'file_content', 'raw',
})
# Shared input schemas for the applications' tools.
PAGE_SCHEMA = {'type': 'integer', 'minimum': 1, 'maximum': 50}
QUERY_SCHEMA = {'type': 'string', 'maxLength': 120}
DATE_SCHEMA = {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2}$'}
EXTERNAL_KINDS = ('write_light', 'draft')
# A name or value quoted in a confirmation sentence is cut to this many characters, the ellipsis included.
PREVIEW_TEXT_LIMIT = 80
# First strong isolate and pop directional isolate: a quoted value keeps its own direction and cannot reorder the sentence.
ISOLATE_START, ISOLATE_END = '\u2068', '\u2069'
JOINERS = ('\u200c', '\u200d')  # zero-width non-joiner and joiner: kept between letters, where Persian and Arabic words need them
# Characters that draw as blank but are letters, marks or symbols to Unicode: Hangul fillers, the braille blank and the
# combining grapheme joiner. They pass the control and format filter, so they are named here.
BLANK_FILLERS = frozenset('\u3164\u115f\u1160\uffa0\u2800\u034f')
# The quotes of the sentences, made harmless inside a quoted value so the value cannot close its own quote.
QUOTE_LOOKALIKES = str.maketrans({'«': '‹', '»': '›', '"': '″'})


def _letter(char):
    return unicodedata.category(char)[0] in 'LM'


def clip_text(text, limit=PREVIEW_TEXT_LIMIT):
    """``text`` as a confirmation sentence may quote it, or ``''`` when nothing visible is left (the caller then uses a plain
    wording that names no value).

    It is one line with no control or format characters (the bidi overrides, zero-width spaces and the like), except a
    zero-width joiner between two letters; the quote characters of the sentences are swapped for look-alikes; it is cut to
    ``limit`` characters with an ellipsis, counted without the isolate marks that wrap the result.
    """
    line = ' '.join(str(text).split())
    kept = []
    for index, char in enumerate(line):
        if char in JOINERS:
            following = line[index + 1:index + 2]
            if kept and following and _letter(kept[-1]) and _letter(following):
                kept.append(char)
        elif unicodedata.category(char) not in ('Cc', 'Cf') and char not in BLANK_FILLERS:
            kept.append(char)
    visible = ' '.join(''.join(kept).translate(QUOTE_LOOKALIKES).split())
    if not visible:
        return ''
    if len(visible) > limit:
        visible = f'{visible[:limit - 1]}…'
    return f'{ISOLATE_START}{visible}{ISOLATE_END}'


def read_tool(owner, feature_key, name, capability, description, path, properties, query, summary, required=()):
    """The descriptor of a read tool over one GET route: ``description`` is ``(arabic, english)``, ``query`` maps the
    route's query parameters to inputs (``$name``) or constants, and non-empty ``required`` names the mandatory inputs."""
    input_schema = {'type': 'object', 'properties': properties, 'additionalProperties': False}
    if required:
        input_schema['required'] = list(required)
    return {
        'name': name, 'owner': owner, 'kind': 'read', 'capability': capability, 'feature_key': feature_key,
        'description_ar': description[0], 'description_en': description[1],
        'route': {'method': 'GET', 'path': path},
        'input_schema': input_schema,
        'input_map': {'query': query} if query else {},
        'result_summary': summary,
    }


class LiwanAiToolRegistry(models.AbstractModel):
    """LiwanOS AI tools, composed through ``super()`` like ``liwan.feature.registry``.

    The registration contract lives in the foundation so an application declares its tools in its own addon without
    depending on liwan_ai; liwan_ai, when installed, offers them and runs them. Each application declares here:
    a name, the capability its route already checks, the route and how the
    model's inputs map onto it, and the whitelist of result fields the model
    may read. A tool outside this registry does not exist for the AI service.

    A write_light or draft tool also declares ``preview``: the name of a ``_liwan_*`` method of this registry, defined in
    the owning addon, that takes the validated input and returns the ``{'ar', 'en'}`` sentence of the confirmation
    card. It reads with the caller's own environment (record rules and company apply) and is never serialized; a read
    tool has none, its card shows its catalog description.
    """
    _name = 'liwan.ai.tool.registry'
    _description = 'LiwanOS AI tool registry'
    _liwan_scope = 'global'

    @api.model
    def _liwan_ai_tool_definitions(self):
        """Pure descriptors; never a process-global set."""
        return ()

    def _liwan_ai_error(self, name, message):
        raise ValidationError(self.env._('liwan_ai: tool %(name)s: %(message)s', name=name, message=message))

    @api.model
    def _liwan_ai_validate(self, item):
        name = item.get('name')
        if not isinstance(name, str) or not TOOL_NAME.match(name):
            self._liwan_ai_error(repr(name), 'name must be <app>.<verb_object>')
        for field in REQUIRED_TEXT:
            if not item.get(field) or not isinstance(item[field], str):
                self._liwan_ai_error(name, f'missing {field}')
        # The prefix is the key of the tool's agent (the AI service routes by it): the application id, or one of the
        # application's own agents (``<app>_<agent>``).
        app = item['owner'].removeprefix('liwan_')
        prefix = name.split('.')[0]
        if prefix != app and not prefix.startswith(f'{app}_'):
            self._liwan_ai_error(name, f"name prefix must match owner {item['owner']}")
        kind = item.get('kind')
        if kind not in TOOL_KINDS:
            self._liwan_ai_error(name, f'kind must be one of {TOOL_KINDS}')
        preview = item.get('preview')
        if kind == 'read':
            if preview is not None:
                self._liwan_ai_error(name, 'a read tool has no preview')
        elif not isinstance(preview, str) or not preview.startswith('_liwan_') or not callable(getattr(self, preview, None)):
            self._liwan_ai_error(name, 'a write_light or draft tool declares preview: a _liwan_ method of this registry')
        schema = item.get('input_schema')
        if not isinstance(schema, dict) or schema.get('type') != 'object' or not isinstance(schema.get('properties'), dict):
            self._liwan_ai_error(name, 'input_schema must be a JSON Schema object with properties')
        # Inputs the AI service adds itself (the knowledge candidates): mapped like an input, never offered to the model.
        service_inputs = item.get('service_inputs', ())
        if not isinstance(service_inputs, (list, tuple)) or not all(isinstance(key, str) for key in service_inputs):
            self._liwan_ai_error(name, 'service_inputs must be a list of input names')
        properties = set(schema['properties']) | set(service_inputs)
        if not isinstance(item.get('external', False), bool):
            self._liwan_ai_error(name, 'external must be a boolean')
        if not isinstance(item.get('platform', False), bool) or (item.get('platform') and kind != 'read'):
            self._liwan_ai_error(name, 'platform must be a boolean and only a read tool is a platform tool')
        if item.get('setting') is not None and not isinstance(item['setting'], str):
            self._liwan_ai_error(name, 'setting must be the name of a boolean field of the AI settings')
        if item.get('external') and kind not in EXTERNAL_KINDS:
            self._liwan_ai_error(name, 'a tool that reaches an outside party is a write_light or draft tool')
        if kind == 'draft':
            if item.get('route') is not None:
                self._liwan_ai_error(name, 'a draft tool has no route')
            target = item.get('draft_target')
            if not isinstance(target, str) or not target.startswith('/'):
                self._liwan_ai_error(name, 'draft_target must be an absolute page path')
            # The record an approved draft creates lives in this model: the approval names it by id and the audit
            # verifies the caller can read it (issue #556). Declared here because only the owning application knows it.
            model = item.get('draft_model')
            if not isinstance(model, str) or model not in self.env:
                self._liwan_ai_error(name, 'draft_model must be a registered Odoo model')
            if item.get('input_map') or item.get('result_summary'):
                self._liwan_ai_error(name, 'a draft tool has no input_map or result_summary')
            return
        if item.get('draft_target') is not None or item.get('draft_model') is not None:
            self._liwan_ai_error(name, 'only a draft tool has a draft_target or a draft_model')
        route = item.get('route')
        if not isinstance(route, dict) or route.get('method') not in ROUTE_METHODS or not str(route.get('path', '')).startswith('/api/v1/'):
            self._liwan_ai_error(name, 'route must be {method, path} under /api/v1/')
        if kind == 'read' and route['method'] == 'PATCH':
            self._liwan_ai_error(name, 'a read tool must use GET, or POST with a body')
        if kind == 'read' and route['method'] == 'POST' and 'body' not in (item.get('input_map') or {}):
            self._liwan_ai_error(name, 'a read tool that uses POST maps its inputs to the body')
        if kind == 'write_light' and route['method'] == 'GET':
            self._liwan_ai_error(name, 'a write_light tool must not use GET')
        input_map = item.get('input_map') or {}
        if not isinstance(input_map, dict) or set(input_map) - set(MAP_SECTIONS):
            self._liwan_ai_error(name, f'input_map sections must be among {MAP_SECTIONS}')
        for section, values in input_map.items():
            if not isinstance(values, dict):
                self._liwan_ai_error(name, f'input_map.{section} must be an object')
            for value in values.values():
                if isinstance(value, str) and value.startswith('$') and value[1:] not in properties:
                    self._liwan_ai_error(name, f'input_map references unknown input {value[1:]}')
        placeholders = set(PLACEHOLDER.findall(route['path']))
        unmapped = placeholders - set(input_map.get('path') or {})
        if unmapped:
            self._liwan_ai_error(name, f'path placeholder {sorted(unmapped)[0]} is not mapped')
        summary = item.get('result_summary')
        if not isinstance(summary, (list, tuple)) or not summary:
            self._liwan_ai_error(name, 'result_summary must be a non-empty list of paths')
        for path in summary:
            if not isinstance(path, str) or not SUMMARY_PATH.match(path):
                self._liwan_ai_error(name, f'result_summary path {path!r} is invalid')

    @api.model
    def _liwan_ai_blocked_fields(self):
        """Every field name no result may carry: the platform constant and each agent's own sensitive fields. The Nuxt
        executor strips these keys at any depth of a result, so a summary path that ends on a whole object cannot carry
        one either (spec 2026-11-04 §6.12, layer 1)."""
        agents = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map().values()
        return sorted(SENSITIVE_FIELDS.union(*(agent.get('sensitive_fields', ()) for agent in agents)))

    @api.model
    def _liwan_ai_blocked_capability(self, capabilities):
        """The first of ``capabilities`` that any agent declares sensitive, or ``None``. A declared entry is a capability
        key or a prefix of keys (``app.resource`` covers ``app.resource.read``), and it binds every application's tools and
        knowledge sources."""
        agents = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map().values()
        declared = [entry for agent in agents for entry in agent.get('sensitive_capabilities', ())]
        return next((
            capability for capability in capabilities
            if any(capability == entry or capability.startswith(f'{entry}.') for entry in declared)
        ), None)

    @api.model
    def _liwan_ai_check_sensitive(self, item, agent):
        """Refuse a tool behind a sensitive capability, and a result field that is sensitive by platform rule or by its
        agent's declaration."""
        if self._liwan_ai_blocked_capability([item['capability']]):
            self._liwan_ai_error(item['name'], f"capability {item['capability']} is sensitive")
        sensitive = SENSITIVE_FIELDS | set(agent.get('sensitive_fields', ()))
        for path in item.get('result_summary') or ():
            hit = next((segment for segment in path.replace('[]', '').split('.') if segment in sensitive), None)
            if hit:
                self._liwan_ai_error(item['name'], f'result_summary exposes the sensitive field {hit}')

    @api.model
    def _liwan_ai_tool_map(self):
        agents = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map()
        tools = {}
        for item in self._liwan_ai_tool_definitions():
            self._liwan_ai_validate(item)
            # A platform tool belongs to no agent: every conversation offers it (the knowledge search).
            agent = {} if item.get('platform') else agents.get(self._liwan_ai_agent_key(item))
            if agent is None:
                self._liwan_ai_error(item['name'], f"owner {item['owner']} registers no agent")
            if agent and agent['owner'] != item['owner']:
                # ``<app>_<agent>`` keying must not let a tool join another addon's agent.
                self._liwan_ai_error(item['name'], f"agent {agent['key']} belongs to {agent['owner']}, not to {item['owner']}")
            self._liwan_ai_check_sensitive(item, agent)
            if item['name'] in tools:
                self._liwan_ai_error(item['name'], f"duplicate tool {item['name']}")
            tools[item['name']] = item
        return tools

    @staticmethod
    def _liwan_ai_agent_key(item):
        """The agent that owns the tool (the prefix of its name), or ``None`` for a platform tool."""
        return None if item.get('platform') else item['name'].split('.')[0]
