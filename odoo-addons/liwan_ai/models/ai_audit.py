# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import math
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.liwan_ai.models.access_service import AI_USE
from odoo.addons.liwan_ai.models.tool_registry import ASSIST_KINDS
from odoo.addons.liwan_ai.models.usage_key import usage_recordable
from odoo.addons.liwan_api.models.ai_agent_registry import (
    AI_SERVICE_FEATURE,
    CORE_AGENT,
)
from odoo.addons.liwan_api.models.ai_tool_registry import TOOL_KINDS
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.read_only_guard import write_refusal
from odoo.addons.liwan_platform.models.usage_window import month_label, month_window

# A user message of an ordinary conversation, or of a setup or help conversation (counted against the vendor's assistance budget).
MESSAGE_KINDS = ('message', *ASSIST_KINDS)
AUDIT_KINDS = (*MESSAGE_KINDS, *TOOL_KINDS)
# The kinds of a message that starts a run: the paid assistant's `message` and the setup agent's `setup`, which changes settings.
# A `help` message starts the free agent that a read-only tenant keeps, while that agent is available to the caller.
RUN_KINDS = ('message', 'setup')
MONTHLY_MESSAGES = 'ai.messages.monthly'
ASSIST_MONTHLY = 'ai.assist.monthly'
PER_USER_MESSAGES = 'ai.messages.per_user_monthly'
AUDIT_RESULTS = ('ok', 'denied', 'failed', 'proposed', 'approved', 'rejected')
DRAFT_RESULTS = ('proposed', 'approved', 'rejected')
WIRE_KEYS = frozenset({
    'conversation_id', 'kind', 'agent', 'tool_name', 'input', 'result', 'http_status', 'draft', 'approved', 'expected_billing',
})
SECRET_FRAGMENTS = ('password', 'passwd', 'token', 'secret', 'apikey', 'authorization', 'credential')
NUL = '\x00'
MAX_JSON_DEPTH = 8
MAX_JSON_BYTES = 32 * 1024
MAX_CONVERSATION_ID = 64
# An approval without a recorded proposal of the same conversation and tool is trusted only this far back in time; see
# `_liwan_ai_check_approved`.
APPROVAL_FALLBACK_HOURS = 24
CONVERSATION_ID_MESSAGE = (
    f'conversation_id must be a non-empty string of at most {MAX_CONVERSATION_ID} characters, without NUL or an unpaired surrogate'
)
# Whose account pays the calls of a run, stamped on the message row that starts it and named by each call's usage receipt:
# the platform provider within the package, the tenant's own key, or the vendor's assistance budget of the free agents.
BILLINGS = ('platform', 'tenant_key', 'setup')
# Set by `create` around the insert of the free help run's trail it admitted for a read-only tenant, seat or branch
# (`_liwan_ai_require_help_trail`), and by the bridge `liwan_ai_notify` around the limit warning those admitted rows trigger;
# `liwan.entitlement.service._liwan_read_only_allowances` lets both through. A row that starts a paid or setup run never
# carries it, so the read-only fence refuses it like any business write.
HELP_TRAIL_CONTEXT = 'liwan_ai.help_trail'
HELP_TRAIL_TOKEN = object()


def is_storable_text(value):
    """VALUE is text PostgreSQL stores: no NUL, and valid UTF-8 (a lone surrogate such as ``'\\ud800'`` is not)."""
    if NUL in value:
        return False
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def is_conversation_id(value):
    return isinstance(value, str) and 0 < len(value) <= MAX_CONVERSATION_ID and is_storable_text(value)


def raise_invalid(env, field, message, code='invalid'):
    """Raise the ``ValidationError`` that the route maps to a 422 carrying ``field`` and ``code``."""
    error = ValidationError(env._('%(message)s', message=message))
    error.liwan_field = field
    error.liwan_code = code
    raise error


def is_secret_key(key):
    normalized = key.lower().replace('-', '').replace('_', '')
    return normalized == 'key' or any(fragment in normalized for fragment in SECRET_FRAGMENTS)


def check_scalar(value):
    if isinstance(value, str) and not is_storable_text(value):
        message = 'NUL characters and unpaired surrogates are not allowed'
        raise ValueError(message)
    if isinstance(value, float) and not math.isfinite(value):
        message = 'numbers must be finite'
        raise ValueError(message)
    return value


def scrub(value, depth=1):
    """Drop secret-looking keys anywhere in a JSON value; everything else is kept verbatim.

    Raises ``ValueError`` for a container nested deeper than ``MAX_JSON_DEPTH``, a non-string key,
    a NUL character or an unpaired surrogate in a key or string (PostgreSQL cannot store either) or a non-finite number.
    """
    if not isinstance(value, (dict, list)):
        return check_scalar(value)
    if depth > MAX_JSON_DEPTH:
        message = f'nesting deeper than {MAX_JSON_DEPTH} levels'
        raise ValueError(message)
    if isinstance(value, list):
        return [scrub(item, depth + 1) for item in value]
    if not all(isinstance(key, str) for key in value):
        message = 'keys must be strings'
        raise ValueError(message)
    for key in value:
        check_scalar(key)
    return {key: scrub(item, depth + 1) for key, item in value.items() if not is_secret_key(key)}


class LiwanAiAudit(models.Model):
    """One row per AI message, tool execution or draft decision, owned by its user.

    Written by the Nuxt executor as the user (``/api/v1/ai/audit``); never
    elevated. ``create`` is the single validation point. Record rules keep each
    user on their own rows, plus the access audit readers on their company. The
    monthly message limit is counted by SQL over the whole tenant, so it needs
    no read access to other users' rows; ``message`` rows carry no content.
    """
    _name = 'liwan.ai.audit'
    _description = 'LiwanOS AI audit'
    _order = 'id desc'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='restrict',
                                 default=lambda self: self.env.company)
    user_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict',
                              default=lambda self: self.env.user)
    conversation_id = fields.Char(required=True, index=True)
    kind = fields.Selection([(kind, kind) for kind in AUDIT_KINDS], required=True, index=True)
    # The agent that was active when the tool ran (spec 2026-11-04 §6.9 monitoring); none on a message row.
    agent_key = fields.Char(index=True)
    tool_name = fields.Char(index=True)
    input = fields.Json()
    result = fields.Selection([(result, result) for result in AUDIT_RESULTS], required=True, index=True)
    http_status = fields.Integer()
    # Set by the server on a message row only: how the turn it starts is billed (`BILLINGS`). The row is the turn: every
    # usage receipt of the turn names its id and is taken only when its billing matches (`liwan.ai.usage._liwan_ai_require_turns`).
    billing = fields.Selection([(billing, billing) for billing in BILLINGS])
    draft = fields.Json()
    approved = fields.Json()
    attested_at = fields.Datetime()

    # The runs in flight are the message rows of the last minutes (`liwan.ai.balance._liwan_ai_in_flight`), and the monthly counts read them by month.
    _kind_created_idx = models.Index('(kind, create_date)')
    _billing_on_messages = models.Constraint(
        "CHECK ((kind IN ('message', 'setup', 'help')) = (billing IS NOT NULL))", 'a message row names its billing, a tool row none',
    )

    @api.model
    def _liwan_ai_invalid(self, field, message, code='invalid'):
        raise_invalid(self.env, field, message, code)

    @api.model
    def _liwan_ai_json(self, field, value):
        """A scrubbed JSON object within the depth and size caps, or ``None``."""
        if value is None:
            return None
        if not isinstance(value, dict):
            self._liwan_ai_invalid(field, f'{field} must be an object')
        try:
            cleaned = scrub(value)
            size = len(json.dumps(cleaned, ensure_ascii=False).encode())
        except (TypeError, ValueError) as error:
            self._liwan_ai_invalid(field, f'{field} is not valid JSON: {error}')
        if size > MAX_JSON_BYTES:
            self._liwan_ai_invalid(field, f'{field} must be at most {MAX_JSON_BYTES} bytes')
        return cleaned

    @api.model
    def _liwan_ai_prepare(self, values):
        """Validate one wire payload (contract ع4) and return the create values.

        Single choke point: ``create`` runs it for every row, so the route and a
        direct ORM create enforce the same rules. Raises ``ValidationError``
        with ``liwan_field`` for a bad value; who may record the row is decided
        after the tenant gate (``_liwan_ai_authorize``).
        """
        invalid = self._liwan_ai_invalid
        unknown = set(values) - WIRE_KEYS
        if unknown:
            field = sorted(unknown)[0]
            self._liwan_ai_invalid(field, f'field {field!r} is not accepted', code='unknown_field')
        conversation_id = values.get('conversation_id')
        if not is_conversation_id(conversation_id):
            invalid('conversation_id', CONVERSATION_ID_MESSAGE)
        kind = values.get('kind')
        if not isinstance(kind, str) or kind not in AUDIT_KINDS:
            invalid('kind', f'kind must be one of {AUDIT_KINDS}')
        result = values.get('result')
        if not isinstance(result, str) or result not in AUDIT_RESULTS:
            invalid('result', f'result must be one of {AUDIT_RESULTS}')
        tool_name = values.get('tool_name')
        http_status = values.get('http_status')
        if http_status is not None and (not isinstance(http_status, int) or isinstance(http_status, bool) or not 100 <= http_status <= 599):
            invalid('http_status', 'http_status must be an HTTP status code')
        expected_billing = values.get('expected_billing')
        if kind in MESSAGE_KINDS and expected_billing not in BILLINGS:
            invalid('expected_billing', f'a row that starts a run names its expected_billing, one of {BILLINGS}')
        if kind not in MESSAGE_KINDS and expected_billing is not None:
            invalid('expected_billing', 'a tool row has no expected_billing')
        tool = None
        agent = values.get('agent')
        if kind in MESSAGE_KINDS:
            for field in ('agent', 'tool_name', 'input', 'draft', 'approved', 'http_status'):
                if values.get(field) is not None:
                    invalid(field, f'a message audit has no {field}')
            if result != 'ok':
                invalid('result', 'a message audit result is ok')
        else:
            if not isinstance(tool_name, str):
                invalid('tool_name', 'tool_name must be a registered tool name')
            tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map().get(tool_name)
            if tool is None:
                invalid('tool_name', f'unknown tool {tool_name!r}')
            if tool['kind'] != kind:
                invalid('kind', f'tool {tool_name} is of kind {tool["kind"]}')
            agents = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map()
            if agent != CORE_AGENT and agent not in agents:
                invalid('agent', 'agent must be a registered agent or core')
        if kind == 'draft' and result not in DRAFT_RESULTS:
            invalid('result', f'a draft result must be one of {DRAFT_RESULTS}')
        if kind != 'draft' and result in DRAFT_RESULTS:
            invalid('result', f'result {result} is only valid for a draft')
        if result == 'approved' and not isinstance(values.get('approved'), dict):
            invalid('approved', 'an approved draft carries the approved payload')
        payload = {field: self._liwan_ai_json(field, values.get(field)) for field in ('input', 'draft', 'approved')}
        return {
            'company_id': self.env.company.id,
            'user_id': self.env.user.id,
            'conversation_id': conversation_id,
            'kind': kind,
            'agent_key': agent if kind not in MESSAGE_KINDS else False,
            'tool_name': tool_name,
            'result': result,
            'http_status': http_status,
            'billing': self._liwan_ai_billing(kind),
            # The server stamps the acknowledgement, never the caller (issue #556): an `approved` draft is approved by the
            # session that recorded it, at this transaction's time.
            'attested_at': fields.Datetime.now() if result == 'approved' else False,
            **payload,
        }

    @api.model
    def _liwan_ai_billing(self, kind):
        """How a run started by a message of KIND is billed, from the tenant's settings now; a tool row has none."""
        if kind not in MESSAGE_KINDS:
            return False
        return 'setup' if kind in ASSIST_KINDS else self.env['liwan.ai.settings']._liwan_current().provider_mode

    @api.model
    def _liwan_ai_require_expected_billing(self, vals_list, rows):
        """Refuse (409 ``run_billing_changed``) a start whose caller is about to run it under another billing than the one
        stamped on its row.

        The caller (apps/web) read the tenant's provider mode before this request and sends the AI service that mode; the
        row is stamped from the settings now. When the provider was switched in between, the run would be one this start
        never admitted (the balance is checked for a platform run only) and whose receipts are refused
        (``liwan.ai.usage._liwan_ai_require_turns``). ``create`` asks before any quota is counted and before the insert,
        so the refused start writes no row, spends no message and holds no reserve; the user sends the message again.
        """
        for values, row in zip(vals_list, rows):
            if row['kind'] in MESSAGE_KINDS and values['expected_billing'] != row['billing']:
                code = 'run_billing_changed'
                raise LiwanAccessRule(code, 'the assistant provider changed while this message was starting; send it again', status=409)

    @api.model
    def _liwan_ai_authorize(self, row):
        """Refuse a tool row the caller may not record: a tool whose capability they lack, a tool of an application the
        tenant does not have, or an approval of a record this session did not create. ``create`` runs it after the tenant
        gate, so a read-only tenant learns ``tenant_read_only`` before anything about the tool or the record."""
        if row['kind'] in MESSAGE_KINDS:
            return
        tool_name = row['tool_name']
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()[tool_name]
        if row['result'] == 'approved':
            self._liwan_ai_check_approved(tool, row['approved'], row['conversation_id'], tool_name)
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, tool['capability']):
            raise AccessError(self.env._('You do not have access to the tool %(tool)s.', tool=tool_name))
        # A tool of an application the tenant does not have is refused like that application's own routes.
        self.env['liwan.entitlement.service'].require_read(tool['feature_key'])

    @api.model
    def _liwan_ai_check_approved(self, tool, approved, conversation_id, tool_name):
        """Refuse an approval of a record this session did not create for this draft.

        Issue #556: the create page submits the real create route as the user, then the browser sends back only the new
        id. That proves nothing on its own, so the audit checks, in the caller's own environment (Odoo's record rules
        decide, never sudo), that the named record of the draft's model:

        * was created by the caller (``create_uid``), so a record the superuser made, or a colleague's, never passes as
          this session's own;
        * was created no earlier than this draft was proposed, so an old record cannot be attached to a new draft. The
          proposal is the ``draft``/``proposed`` audit row of the same conversation, caller and tool; without one (a
          proposal whose audit write failed, or a direct ORM create) the cutoff is the last 24 hours, a bounded window
          instead of an unbounded history. Times compare in the naive UTC the ORM stores;
        * is still visible here: another company's record, a model the caller cannot read, or a record the rules hide is
          refused as ``not_found``. A record that belongs to no company (a shared partner) passes the company clause.
          A model that keeps no creation log cannot prove who made a record or when, so it never satisfies an approval.

        All refusals carry ``field='approved'`` before the row is written, so the browser learns only that this id is not
        one the approval covers.
        """
        model = tool['draft_model']
        res_id = approved.get('id')
        if not isinstance(res_id, int) or isinstance(res_id, bool) or res_id <= 0:
            self._liwan_ai_invalid('approved', "an approved draft names the record it created as {'id': <positive int>}")
        try:
            record = self.env[model].search([('id', '=', res_id)])
        except AccessError:
            # No read access to the model at all: the caller cannot have created and reopened a record of it.
            record = self.env[model].browse()
        # A record that belongs to no company (a shared partner) passes; one of another company is not this session's.
        foreign_company = bool(record) and 'company_id' in record._fields and record.company_id and record.company_id != self.env.company
        if not record or foreign_company:
            self._liwan_ai_invalid('approved', f'record {res_id} of {model} is not visible here', code='not_found')
        # The creation log is the proof: a model that keeps none, a record whose creator is not the caller, or one created
        # before this draft was proposed never satisfies an approval. `_log_access` leads because a model without it has no
        # create_uid or create_date to read.
        fresh = (
            record._log_access
            and record.create_uid == self.env.user
            and record.create_date
            and record.create_date >= self._liwan_ai_proposed_at(conversation_id, tool_name)
        )
        if not fresh:
            self._liwan_ai_invalid('approved', f'record {res_id} of {model} was not created by this session for this draft', code='not_found')

    @api.model
    def _liwan_ai_proposed_at(self, conversation_id, tool_name):
        """The earliest ``create_date`` a record an approval covers may have: this draft's proposal, else 24 hours ago.

        Naive UTC on both sides, as the ORM stores ``create_date``; nothing here is tz-aware.
        """
        proposal = self.search([
            ('conversation_id', '=', conversation_id),
            ('user_id', '=', self.env.uid),
            ('kind', '=', 'draft'),
            ('result', '=', 'proposed'),
            ('tool_name', '=', tool_name),
        ], order='id desc', limit=1)
        if proposal:
            return proposal.create_date
        return fields.Datetime.now() - timedelta(hours=APPROVAL_FALLBACK_HOURS)

    @api.model_create_multi
    def create(self, vals_list):
        # The single choke point: the route and a direct /json/2 create obey the same feature gate.
        self.env['liwan.access.service']._liwan_require_capability(AI_USE)
        rows = [self._liwan_ai_prepare(values) for values in vals_list]
        # A row that starts a run is a business write: `message` spends the package and `setup` changes the tenant's settings.
        # The rest of the trail (a help message, a tool call) is the caller's own record and stays open while they may read,
        # so the free help agent starts and its tool rows are audited in a read-only tenant, from a read-only seat and in a
        # read-only branch; there only the help run's own read rows are taken (`_liwan_ai_require_help_trail`).
        entitlement = self.env['liwan.entitlement.service']
        # Every run admission, including uncapped and free help, serializes
        # with the restore hold. These paths can later bump quota, so take no
        # shared lock that would need upgrading. Tool-only trails keep their
        # existing concurrency. Dispatched runs still need an external drain.
        if any(row['kind'] in MESSAGE_KINDS for row in rows):
            entitlement._liwan_profile()._liwan_lock()
        read_only = self._liwan_ai_read_only()
        starts_run = any(row['kind'] in RUN_KINDS for row in rows) or (
            # A help message with no help tool for this user (the agent is off, kept from their roles, or its tool is off)
            # would be answered by the general coordinator: that is no free help run, so it is gated as a paid one.
            any(row['kind'] == 'help' for row in rows)
            and not self.env['liwan.ai.tool.registry']._liwan_ai_tools_for_user(mode='help')
        )
        if starts_run:
            entitlement.require(AI_SERVICE_FEATURE)
            if read_only:
                raise LiwanAccessRule(read_only, status=403)
        else:
            entitlement.require_read(AI_SERVICE_FEATURE, retained=False)
            if read_only:
                self._liwan_ai_require_help_trail(rows, read_only)
        for row in rows:
            self._liwan_ai_authorize(row)
        self._liwan_ai_require_expected_billing(vals_list, rows)
        if any(row['kind'] in MESSAGE_KINDS for row in rows) and not usage_recordable():
            # A run starts here, and its usage cannot be recorded without the deployment's root: refuse it rather than lose the rows.
            code = 'ai_unavailable'
            raise LiwanAccessRule(code, 'the assistant is unavailable', status=503)
        messages = sum(row['kind'] == 'message' for row in rows)
        setup = sum(row['kind'] == 'setup' for row in rows)
        assist = setup + sum(row['kind'] == 'help' for row in rows)
        self._liwan_ai_check_mode(rows)
        if setup and not self.env['liwan.ai.setting.registry']._liwan_ai_manageable():
            # The free setup agent serves those who may change a setting; it is no general chat for everyone.
            raise AccessError(self.env._('You may not change any setting, so the setup assistant has nothing to do for you.'))
        if assist:
            # The free agents run outside the package's message and token limits, against the vendor's one assistance budget.
            entitlement = self.env['liwan.entitlement.service']
            if entitlement._liwan_limit_value(ASSIST_MONTHLY) is not None:
                entitlement._liwan_profile()._liwan_bump_quota_revision()
            entitlement.require_within_limit(
                ASSIST_MONTHLY, self._liwan_ai_count_messages(kinds=ASSIST_KINDS) + assist, write=starts_run,
            )
        if messages:
            entitlement = self.env['liwan.entitlement.service']
            settings = self.env['liwan.ai.settings']._liwan_current()
            platform_run = settings.provider_mode == 'platform'
            capped = bool(settings.messages_per_user_monthly) or entitlement._liwan_limit_value(MONTHLY_MESSAGES) is not None
            # A run on the vendor's provider reserves its worst-case cost while it is in flight (`liwan.ai.balance`): counting the
            # runs in flight and adding this one must be one step, so the quota fence is taken for it too.
            balance = self.env['liwan.ai.balance']
            reserving = platform_run and balance._liwan_ai_granted() is not None
            if capped or reserving:
                # An exact cap. Odoo runs REPEATABLE READ, so a lock alone would let a sender that waited count
                # from a snapshot older than the winner's commit. Writing the tenant's quota fence before the
                # count makes such a sender fail serialization instead; Odoo then retries its whole request on
                # fresh data, which already holds the winner's row. Unlimited tenants skip the fence. Known limit:
                # Odoo retries a request five times, so a burst of more concurrent capped messages for one tenant
                # (or ones racing other quota claims) can still end in a server error; each transaction is short.
                entitlement._liwan_profile()._liwan_bump_quota_revision()
            entitlement.require_within_limit(MONTHLY_MESSAGES, self._liwan_ai_count_messages() + messages)
            per_user = settings.messages_per_user_monthly
            if per_user and self._liwan_ai_count_messages(self.env.user) + messages > per_user:
                # The administrator's narrowing of the package limit (spec 2026-11-04 §6.7), refused like that limit.
                code = 'feature_not_included'
                raise LiwanAccessRule(
                    code, 'your monthly assistant messages are used up', status=403,
                    details={'reason': 'limit', 'limit_key': PER_USER_MESSAGES},
                )
            if platform_run:
                # A run on the vendor's provider starts only while the spend ceiling is not reached and the free allowance or the
                # balance covers the reserve of every run in flight and this one (spec 2026-11-10 §5.4); a tenant on its own key pays its provider.
                balance._liwan_ai_require_runnable(messages)
        if read_only:
            # Only the help trail admitted above reaches here in a read-only state. The pass covers this insert alone: the
            # rows go back in the caller's own environment, so no later write through them passes the read-only fence.
            return super(LiwanAiAudit, self.with_context(**{HELP_TRAIL_CONTEXT: HELP_TRAIL_TOKEN})).create(rows).with_env(self.env)
        return super().create(rows)

    @api.model
    def _liwan_ai_read_only(self):
        """The read-only state the caller is in, as the code that refuses a run they would start or resume, or None.

        ``tenant_read_only`` while the tenant is not active, else the platform fence's own answer for a row of this
        trail in the current company: a read-only seat (``user_read_only``) or a read-only branch (``branch_read_only``).
        A demo is active until it expires: it runs the assistant within its caps although it sends nothing outward.
        The run policy names it (``liwan.ai.tool.registry._liwan_ai_policy``), so apps/web refuses a resume the same way.
        """
        entitlement = self.env['liwan.entitlement.service']
        if entitlement._liwan_restore_hold_active():
            # Raising also closes the catalog policy used before every resume.
            # Returning a read-only code alone would let free help resume. The
            # receipt recorder has its independent prior-turn authorization.
            code = 'tenant_read_only'
            raise LiwanAccessRule(code, status=403)
        if entitlement._liwan_effective_state() != 'active':
            return 'tenant_read_only'
        return write_refusal(self.browse(), 'create', vals_list=[{'company_id': self.env.company.id, 'user_id': self.env.uid}])

    @api.model
    def _liwan_ai_require_help_trail(self, rows, code):
        """In a read-only state (CODE: the tenant, the seat or the branch), the trail takes the free help run alone: its
        ``help`` message, and the rows of the help agent's own tools (reads, offered to this user) in a conversation this user
        started as ``help`` in this company. No other run starts or resumes in that state, so a tool row of any other
        conversation or tool (a draft or a write among them) records nothing that happened and is refused with CODE like the
        write it would record."""
        tools = [row for row in rows if row['kind'] not in MESSAGE_KINDS]
        if not tools:
            return
        self.env.cr.execute(
            "SELECT DISTINCT conversation_id FROM liwan_ai_audit"
            " WHERE user_id = %s AND company_id = %s AND kind = 'help' AND conversation_id = ANY(%s)",
            [self.env.uid, self.env.company.id, list({row['conversation_id'] for row in tools})],
        )
        started = {conversation for (conversation,) in self.env.cr.fetchall()}
        help_tools = {tool['name'] for tool in self.env['liwan.ai.tool.registry']._liwan_ai_tools_for_user(mode='help')}
        if any(row['tool_name'] not in help_tools or row['conversation_id'] not in started for row in tools):
            raise LiwanAccessRule(code, status=403)

    @api.model
    def _liwan_ai_check_mode(self, rows):
        """A conversation keeps the mode it started in: a setup or help conversation never takes a message of another
        mode, nor an ordinary one theirs, so no budget can pay for another mode's conversation.

        A conversation is one object for its user in every company of theirs, so the guard is SQL on this table: the record
        rule would hide the rows of the user's other companies from a search."""
        self.flush_model(['conversation_id', 'user_id', 'kind'])
        for row in rows:
            if row['kind'] not in MESSAGE_KINDS:
                continue
            others = [kind for kind in MESSAGE_KINDS if kind != row['kind']]
            self.env.cr.execute(
                'SELECT 1 FROM liwan_ai_audit WHERE conversation_id = %s AND user_id = %s AND kind = ANY(%s) LIMIT 1',
                [row['conversation_id'], self.env.uid, others],
            )
            if self.env.cr.fetchone():
                raise_invalid(self.env, 'kind', 'this conversation belongs to the other mode', code='mode_mismatch')

    @api.model
    def _liwan_ai_conversation_mode(self, conversation_id):
        """``setup``, ``help``, ``assistant`` or None for a conversation of the caller, from their own message rows in every
        company of theirs, as `_liwan_ai_check_mode` reads them."""
        self.flush_model(['conversation_id', 'user_id', 'kind'])
        self.env.cr.execute(
            'SELECT kind FROM liwan_ai_audit WHERE conversation_id = %s AND user_id = %s AND kind = ANY(%s) ORDER BY id DESC LIMIT 1',
            [conversation_id, self.env.uid, list(MESSAGE_KINDS)],
        )
        row = self.env.cr.fetchone()
        if not row:
            return None
        return row[0] if row[0] in ASSIST_KINDS else 'assistant'

    @api.model
    def _liwan_ai_month_start(self):
        """Start of the current calendar month in the billing timezone (Asia/Riyadh), as naive UTC: the one place that decides it."""
        return month_window(fields.Datetime.now())[0]

    @api.model
    def _liwan_ai_month_label(self):
        """``YYYY-MM`` of the current month in the billing timezone."""
        return month_label(fields.Datetime.now())

    @api.model
    def _liwan_ai_count_messages(self, user=None, kinds=('message',)):
        """Message rows (``message``, or ``kinds`` such as the free agents' ``setup`` and ``help``) of the whole tenant
        since the start of this month (billing timezone).

        The monthly limit belongs to the one tenant profile, so the count spans every company and
        user. It is plain SQL on this table (no ORM read access to other users' rows). It feeds
        ``limits.messages_used`` and the limit check only, never ``_liwan_count_usage``: a rolling
        monthly flow must not block a plan change as stock usage would.
        """
        query = 'SELECT count(*) FROM liwan_ai_audit WHERE kind = ANY(%s) AND create_date >= %s'
        params = [list(kinds), self._liwan_ai_month_start()]
        if user is not None:
            query += ' AND user_id = %s'
            params.append(user.id)
        self.env.cr.execute(query, params)
        return self.env.cr.fetchone()[0]
