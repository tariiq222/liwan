# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo import api, models
from odoo.exceptions import AccessError, MissingError
from odoo.fields import Domain
from odoo.tools import plaintext2html

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SCAN_BATCH = 200
# The columns this service writes itself. ``values`` carries only the
# producing application's own mail.message columns.
GENERIC_VALUES = frozenset({
    'model', 'res_id', 'liwan_notification', 'liwan_notification_kind', 'liwan_notification_key',
    'message_type', 'is_internal', 'author_id', 'subtype_id', 'body', 'partner_ids',
})


class LiwanNotifyService(models.AbstractModel):
    """Bell rows: a ``mail.message`` flagged ``liwan_notification`` plus one inbox
    ``mail.notification`` per recipient.

    Documented elevations are recorded in ``tools/arch_documented_sudo.json``.
    The ``mail.message`` delivery environment bypasses stock source-document
    create/unlink access gates. The three recipient-owned reader helpers
    retain elevation for the measured same-transaction flush/SQL-ordering
    issue in ``mail.message._search``, not a ``mail.notification`` read ACL.
    The idempotency precheck and the ``mail.notification`` create run in the
    actor's environment: the unique ``liwan_notification_key`` index and the
    ``IntegrityError`` handler guarantee single delivery, and the actor is the
    creator of the linked message. Every elevated
    reader is restricted to the current partner; source visibility is
    checked in the caller's environment by the owning application.
    """
    _name = 'liwan.notify.service'
    _description = 'LiwanOS notification service'
    _liwan_scope = 'global'

    @api.model
    def _liwan_key_taken(self, key):
        return bool(self.env['mail.message'].search_count(
            [('liwan_notification_key', '=', key)], limit=1,
        ))

    @api.model
    def _liwan_deliver(self, model, res_id, kind, partners, body, key=None, values=None, replace=False):
        """Create one bell row per partner on ``model``/``res_id`` and return the new messages.

        ``key`` makes delivery idempotent. It is stored verbatim, so it names
        its single recipient: a key with several partners is refused. A key
        that exists, or that a concurrent worker inserts first, creates nothing,
        unless ``replace`` is set: the existing row of that key is then deleted and a
        fresh, unread one is created (new date, author and body).
        """
        if kind not in self.env['liwan.notify.registry']._liwan_notification_type_map():
            msg = f'liwan_notify: notification kind {kind!r} is not registered'
            raise ValueError(msg)
        extra = dict(values or {})
        clash = sorted(GENERIC_VALUES & set(extra))
        if clash:
            msg = f'liwan_notify: values may not set {clash}'
            raise ValueError(msg)
        if key and len(partners) > 1:
            msg = 'liwan_notify: a delivery key names one recipient'
            raise ValueError(msg)
        Message = self.env['mail.message'].sudo()
        created = Message.browse()
        if key and replace:
            Message.search([('liwan_notification_key', '=', key)]).unlink()
        elif key and self._liwan_key_taken(key):
            return created
        for partner in partners:
            try:
                # A flushing savepoint executes and clears every precommit
                # callback and policy marker of the caller. Keep notification
                # uniqueness isolated without flushing unrelated operations.
                with self.env.cr.savepoint(flush=False):
                    message = Message.create({
                        **extra,
                        'model': model,
                        'res_id': res_id,
                        'liwan_notification': True,
                        'liwan_notification_kind': kind,
                        'liwan_notification_key': key or False,
                        'message_type': 'notification',
                        'is_internal': True,
                        'author_id': self.env.user.partner_id.id,
                        'subtype_id': self.env.ref('mail.mt_note').id,
                        'body': plaintext2html(body),
                        'partner_ids': [(4, partner.id)],
                    })
                    self.env['mail.notification'].create({
                        'author_id': message.author_id.id,
                        'mail_message_id': message.id,
                        'notification_status': 'sent',
                        'notification_type': 'inbox',
                        'res_partner_id': partner.id,
                    })
            except IntegrityError as error:
                # Concurrent workers may race on the deterministic key. The
                # unique index makes the loser a harmless retry; any other
                # integrity failure still reaches the caller.
                constraint = getattr(getattr(error, 'diag', None), 'constraint_name', '') or ''
                if key and 'liwan_notification_key' in constraint:
                    continue
                raise
            created |= message
        return created

    @api.model
    def _liwan_domain(self):
        """The caller's inbox bell rows whose source an owning application still lets them read."""
        if self.env.su:
            # Under sudo the owners' record rules stop applying and ``env.user``
            # may be the superuser, so visibility would not be the caller's.
            msg = 'notification visibility must be computed for a real user'
            raise AccessError(msg)
        branches = list(self.env['liwan.notify.registry']._liwan_notify_visible_domain())
        if any(not branch for branch in branches):
            # Domain([]) matches everything; an empty branch would leak rows.
            msg = 'liwan_notify: a visibility branch must not be empty'
            raise ValueError(msg)
        visible = Domain.OR(Domain(branch) for branch in branches) if branches else Domain.FALSE
        return Domain([
            ('res_partner_id', '=', self.env.user.partner_id.id),
            ('mail_message_id.liwan_notification', '=', True),
            ('mail_message_id.liwan_notification_kind', 'in', self._liwan_readable_kinds()),
            ('notification_type', '=', 'inbox'),
        ]) & visible

    @api.model
    def _liwan_readable_kinds(self):
        """Kinds whose application feature is still readable (on, or kept read-only); a switched-off application's rows are hidden."""
        entitlement = self.env['liwan.entitlement.service']
        features = {}
        kinds = []
        for kind, item in self.env['liwan.notify.registry']._liwan_notification_type_map().items():
            key = item.get('feature_key')
            if key and key not in features:
                features[key] = entitlement._liwan_feature_read(key)
            if not key or features[key]:
                kinds.append(kind)
        return kinds

    @api.model
    def _liwan_recipient_domain(self):
        """Elevated scans never leave the caller's own rows, whatever domain they were handed."""
        return Domain('res_partner_id', '=', self.env.user.partner_id.id)

    @api.model
    def _liwan_visible_rows(self, domain, limit=None, offset=0):
        """``(row, extra)`` pairs, newest first, after the owners' row checks."""
        registry = self.env['liwan.notify.registry']
        Notification = self.env['mail.notification'].sudo()
        domain = Domain(domain) & self._liwan_recipient_domain()
        last_id = None
        collected = []
        needed = (offset or 0) + (limit if limit is not None else 10 ** 9)
        while len(collected) < needed:
            batch_domain = domain if last_id is None else domain & Domain('id', '<', last_id)
            batch = Notification.search(batch_domain, order='id desc', limit=SCAN_BATCH)
            if not batch:
                break
            last_id = batch.ids[-1]
            for row in batch:
                visible, extra = registry._liwan_notify_row_visible(row)
                if not visible:
                    continue
                collected.append((row, extra))
                if len(collected) >= needed:
                    break
        start = offset or 0
        if limit is None:
            return collected[start:]
        return collected[start:start + limit]

    @api.model
    def _liwan_visible_counts(self, domain, unread=None):
        """Requested total and unread count, sharing one bounded scan of live rows."""
        registry = self.env['liwan.notify.registry']
        Notification = self.env['mail.notification'].sudo()
        domain = Domain(domain) & self._liwan_recipient_domain()
        if unread is True:
            # Both counters need only unread rows in this view.
            domain &= Domain('is_read', '=', False)
        live_kinds = list(registry._liwan_notify_live_kinds())
        total = unread_count = 0
        for is_read, count in Notification._read_group(
            domain & Domain('mail_message_id.liwan_notification_kind', 'not in', live_kinds),
            ['is_read'], ['__count'],
        ):
            if not is_read:
                unread_count += count
            if unread is None or is_read == (not unread):
                total += count
        if not live_kinds:
            return total, unread_count
        live_domain = domain & Domain('mail_message_id.liwan_notification_kind', 'in', live_kinds)
        last_id = None
        while True:
            batch_domain = live_domain if last_id is None else live_domain & Domain('id', '<', last_id)
            batch = Notification.search(batch_domain, order='id desc', limit=SCAN_BATCH)
            if not batch:
                break
            last_id = batch.ids[-1]
            for row in batch:
                if not registry._liwan_notify_row_visible(row)[0]:
                    continue
                if not row.is_read:
                    unread_count += 1
                if unread is None or row.is_read == (not unread):
                    total += 1
        return total, unread_count

    @api.model
    def _liwan_list(self, limit, offset=0, unread=None):
        """One page of the caller's bell with its total and unread count."""
        base = self._liwan_domain()
        domain = base if unread is None else base & Domain('is_read', '=', not unread)
        registry = self.env['liwan.notify.registry']
        rows = self._liwan_visible_rows(domain, limit=limit, offset=offset)
        total, unread_count = self._liwan_visible_counts(base, unread=unread)
        return {
            'items': [registry._liwan_notify_dump(row, extra) for row, extra in rows],
            'total': total,
            'unread_count': unread_count,
        }

    @api.model
    def _liwan_find(self, notification_id):
        """The caller's visible row and its row-check extra; MissingError otherwise."""
        rows = self.env['mail.notification'].sudo().search(
            self._liwan_domain() & Domain('id', '=', notification_id), limit=1,
        )
        if not rows:
            raise MissingError(self.env._('Notification does not exist'))
        visible, extra = self.env['liwan.notify.registry']._liwan_notify_row_visible(rows)
        if not visible:
            raise MissingError(self.env._('Notification does not exist'))
        return rows, extra

    @api.model
    def _liwan_require_row_feature(self, row):
        """Marking read needs the owner's feature visible, not writable: it is not a business write.

        A read-only tenant or a retained-read feature still lets the recipient clear its bell.
        A row of a featureless platform kind always passes.
        """
        key = self.env['liwan.notify.registry']._liwan_notify_feature_key(row)
        if key:
            self.env['liwan.entitlement.service'].require_read(key)

    @api.model
    def _liwan_mark_read(self, notification_id):
        """Mark one visible row read once its owner's feature is visible; return 0 or 1."""
        row, _extra = self._liwan_find(notification_id)
        if row.is_read:
            return 0
        self._liwan_require_row_feature(row)
        # The caller's own ACL and the group_user "write its own entries" rule decide.
        row.with_user(self.env.user).write({'is_read': True})
        return 1

    @api.model
    def _liwan_mark_all_read(self):
        """Mark every visible unread row read whose owner's feature is visible; return the count."""
        writable = []
        for row, _extra in self._liwan_visible_rows(self._liwan_domain() & Domain('is_read', '=', False)):
            try:
                self._liwan_require_row_feature(row)
            except LiwanAccessRule:
                continue
            writable.append(row.id)
        if writable:
            self.env['mail.notification'].browse(writable).write({'is_read': True})
        return len(writable)
