# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The production-shape restore recipe of one tenant: the scripts, the file checks and the archive rules.

One recipe, two callers. The console restore (``tools/shared_saas_lifecycle/odoo_backup.py``) runs it against the
isolated ``restore-db`` service; the same scripts are parameterised by the PostgreSQL service so a restore into the
live ``db`` service can use them unchanged. Nothing here starts a process: every function returns the text of a
script or checks a file, and the caller decides where it runs.

The database is created by the admin role and closed to ``PUBLIC``; no tenant-controlled code runs in a superuser
session. The archive is then restored while logged in as the runtime role, so every object belongs to the role Odoo
connects as and no grant to a role missing from the host is needed.
"""
from __future__ import annotations

import inspect
import shlex
import tarfile
from pathlib import Path, PurePosixPath

from deploy.backup.errors import BackupError, require
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE,
    POSTGRES_ADMIN_ROLE,
    identifier,
    tenant_bootstrap_sql,
    tenant_create_database_sql,
    tenant_isolation_sql,
)

AI_ROLE = 'liwan_ai'
# The AI role's grants and schema in a tenant database: the file the operator also runs.
AI_TENANT_SCHEMA = Path(__file__).resolve().parents[1] / 'ai' / 'tenant_schema.sql'
# The two PostgreSQL services of the stack a restore may target: the live one, and the isolated restore profile.
DB_SERVICE = 'db'
RESTORE_DB_SERVICE = 'restore-db'
DB_SERVICES = (DB_SERVICE, RESTORE_DB_SERVICE)
MAX_ARCHIVE = 2 * 1024 * 1024 * 1024
MAX_MEMBERS = 100000


class ArchiveRefusedError(BackupError):
    """The filestore tar holds a member, a size or a count the restore will not write; the message is a stable code."""


def _host(service: str) -> str:
    """The ``-h`` argument that points a client at ``service``; only the two stack databases are targets."""
    require(service in DB_SERVICES, 'restore_service_invalid')
    return '-h ' + service


def create_database_script(database: str, service: str) -> str:
    """Stage ``restore-create``: the admin creates the empty target, in database postgres only.

    A separate stage so that a restore drops the name only after THIS operation created it: a failed CREATE
    (the name already exists, made by someone else) must never lead to a drop of that other database.
    """
    create = shlex.quote(tenant_create_database_sql(database))
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + _host(service) + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + create)


def restore_database_script(database: str, service: str) -> str:
    """Stage ``restore-db``: the admin prepares the created target, then the runtime role restores schema ``public``.

    No tenant-controlled code runs in a superuser session. The admin only closes the database to
    PUBLIC, runs the fixed bootstrap (extension, CREATE on public) and the fixed AI schema skeleton, all catalog
    statements pinned to pg_catalog. The archive is then restored while logged in as the runtime role, which
    cannot get back to a superuser. ``-n public`` leaves out entries without a schema (extensions and their comments,
    schema entries and their ACLs) because the skeleton owns them; ``--no-owner`` gives every object to the login role.
    Nothing is atomic across the stages: the caller drops the fresh target when one fails after its creation.
    """
    host = _host(service)
    isolation = shlex.quote(tenant_isolation_sql(database, ODOO_RUNTIME_ROLE))
    bootstrap = shlex.quote(tenant_bootstrap_sql(ODOO_RUNTIME_ROLE))
    admin = 'psql ' + host + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q '
    schema = AI_TENANT_SCHEMA.read_text()
    delimiter = 'LIWAN_TENANT_SCHEMA'
    require(delimiter not in schema, 'restore_script_invalid')
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            + admin + '-d postgres -c ' + isolation + '\n'
            + admin + '-d "$1" -c ' + bootstrap + '\n'
            + admin + '-d postgres -v tenant_db="$1" -f - <<\'' + delimiter + "'\n" + schema.rstrip('\n') + '\n' + delimiter + '\n'
            + 'export PGPASSWORD="$ODOO_DB_PASSWORD"\n'
            + 'exec pg_restore ' + host + ' -U ' + ODOO_RUNTIME_ROLE + ' --no-owner -n public --exit-on-error --single-transaction -d "$1"')


def restore_ai_script(service: str) -> str:
    """Stage ``restore-ai``: schema liwan_ai restored while logged in as its owner.

    Without an AI password the stage only skips a cluster that has no ``liwan_ai`` role at all and an archive that holds
    no ``liwan_ai`` object beyond the empty schema; a cluster that has the role but no password to log in with, or an
    archive that carries AI data the cluster cannot restore, fails with an explicit code instead of silently losing it.
    """
    host = _host(service)
    role = shlex.quote("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '" + AI_ROLE + "'")
    return ('set -eu\nif [ -z "${AI_DB_PASSWORD:-}" ]; then\n'
            '  export PGPASSWORD="$POSTGRES_PASSWORD"\n'
            '  present=$(psql ' + host + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -At -d postgres -c ' + role + ')\n'
            '  if [ -n "$present" ]; then echo ai_password_missing >&2; exit 1; fi\n'
            '  listing=$(pg_restore -l -n ' + AI_ROLE + ') || { echo ai_archive_unreadable >&2; exit 1; }\n'
            '  if printf \'%s\\n\' "$listing" | grep -Ev \'^;|^[0-9]+; [0-9]+ [0-9]+ (SCHEMA|ACL|COMMENT) \' | grep -q .; then echo ai_data_without_role >&2; exit 1; fi\n'
            '  exit 0\nfi\n'
            'export PGPASSWORD="$AI_DB_PASSWORD"\n'
            'exec pg_restore ' + host + ' -U ' + AI_ROLE + ' --no-owner -n liwan_ai --exit-on-error --single-transaction -d "$1"')


def drop_target_script(database: str, service: str) -> str:
    """Stage ``restore-drop``: removes the fresh target after a failed restore; the admin runs it in database postgres only."""
    drop = shlex.quote('DROP DATABASE IF EXISTS ' + identifier(database) + ' WITH (FORCE)')
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + _host(service) + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + drop)


def safe_members(archive):
    """The members of a filestore tar when every one is a plain file or directory under a relative name, else a refusal.

    The text of this function is also run INSIDE the ``odoo`` container (see :func:`unpack_filestore_script`), so it
    uses nothing but the standard library and the names that script defines.
    """
    seen, files, directories, size, result = set(), set(), set(), 0, []
    for member in archive:
        name = member.name
        path = PurePosixPath(name)
        if (not name or len(name) > 1024 or name.startswith('/') or '\\' in name or '..' in path.parts
                or str(path) != name.rstrip('/') or path.is_absolute()
                or name in seen or not (member.isfile() or member.isdir())):
            raise ArchiveRefusedError('archive_invalid')
        normalized = str(path)
        if normalized in seen or member.size < 0:
            raise ArchiveRefusedError('archive_invalid')
        parents = [str(parent) for parent in path.parents if str(parent) != '.']
        if any(parent in files for parent in parents) or (member.isfile() and normalized in directories):
            raise ArchiveRefusedError('archive_invalid')
        directories.update(parents)
        (files if member.isfile() else directories).add(normalized)
        seen.add(normalized)
        size += member.size
        if size > MAX_ARCHIVE or len(seen) > MAX_MEMBERS:
            raise ArchiveRefusedError('archive_limit')
        result.append(member)
    return result


def validate_archive(path) -> int:
    """The member count of the filestore tar at ``path``, or a refusal; nothing is extracted."""
    path = Path(path)
    require(path.is_absolute() and path.resolve() == path, 'runtime_path_invalid')
    if path.stat().st_size > MAX_ARCHIVE:
        raise ArchiveRefusedError('archive_limit')
    try:
        with tarfile.open(path, 'r:') as archive:
            return len(safe_members(archive))
    except (tarfile.TarError, OSError):
        raise ArchiveRefusedError('archive_invalid') from None


def pack_objects(objects, keys, archive) -> None:
    """The restored objects as the plain tar the restore container unpacks into the target filestore."""
    with tarfile.open(archive, 'x:') as bundle:
        for key in sorted(keys):
            bundle.add(Path(objects).joinpath(*key.split('/')), arcname=key, recursive=False)


def unpack_filestore_script(database: str) -> str:
    """The script the ``odoo`` container runs to write the tar on its stdin as ``<filestore root>/<database>``.

    The validation is repeated INSIDE the destination before the first file is written, and the script refuses a
    target that already exists, so an existing filestore is never merged into or overwritten.
    """
    prefix = ('import os,sys,tarfile,tempfile,shutil\nfrom pathlib import Path,PurePosixPath\n'
              'class ArchiveRefusedError(Exception): pass\n'
              'MAX_ARCHIVE=' + str(MAX_ARCHIVE) + '\nMAX_MEMBERS=' + str(MAX_MEMBERS) + '\n'
              + inspect.getsource(safe_members))
    return 'database=' + repr(database) + '\n' + prefix + '''
root=Path('/var/lib/odoo/filestore') / database
if root.exists() or root.is_symlink() or root.parent.is_symlink(): raise Exception('target_exists')
with tempfile.TemporaryFile() as source:
 total=0
 while chunk:=sys.stdin.buffer.read(1048576):
  total+=len(chunk)
  if total>MAX_ARCHIVE: raise Exception('archive_limit')
  source.write(chunk)
 source.seek(0)
 with tarfile.open(fileobj=source,mode='r:') as archive:
  members=safe_members(archive)
  root.mkdir(parents=True)
  for member in members:
   dest=root/member.name
   if dest.resolve()!=dest: raise Exception('path_invalid')
   if member.isdir(): dest.mkdir(parents=True,exist_ok=True);continue
   dest.parent.mkdir(parents=True,exist_ok=True)
   with dest.open('xb') as output, archive.extractfile(member) as content: shutil.copyfileobj(content,output)
'''


def check_files_script(database: str) -> str:
    """The script the ``odoo`` container runs to check every attachment file of ``database`` against its row.

    Every referenced file gets SHA1, size and containment checks. The rows (``[id, store_fname, checksum, size]``)
    arrive on stdin as JSON: one argv string is capped at 128 KiB and the list grows with the tenant. A row that
    names a path of another shape, such as a bucket object (``<storage code>://<key>``), is a refusal, never a skip.
    """
    return 'database=' + repr(database) + '''
import hashlib,json,re,sys
from pathlib import Path
root=Path('/var/lib/odoo/filestore/') / database
attachments=json.load(sys.stdin)
for _,name,checksum,size in attachments:
 if name is None: continue
 if not re.fullmatch(r'[a-f0-9]{2}/[a-f0-9]{40}',name): raise Exception('attachment_path')
 p=root / name
 if p.is_symlink() or p.parent.is_symlink() or p.resolve()!=p or not p.is_file(): raise Exception('attachment_missing')
 value=hashlib.sha1();total=0
 with p.open('rb') as f:
  while chunk:=f.read(1048576): value.update(chunk);total+=len(chunk)
 if total!=size or value.hexdigest()!=checksum: raise Exception('attachment_bytes')
print('{}')
'''
