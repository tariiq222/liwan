# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The write fence of read-only users and read-only branches.

``LiwanBase.create/write/unlink`` call :func:`assert_writable`, so the fence sits under every write surface
(HTTP, background code, tests) rather than beside one of them.

The acting identity is ``env.uid``:

* ``odoo.SUPERUSER_ID`` (the superuser identity: the operator, ``base.user_root`` crons, installs) is never fenced.
* ``sudo()`` and ``with_user`` keep or change the uid, never the rule: code that runs ``sudo()`` for a
  read-only user is still that user, and a job that runs ``with_user(read_only_user)`` is refused. Code that
  runs as the superuser and only carries a user's id as data is outside the ORM's reach.
* A record bound to a read-only branch company refuses writes from every non-superuser identity. The owner
  comes from its own company field or an owning record (including parents of attachments and messages).
* A read-only branch still follows its root: the values stock copies from the root company (see ``_root_delegated_write``)
  pass the branch fence, or one read-only branch would refuse the root's own save.
* Applications register what a read has to write (own bookkeeping rows, defaults seeded on first read) through
  ``liwan.entitlement.service._liwan_read_only_allowances``; the platform names none of their models.
* A tenant suspended for non-payment (``payment_suspended``) refuses every write from every non-superuser identity,
  except the plumbing and registered allowances above and the inbound events below.
* Inbound events from outside (a gateway callback) are recorded whatever the branch's state: the route sets
  ``INBOUND_EVENT_CONTEXT`` to ``INBOUND_EVENT_TOKEN`` for its own request, which lifts only the branch fence.
"""
import odoo

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# A route that records an event from outside (money already on its way) sets this context key to the token below for
# its request. Only the branch fence is lifted: the acting identity of such a route is never a flagged user.
INBOUND_EVENT_CONTEXT = 'liwan_platform.inbound_event'
INBOUND_EVENT_TOKEN = object()

# Set (as ``cr.precommit.data`` key) while the settle writes seat and branch flags.
SETTLE_MARKER = 'liwan_platform.settle_excess'
SETTLE_FIELDS = {
    'res.users': frozenset({'liwan_read_only', 'liwan_seat_choice'}),
    'liwan.tenant.branch': frozenset({'read_only', 'seat_choice'}),
    'ir.attachment': frozenset({'liwan_over_storage_limit'}),
}

# The platform's own counters on the tenant profile, each written by one method under the row lock and never business data:
# the quota fence of a capped counter (``_liwan_bump_quota_revision``), which a run a read-only tenant keeps (the free help
# agent) also claims, and the running total of AI charges (``_liwan_add_ai_paid``), which the receipt of a call made before
# the tenant became read-only still has to move. Those writes pass the fence; the field list keeps the allowance to the
# counters themselves.
PROFILE_COUNTER_CONTEXT = 'liwan_platform.profile_counter'
PROFILE_COUNTER_TOKEN = object()
PROFILE_COUNTER_FIELDS = {'liwan.tenant.profile': frozenset({'quota_revision', 'ai_paid_total'})}

# Rows the system writes about the session itself or about a sign-in: a plain read triggers them, and the
# person has to be able to sign in, prove the second step and forget their own devices.
PLUMBING_MODELS = frozenset({
    'res.users.log',  # one row per sign-in
    'res.device',  # the session's device record
    'res.device.log',  # one row per request of a session
    'ir.logging',  # server-side log rows
    'bus.presence',  # online presence
    'bus.bus',  # `bus._sendone` queues a notification as the acting user; every bell and live update goes through it
    'liwan.login.code',  # the second-step code
    'liwan.login.code.quota',  # its attempt counter
    'liwan.login.code.alert',  # the SMS budget alert the send of a code records
    'liwan.login.device',  # remembered devices (the person can forget their own)
    'liwan.account.token',  # password-reset and invitation links
    'liwan.access.audit',  # every account action is audited, including a read-only user's own
})
# The recipient's own read state of a bell notification is not a business write.
NOTIFICATION_READ_FIELDS = frozenset({'is_read', 'read_date'})
# A read-only user may keep their own credentials, number and display preferences.
OWN_USER_FIELDS = frozenset({
    'password', 'liwan_mobile', 'liwan_mobile_verified_at', 'lang', 'tz', 'liwan_appearance_mode', 'liwan_font_size',
    'login_date',
})
# The language and time zone of a user are stored on their contact too.
OWN_PARTNER_FIELDS = frozenset({'lang', 'tz'})
# Identity and access administration is not a branch's business data; a read-only branch keeps its people.
BRANCH_EXEMPT_MODELS = frozenset({
    'res.users', 'liwan.access.assignment', 'liwan.access.role', 'liwan.access.permission',
    'liwan.access.branch', 'liwan.tenant.branch', 'liwan.tenant.profile',
})


def _root_uid(env):
    return env.uid == odoo.SUPERUSER_ID


def settle_write(env, model, keys):
    flags = SETTLE_FIELDS.get(model)
    return bool(flags and env.cr.precommit.data.get(SETTLE_MARKER) and keys and keys <= flags)


def _profile_counter_write(env, model, keys):
    fields = PROFILE_COUNTER_FIELDS.get(model)
    return bool(fields and keys and keys <= fields and env.context.get(PROFILE_COUNTER_CONTEXT) is PROFILE_COUNTER_TOKEN)


def _root_delegated_write(records, vals):
    """True for stock's copy of a root's delegated fields to its branches, which runs elevated inside the root's own write.

    Only an elevated write that carries nothing but the fields of ``_get_company_root_delegated_field_names``, each with the
    value the root holds now, so it can give a branch nothing its root did not decide.
    """
    if records._name != 'res.company' or not records.env.su or not vals:
        return False
    if not set(vals) <= set(records._get_company_root_delegated_field_names()):
        return False
    return all(
        company.parent_id and vals == company._convert_to_write({name: company.root_id[name] for name in vals})
        for company in records
    )


def _own_security_mail(records, vals_list):
    """True when every mail about to be queued is addressed by the account to its own address.

    Odoo's new-connection and credential-change notices queue one ``mail.mail`` from the signing-in user to
    themselves (``mail/models/res_users.py`` ``_notify_security_setting_update``); a sign-in must not fail on it.
    """
    user = records.env.user
    return bool(vals_list) and all(
        vals.get('author_id') == user.partner_id.id and vals.get('email_to') == user.email_formatted
        and not vals.get('recipient_ids') for vals in vals_list
    )


def _own_mail_message(records, vals_list):
    """The message row that ``mail.mail`` inherits: outgoing, from the account's own partner, on no record."""
    partner = records.env.user.partner_id
    return bool(vals_list) and all(
        vals.get('author_id') == partner.id and vals.get('message_type') == 'email_outgoing' and not vals.get('res_id')
        for vals in vals_list
    )


def _allowed_for_read_only_user(records, keys, vals_list=None):
    """Writes a read-only user keeps: plumbing rows, bell read state, their own credentials and security notice."""
    model = records._name
    if model in PLUMBING_MODELS:
        return True
    if model == 'mail.mail':
        return _own_security_mail(records, vals_list)
    if model == 'mail.message':
        return _own_mail_message(records, vals_list)
    if model == 'mail.notification':
        return bool(records and keys) and keys <= NOTIFICATION_READ_FIELDS and all(
            row.res_partner_id == records.env.user.partner_id for row in records
        )
    if model == 'res.partner':
        return bool(keys) and keys <= OWN_PARTNER_FIELDS and records == records.env.user.partner_id
    if model == 'res.users':
        return bool(keys) and keys <= OWN_USER_FIELDS and records == records.env.user
    return False


# Records that hang on another record: the (model, id) fields to follow to it. The company of the record they hang
# on binds them, whatever company the row itself carries (an attachment defaults to its uploader's company and a
# message has none).
PARENT_REFERENCES = {
    'ir.attachment': ('res_model', 'res_id'),
    'mail.message': ('model', 'res_id'),
    'mail.followers': ('res_model', 'res_id'),
    'mail.activity': ('res_model', 'res_id'),
}


def _owner_path(records):
    for name in ('company_id', 'owner_company_id'):
        field = records._fields.get(name)
        if field is not None and field.type == 'many2one' and field.comodel_name == 'res.company':
            return name
    return records._liwan_read_only_company_path


def _own_companies(records):
    """Read the owning company regardless of the actor's read grants."""
    if records._name == 'res.company':
        return records
    path = _owner_path(records)
    return records.sudo().mapped(path) if path else records.env['res.company']


def _parent_companies(records, vals=None, vals_list=None):
    """Find the owners of the current or proposed polymorphic parents."""
    pair = PARENT_REFERENCES.get(records._name)
    if not pair:
        return records.env['res.company']
    model_field, id_field = pair
    if records:
        vals = vals or {}
        parents = (
            (vals[model_field] if model_field in vals else row[model_field],
             vals[id_field] if id_field in vals else row[id_field])
            for row in records.sudo()
        )
    else:
        parents = ((row.get(model_field), row.get(id_field)) for row in vals_list or ())
    ids_by_model = {}
    for model, res_id in parents:
        if isinstance(model, str) and type(res_id) is int and res_id > 0:
            if model in records.env and model not in BRANCH_EXEMPT_MODELS:
                ids_by_model.setdefault(model, set()).add(res_id)
    companies = records.env['res.company']
    for model, ids in ids_by_model.items():
        companies |= _own_companies(records.env[model].browse(ids).exists())
    return companies


def _bound_companies(records):
    """The companies the RECORDS belong to: their own and, for the records that hang on another, that one's."""
    return _own_companies(records) | _parent_companies(records)


def _registered_allowance(records, vals, vals_list):
    """True when an application registered this write as a read's own bookkeeping (see the module docstring)."""
    env = records.env
    allowances = env['liwan.entitlement.service']._liwan_read_only_allowances()
    if records._name in allowances['plumbing']:
        return True
    if any(env.context.get(key) is token for key, token in allowances['seed'].items()):
        return True
    if records._name in allowances['own']:
        user = env.user
        if records:
            return (vals or {}).get('user_id', user.id) == user.id and all(
                row.user_id == user for row in records
            )
        return bool(vals_list) and all(vals.get('user_id') == user.id for vals in vals_list)
    return False


def _target_companies(records, vals, vals_list):
    path = _owner_path(records)
    if not path:
        return records.env['res.company']
    field_name, related, _tail = path.partition('.')
    ids = {
        value for row in (vals_list or (vals or {},))
        if type(value := row.get(field_name)) is int and value > 0
    }
    if not ids:
        return records.env['res.company']
    targets = records.env[records._fields[field_name].comodel_name].browse(ids).exists()
    return _own_companies(targets) if related else targets


def write_refusal(records, operation, vals=None, vals_list=None):
    """The code (``tenant_read_only``, ``user_read_only`` or ``branch_read_only``) that refuses a create, write or unlink
    by or inside a read-only identity, or None when the write may happen.

    VALS is the written dict of a write and VALS_LIST the values of a create. A create is asked twice:
    before the insert with no records (the identity check and the companies the values name) and after it
    with the new rows (the company they ended up with). An owning model may ask before its own create, to refuse a row
    with its own rule before the generic fence does.
    """
    env = records.env
    if _root_uid(env):
        return None
    model = records._name
    keys = set(vals or ())
    if (
        settle_write(env, model, keys)
        or _profile_counter_write(env, model, keys)
        or _allowed_for_read_only_user(records, keys, vals_list)
    ):
        return None
    # A create checks the identity before the insert; the second call, with the new rows, only asks about the company.
    identity_checked = operation == 'create' and bool(records)
    service = env['liwan.entitlement.service']
    # A tenant suspended for non-payment signs in and reads, but nobody writes until it is paid.
    # An inbound event from outside (money already paid, a customer's message) is recorded, as it is for an expired tenant.
    if (
        not (operation == 'create' and records)
        and env.context.get(INBOUND_EVENT_CONTEXT) is not INBOUND_EVENT_TOKEN
        and service._liwan_effective_state() == 'payment_suspended'
        and not _registered_allowance(records, vals, vals_list)
    ):
        return 'tenant_read_only'
    due = service._liwan_post_trial_due()
    if not identity_checked and service._liwan_actor_read_only(env.user, trial_due=due):
        return None if _registered_allowance(records, vals, vals_list) else 'user_read_only'
    if model in BRANCH_EXEMPT_MODELS or env.context.get(INBOUND_EVENT_CONTEXT) is INBOUND_EVENT_TOKEN:
        return None
    companies = _target_companies(records, vals, vals_list)
    if records:
        companies |= _bound_companies(records)
    parent_fields = PARENT_REFERENCES.get(model, ())
    if vals_list or keys.intersection(parent_fields):
        companies |= _parent_companies(records, vals=vals, vals_list=vals_list)
    restricted = companies.filtered('liwan_read_only')
    if due and companies:
        demote, reopen = service._liwan_branch_flag_changes()
        restricted = (restricted | (companies & demote.company_id)) - reopen.company_id
    if restricted and not _root_delegated_write(records, vals) and not _registered_allowance(records, vals, vals_list):
        return 'branch_read_only'
    return None


def assert_writable(records, operation, vals=None, vals_list=None):
    """Refuse (403) what :func:`write_refusal` refuses; in a create, the raise rolls the insert back."""
    code = write_refusal(records, operation, vals=vals, vals_list=vals_list)
    if code:
        raise LiwanAccessRule(code, status=403)
