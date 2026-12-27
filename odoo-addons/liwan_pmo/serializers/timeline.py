# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import iso, ref


def dump_message(message):
    author = message.author_id
    base = {
        'id': message.id,
        'author': ref(author),
        'at': iso(message.date),
    }
    changes = message.env['liwan.tracking.history']._liwan_changes(message)
    if changes:
        base['kind'] = 'tracking'
        base['changes'] = changes
        # No body_html on a tracking entry: Timeline.vue renders `changes` for
        # `kind === 'tracking'` and never reads body_html there, so emitting it
        # only shipped unrendered (and unsanitised-on-the-client) markup.
    else:
        base['kind'] = 'comment'
        base['body_html'] = message.body
        # Comments are shared by a task family; say which task each one was written on.
        task = message.env['project.task'].browse(message.res_id)
        base['task'] = {'id': task.id, 'name': task.name}
    return base
