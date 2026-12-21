# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Bind the restored Odoo model to the isolated bucket and verify attachment reads."""
import hashlib
import json
import logging
import sys

ATTACHMENT_BATCH_SIZE = 1024


def rebind(env, settings):
    from odoo.tools import config

    if (env.cr.dbname != settings['database'] or not env.su
            or config['http_enable'] or config['max_cron_threads'] or config['workers']):
        raise ValueError('scratch_runtime_mismatch')
    env.cr.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = current_database()")
    if env.cr.fetchone() != (settings['binding'],):
        raise ValueError('scratch_database_mismatch')
    stores = env['fs.storage'].search([])
    current = stores.filtered(lambda record: record.code == settings['code'])
    if len(current) != 1 or any(record.code not in {settings['code'], settings['code'] + '_next'} for record in stores):
        raise ValueError('scratch_storage_mismatch')
    stores.write({
        'protocol': 's3',
        'directory_path': settings['bucket'],
        'options': json.dumps(settings['options']),
        'eval_options_from_env': False,
    })
    attachment = env['ir.attachment'].with_context(active_test=False)
    prefix = settings['code'] + '://'
    after = 0
    seen = set()
    while records := attachment.search(
            [('id', '>', after), ('store_fname', '=like', prefix + '%')], order='id', limit=ATTACHMENT_BATCH_SIZE):
        for record in records:
            name = record.store_fname
            if not name.startswith(prefix):
                raise ValueError('scratch_attachment_storage_mismatch')
            if name in seen:
                continue
            if len(seen) >= settings['expected']:
                raise ValueError('scratch_attachment_set_mismatch')
            size = 0
            checksum = hashlib.sha1()  # Odoo's stored attachment checksum.
            with record.open('rb') as stream:
                while block := stream.read(1024 * 1024):
                    size += len(block)
                    checksum.update(block)
            if size != record.file_size or checksum.hexdigest() != record.checksum:
                raise ValueError('scratch_attachment_bytes_mismatch')
            seen.add(name)
        after = records[-1].id
        env.invalidate_all()
    if len(seen) != settings['expected']:
        raise ValueError('scratch_attachment_set_mismatch')
    env.cr.commit()
    return len(seen)


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    try:
        count = rebind(globals()['env'], globals()['drill_storage_settings'])
    except Exception:  # Do not emit Odoo, fsspec or OCI errors that can carry credentials.
        sys.exit(1)
    print(f'LIWAN_DRILL_BUCKET_VERIFIED {count}')
