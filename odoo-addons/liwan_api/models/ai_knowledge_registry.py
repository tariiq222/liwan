# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError

from .ai_agent_registry import CAPABILITY_KEY

KNOWLEDGE_FIELD_TYPES = ('char', 'text', 'html', 'selection', 'many2one')
KNOWLEDGE_TEXT = ('model', 'owner', 'feature_key', 'title_field', 'label_ar', 'label_en')


class LiwanAiKnowledgeRegistry(models.AbstractModel):
    """The record models the assistant may search (spec 2026-11-04 §6.3, §6.6), composed through ``super()``.

    The registration contract lives in the foundation so an application declares its sources in its own addon without
    depending on liwan_ai. Each application declares the models of its own it lets the AI index, the text
    fields that make up a record's knowledge text, and the capabilities of its own (``indexer_capabilities``) that its
    record rules and routes ask of a reader. A declaration is data only: it never names a sensitive field (the platform
    constant and the owner's agent declaration) or a capability an agent declares sensitive, and liwan_ai names no
    application capability itself.
    """
    _name = 'liwan.ai.knowledge.registry'
    _description = 'LiwanOS AI knowledge registry'
    _liwan_scope = 'global'

    @api.model
    def _liwan_ai_knowledge_sources(self):
        """Pure descriptors; never a process-global set."""
        return []

    def _liwan_ai_error(self, model, message):
        raise ValidationError(self.env._('liwan_ai: knowledge source %(model)s: %(message)s', model=model, message=message))

    @api.model
    def _liwan_ai_knowledge_validate(self, item):
        model_name = item.get('model')
        for name in KNOWLEDGE_TEXT:
            if not item.get(name) or not isinstance(item[name], str):
                self._liwan_ai_error(repr(model_name), f'missing {name}')
        model = self.env.get(model_name)
        if model is None:
            self._liwan_ai_error(model_name, 'the model does not exist')
        if not isinstance(item.get('fields'), (list, tuple)) or not item['fields']:
            self._liwan_ai_error(model_name, 'fields must be a non-empty list')
        capabilities = item.get('indexer_capabilities')
        # Only well-formed here: a source names what its application asks of a reader, and a capability of an application
        # that is not installed is simply not registered and not held.
        if (not isinstance(capabilities, (list, tuple)) or not capabilities
                or not all(isinstance(key, str) and CAPABILITY_KEY.match(key) for key in capabilities)):
            self._liwan_ai_error(model_name, 'indexer_capabilities must be a list of capability keys')
        tools = self.env['liwan.ai.tool.registry']
        blocked = tools._liwan_ai_blocked_capability(capabilities)
        if blocked:
            self._liwan_ai_error(model_name, f'capability {blocked} is sensitive')
        # The one list of blocked fields (spec 2026-11-04 §6.12): no source may index what no tool result may carry.
        sensitive = set(tools._liwan_ai_blocked_fields())
        for name in (item['title_field'], *item['fields']):
            if name in sensitive:
                self._liwan_ai_error(model_name, f'{name} is a sensitive field')
            field = model._fields.get(name)
            if field is None or field.type not in KNOWLEDGE_FIELD_TYPES:
                self._liwan_ai_error(model_name, f'{name} is not a field of type {KNOWLEDGE_FIELD_TYPES}')
        company = model._fields.get('company_id')
        if company is None or company.type != 'many2one' or company.comodel_name != 'res.company':
            self._liwan_ai_error(model_name, 'the model must have a company_id')

    @api.model
    def _liwan_ai_knowledge_map(self):
        sources = {}
        for item in self._liwan_ai_knowledge_sources():
            self._liwan_ai_knowledge_validate(item)
            if item['model'] in sources:
                self._liwan_ai_error(item['model'], 'duplicate source')
            sources[item['model']] = item
        return sources

    @api.model
    def _liwan_ai_knowledge_changed(self, records, vals=None):
        """Hook an application calls after it creates or writes ``records`` (``vals``: the written values); the index of
        liwan_ai marks them when it is installed, and nothing happens without it."""

    @api.model
    def _liwan_ai_knowledge_forget(self, records):
        """Hook an application calls before it deletes ``records``; the index of liwan_ai drops them when it is installed,
        and nothing happens without it."""
