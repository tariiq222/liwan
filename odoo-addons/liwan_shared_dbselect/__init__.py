# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Server-wide module of the shared runtime: how Odoo builds its database lists.

Stock ``odoo.service.db.list_dbs`` returns the databases the connecting role OWNS. In the shared stack tenant
databases are owned by the cluster admin role and the runtime role owns none (it holds an explicit CONNECT grant
instead), so stock Odoo finds no database: no host selects one and no cron thread starts. With
``LIWAN_TENANCY_MODE=shared`` this module replaces that one function, in two places, with two lists.

The HTTP list (``odoo.service.db.list_dbs``) holds the databases the current role has an explicit CONNECT entry on in
``pg_database.datacl``. No default right counts: a database with a NULL ACL is not listed, PUBLIC grants do not count,
and a database the runtime role itself owns is never listed. Selection by host still goes through ``dbfilter``.

The cron list (``odoo.service.server.list_dbs``, read only by ``cron_database_list``) is that list minus the databases
whose schema is behind the running code. Odoo's cron worker dies on the first database whose tables lag the code
(``IrCron._process_jobs`` re-raises ``ProgrammingError``), which stops the cron of every tenant after it. The schema gate
reads ``ir_module_module`` of each database with one read-only SELECT (owner-approved R9 exception, 2026-12-14): a
database passes only when no module is pending (``to install``, ``to upgrade``, ``to remove``) and every installed module's
``latest_version`` equals the manifest version of the running code. Any failure to decide excludes that database for the
cycle. A database named ``liwan_demo_*`` (a disposable demo workspace) is skipped before that gate. Outside shared mode,
nothing changes.
"""
import logging
import os
from contextlib import closing

_logger = logging.getLogger(__name__)

# `%s` is the tuple of names Odoo never lists (the `postgres` database and the template database), as in stock Odoo.
# `aclexplode` of a NULL ACL yields no row, so only an explicit entry lists a database.
CONNECTABLE_DATABASES_SQL = (
    "SELECT d.datname FROM pg_database d "
    "WHERE NOT d.datistemplate AND d.datallowconn AND d.datname NOT IN %s "
    "AND d.datdba <> (SELECT r.oid FROM pg_roles r WHERE r.rolname = current_user) "
    "AND EXISTS (SELECT 1 FROM aclexplode(d.datacl) a "
    "WHERE a.privilege_type = 'CONNECT' "
    "AND a.grantee = (SELECT r.oid FROM pg_roles r WHERE r.rolname = current_user)) "
    "ORDER BY d.datname"
)

# The one query the schema gate runs: read-only, on the module registry of the database being judged.
MODULE_STATES_SQL = "SELECT name, state, latest_version FROM ir_module_module WHERE state = 'installed' OR state ~ '^to ' ORDER BY name"

# Disposable demo workspaces (`liwan_demo_<12hex>`, the golden template included) never run cron: it would only wake a
# database that sends nothing outward and is deleted within a day. They stay on the HTTP list so a demo host serves.
DEMO_DATABASE_PREFIX = 'liwan_demo_'

# Database name -> reason category of the databases the last cron cycle excluded; a log line is written only when it changes.
_last_excluded = {}


def list_connectable_dbs(force=False):
    """Same contract as ``odoo.service.db.list_dbs``, listing by explicit CONNECT entry instead of ownership."""
    import odoo  # noqa: PLC0415 - Odoo is only importable inside the server; the module is imported before and by tests without it
    config = odoo.tools.config
    if not config['list_db'] and not force:
        raise odoo.exceptions.AccessDenied()
    if not config['dbfilter'] and config['db_name']:
        return sorted(config['db_name'])
    templates = tuple({'postgres', config['db_template']})
    with closing(odoo.sql_db.db_connect('postgres').cursor()) as cr:
        try:
            cr.execute(CONNECTABLE_DATABASES_SQL, (templates,))
            return [name for (name,) in cr.fetchall()]
        except Exception:
            _logger.exception('Listing databases failed:')
            return []


def schema_problem(cr):
    """The reason category why the database behind ``cr`` is not in step with the running code, or None when it is."""
    import odoo  # noqa: PLC0415 - same
    module = odoo.modules.module
    cr.execute(MODULE_STATES_SQL)
    for name, state, latest_version in cr.fetchall():
        if state != 'installed':
            return 'module_pending'
        version = module.get_manifest(name).get('version')
        if version is None:
            return 'module_manifest_missing'
        if latest_version != module.adapt_version(version):
            return 'module_version_differs'
    return None


def database_schema_problem(database):
    """``schema_problem`` of one database; a database that cannot be judged counts as having a problem."""
    import odoo  # noqa: PLC0415 - same
    try:
        with closing(odoo.sql_db.db_connect(database).cursor()) as cr:
            return schema_problem(cr)
    except Exception:
        _logger.debug('Schema gate could not read %s', database, exc_info=True)
        return 'unreadable'


def list_cron_dbs(force=False):
    """The HTTP list without the demo databases and those that fail the schema gate; used only by ``cron_database_list``."""
    databases = [name for name in list_connectable_dbs(force) if not name.startswith(DEMO_DATABASE_PREFIX)]
    excluded = {name: reason for name in databases if (reason := database_schema_problem(name))}
    if excluded != _last_excluded:
        if excluded:
            _logger.warning('Cron skips databases behind the running code: %s',
                            ', '.join(f'{name} ({reason})' for name, reason in excluded.items()))
        else:
            _logger.info('Every listed database is in step with the running code again')
        _last_excluded.clear()
        _last_excluded.update(excluded)
    return [name for name in databases if name not in excluded]


def post_load():
    if os.environ.get('LIWAN_TENANCY_MODE') != 'shared':
        return
    import odoo.service.db  # noqa: PLC0415 - imported only in shared mode, from inside the running server
    import odoo.service.server  # noqa: PLC0415 - same
    # server.py bound the name at import, so each module that calls it needs the replacement.
    odoo.service.db.list_dbs = list_connectable_dbs
    odoo.service.server.list_dbs = list_cron_dbs
