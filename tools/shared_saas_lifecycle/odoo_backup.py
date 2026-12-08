# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Opt-in real Odoo capture and isolated restore. No generic target commands.

A capture is the backup package's one ``capture()`` run against the tenant while the shared Odoo keeps
serving: this module only supplies the two compose transports (the dump and its table listings through
``db``, the referenced files through ``odoo``) and the per-backup store the artifact lands in.
"""
from __future__ import annotations
import hashlib
from contextlib import closing, contextmanager
import inspect
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from deploy import s3_client
from deploy.backup import artifact as backup_artifact
from deploy.backup import bucket as backup_bucket
from deploy.backup import capture as capture_artifact, fetch_artifact
from deploy.backup.dump import build_pg_dump_argv as build_dump_argv, build_pg_restore_table_argv
from deploy.backup.errors import BackupError
from deploy.backup.manifest import KIND_CANDIDATE, BackupManifest
from deploy.backup.snapshot import CaptureSource
from tools.shared_saas_lifecycle.odoo_effect import (
    Runner, EffectError, no_symlink, reserve, permit, emit, validate_database,
    require_new_target, verified_observation, MAX_OUTPUT, classify_error, gate_owner,
    install_termination_handler, STREAM_REFUSALS, TENANT_DB_ROLE, AI_TENANT_SCHEMA, GATE_NAME,
)
from deploy.release.tenant_postgres import POSTGRES_ADMIN_ROLE, identifier, tenant_bootstrap_sql, tenant_create_database_sql, tenant_isolation_sql
AI_ROLE = 'liwan_ai'
MAX_ARCHIVE = 2 * 1024 * 1024 * 1024
MAX_MEMBERS = 100000
MAX_MANIFEST = 64 * 1024  # the package manifest is a few hundred bytes of digests and sizes
MAX_INVENTORY = 16 * 1024 * 1024  # the restored target's inventory, kept whole in the completion record
RESTORE_HOST = '-h restore-db'
# One console backup under `<stateDir>/backups/<backupId>/`: the reservation, a filesystem store of its own
# holding the one encrypted `candidate` artifact, and the private plaintext directory of a running attempt.
RESERVATION_NAME = 'reservation.json'
STORE_DIRECTORY = 'store'
PLAINTEXT_DIRECTORY = '.plaintext-'
FILESTORE_ARCHIVE = 'filestore.tar'
# How a filestore names an attachment's file: `<first two hex of the SHA-1>/<SHA-1>`.
FILESTORE_KEY = re.compile(r'[a-f0-9]{2}/[a-f0-9]{40}')
DB_SERVICE = 'db'
# The PostgreSQL client a `db` container runs for the capture: the password reaches libpq through the
# service environment only, and the argv is the package's own.
DB_CLIENT_SCRIPT = 'set -eu; export PGPASSWORD="$POSTGRES_PASSWORD"; exec "$@"'
# Run inside the `odoo` container: the named filestore objects of one database as a tar on stdout. The keys
# arrive on stdin as JSON. An object that is absent, a link or not a regular file is left out, never followed:
# the package counts it as a missing reference.
PACK_OBJECTS = '''import json,os,stat,sys,tarfile
flags=os.O_RDONLY|os.O_NOFOLLOW
def open_object(key):
 head,name=key.split('/')
 try:
  parent=os.open(os.path.join(root,head),flags|os.O_DIRECTORY)
 except OSError: return None
 try:
  descriptor=os.open(name,flags,dir_fd=parent)
 except OSError: return None
 finally: os.close(parent)
 if not stat.S_ISREG(os.fstat(descriptor).st_mode):
  os.close(descriptor);return None
 return descriptor
if os.path.realpath(root)!=root: raise Exception('filestore_link')
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|') as out:
 for key in json.load(sys.stdin):
  descriptor=open_object(key)
  if descriptor is None: continue
  with os.fdopen(descriptor,'rb') as content:
   member=tarfile.TarInfo(key);member.size=os.fstat(content.fileno()).st_size
   out.addfile(member,content)
'''



def create_database_script(database):
    """Stage `restore-create`: the admin creates the empty target, in database postgres only.

    A separate stage so that restore() drops the name only after THIS operation created it: a failed CREATE
    (the name already exists, made by someone else) must never lead to a drop of that other database.
    """
    create = shlex.quote(tenant_create_database_sql(database))
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + RESTORE_HOST + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + create)


def restore_database_script(database):
    """Stage `restore-db`: the admin prepares the created target, then the runtime role restores schema `public`.

    No tenant-controlled code runs in a superuser session. The admin only closes the database to
    PUBLIC, runs the fixed bootstrap (extension, CREATE on public) and the fixed AI schema skeleton, all catalog
    statements pinned to pg_catalog. The archive is then restored while logged in as the runtime role, which
    cannot get back to a superuser. `-n public` leaves out entries without a schema (extensions and their comments,
    schema entries and their ACLs) because the skeleton owns them; `--no-owner` gives every object to the login role.
    Nothing is atomic across the stages: restore() drops the fresh target when one fails after its creation.
    """
    isolation = shlex.quote(tenant_isolation_sql(database, TENANT_DB_ROLE))
    bootstrap = shlex.quote(tenant_bootstrap_sql(TENANT_DB_ROLE))
    admin = 'psql ' + RESTORE_HOST + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q '
    schema = AI_TENANT_SCHEMA.read_text()
    delimiter = 'LIWAN_TENANT_SCHEMA'
    if delimiter in schema:
        raise EffectError('restore_script_invalid')
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            + admin + '-d postgres -c ' + isolation + '\n'
            + admin + '-d "$1" -c ' + bootstrap + '\n'
            + admin + '-d postgres -v tenant_db="$1" -f - <<\'' + delimiter + "'\n" + schema.rstrip('\n') + '\n' + delimiter + '\n'
            + 'export PGPASSWORD="$ODOO_DB_PASSWORD"\n'
            + 'exec pg_restore ' + RESTORE_HOST + ' -U ' + TENANT_DB_ROLE + ' --no-owner -n public --exit-on-error --single-transaction -d "$1"')


def restore_ai_script():
    """Stage `restore-ai`: schema liwan_ai restored while logged in as its owner.

    Without an AI password the stage only skips a cluster that has no `liwan_ai` role at all and an archive that holds
    no `liwan_ai` object beyond the empty schema; a cluster that has the role but no password to log in with, or an
    archive that carries AI data the cluster cannot restore, fails with an explicit code instead of silently losing it.
    """
    role = shlex.quote("SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = '" + AI_ROLE + "'")
    return ('set -eu\nif [ -z "${AI_DB_PASSWORD:-}" ]; then\n'
            '  export PGPASSWORD="$POSTGRES_PASSWORD"\n'
            '  present=$(psql ' + RESTORE_HOST + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -At -d postgres -c ' + role + ')\n'
            '  if [ -n "$present" ]; then echo ai_password_missing >&2; exit 1; fi\n'
            '  listing=$(pg_restore -l -n ' + AI_ROLE + ') || { echo ai_archive_unreadable >&2; exit 1; }\n'
            '  if printf \'%s\\n\' "$listing" | grep -Ev \'^;|^[0-9]+; [0-9]+ [0-9]+ (SCHEMA|ACL|COMMENT) \' | grep -q .; then echo ai_data_without_role >&2; exit 1; fi\n'
            '  exit 0\nfi\n'
            'export PGPASSWORD="$AI_DB_PASSWORD"\n'
            'exec pg_restore ' + RESTORE_HOST + ' -U ' + AI_ROLE + ' --no-owner -n liwan_ai --exit-on-error --single-transaction -d "$1"')


def drop_target_script(database):
    """Stage `restore-drop`: removes the fresh target after a failed restore; the admin runs it in database postgres only."""
    drop = shlex.quote('DROP DATABASE IF EXISTS ' + identifier(database) + ' WITH (FORCE)')
    return ('set -eu\nexport PGPASSWORD="$POSTGRES_PASSWORD"\n'
            'exec psql ' + RESTORE_HOST + ' -U ' + POSTGRES_ADMIN_ROLE + ' -v ON_ERROR_STOP=1 -q -d postgres -c ' + drop)


def sha256_file(path):
    no_symlink(Path(path))
    if not Path(path).is_file() or Path(path).stat().st_size > MAX_ARCHIVE:
        raise EffectError('artifact_invalid')
    value = hashlib.sha256()
    with open(path, 'rb') as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
    return value.hexdigest()


def require_hash(path, expected):
    if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected) or sha256_file(path) != expected:
        raise EffectError('artifact_hash_mismatch')


def safe_members(archive):
    seen, files, directories, size, result = set(), set(), set(), 0, []
    for member in archive:
        name = member.name
        path = PurePosixPath(name)
        if (not name or len(name) > 1024 or name.startswith('/') or '\\' in name or '..' in path.parts
                or str(path) != name.rstrip('/') or path.is_absolute()
                or name in seen or not (member.isfile() or member.isdir())):
            raise EffectError('archive_invalid')
        normalized = str(path)
        if normalized in seen or member.size < 0:
            raise EffectError('archive_invalid')
        parents = [str(parent) for parent in path.parents if str(parent) != '.']
        if any(parent in files for parent in parents) or (member.isfile() and normalized in directories):
            raise EffectError('archive_invalid')
        directories.update(parents)
        if member.isfile(): files.add(normalized)
        else: directories.add(normalized)
        seen.add(normalized)
        size += member.size
        if size > MAX_ARCHIVE or len(seen) > MAX_MEMBERS:
            raise EffectError('archive_limit')
        result.append(member)
    return result


def validate_archive(path):
    no_symlink(Path(path))
    if Path(path).stat().st_size > MAX_ARCHIVE:
        raise EffectError('archive_limit')
    try:
        with tarfile.open(path, 'r:') as archive:
            return len(safe_members(archive))
    except (tarfile.TarError, OSError):
        raise EffectError('archive_invalid') from None


MAX_DATABASE_ATTACHMENT = 64 * 1024 * 1024


def database_attachment_digest(kind, checksum, file_size, actual_size, read_chunk):
    """Bounded DB binary validation; the return value contains digests only."""
    if kind == 'url':
        return None
    if kind != 'binary' or type(file_size) is not int or file_size < 0:
        raise EffectError('attachment_metadata_invalid')
    size = 0 if actual_size is None else actual_size
    if type(size) is not int or size != file_size or size < 0 or size > MAX_DATABASE_ATTACHMENT:
        raise EffectError('attachment_size_invalid')
    sha1, sha256 = hashlib.sha1(), hashlib.sha256()
    offset = 0
    while offset < size:
        length = min(1024 * 1024, size - offset)
        value = read_chunk(offset, length)
        if not isinstance(value, (bytes, bytearray, memoryview)) or len(value) != length:
            raise EffectError('attachment_bytes_invalid')
        sha1.update(value); sha256.update(value); offset += length
    # Newly empty records may have no checksum; explicit empty binaries have
    # SHA1(empty), following stock ir.attachment._compute_checksum.
    if checksum != sha1.hexdigest() and not (size == 0 and checksum is None):
        raise EffectError('attachment_checksum_invalid')
    return {'sha256': sha256.hexdigest(), 'size': size}


# Helper scripts execute only inside the fixed, project-labelled Odoo services.
CONNECTION = '''import configparser, json, os, psycopg2
c=configparser.ConfigParser(interpolation=None);c.read('/etc/odoo/odoo.conf'); c=c['options']
def connect(name):
 return psycopg2.connect(host=c['db_host'],port=c.get('db_port','5432'),user=c['db_user'],password=c['db_password'],dbname=name)
'''
def read_inventory(connect, database):
    with closing(connect(database)) as conn, conn:
     conn.set_session(readonly=True)
     with conn.cursor() as cr:
      cr.execute('SELECT id,store_fname,checksum,COALESCE(file_size,0) FROM ir_attachment ORDER BY id'); attachments=cr.fetchall()
      cr.execute('SELECT id,type,checksum,COALESCE(file_size,0),octet_length(db_datas) FROM ir_attachment WHERE store_fname IS NULL ORDER BY id')
      database_rows=cr.fetchall()
      if len(database_rows)>MAX_MEMBERS or sum(row[4] or 0 for row in database_rows)>MAX_ARCHIVE: raise EffectError('attachment_limit')
      database_attachments=[]
      for attachment_id,kind,checksum,size,actual_size in database_rows:
       def read_chunk(offset,length):
        cr.execute('SELECT substring(db_datas from %s for %s) FROM ir_attachment WHERE id=%s',(offset+1,length,attachment_id))
        return cr.fetchone()[0]
       digest=database_attachment_digest(kind,checksum,size,actual_size,read_chunk)
       if digest is not None: database_attachments.append([attachment_id,digest['sha256'],digest['size']])
      cr.execute('SELECT count(*) FROM project_project'); projects=cr.fetchone()[0]
      cr.execute('SELECT count(*) FROM project_task'); tasks=cr.fetchone()[0]
      cr.execute("SELECT name,latest_version,state FROM ir_module_module WHERE state IN ('installed','to install','to upgrade','to remove') ORDER BY name"); modules=cr.fetchall()
      if any(row[2]!='installed' for row in modules): raise Exception('module_state')
      cr.execute('SELECT row_to_json(p) FROM liwan_tenant_profile p ORDER BY id'); profile=[r[0] for r in cr.fetchall()]
      if len(profile)!=1 or profile[0].get('policy_revision',0)<1: raise Exception('profile')
    return {'attachments':attachments,'databaseAttachments':database_attachments,'projects':projects,'tasks':tasks,'modules':modules,'profile':profile}



def read_odoo_readiness(config, database, *, restore):
    """Use the running worker's tenant-bound public route with no session."""
    from http.client import HTTPConnection

    if (config.get('dbfilter') != '^%h$'
            or config.get('db_host') != ('restore-db' if restore else 'db')):
        raise ValueError('odoo_route_unverified')
    client = HTTPConnection('127.0.0.1', 8069, timeout=25)
    try:
        client.request('GET', '/api/v1/branding', headers={'Host': database})
        response = client.getresponse()
        if response.status != 200:
            raise ValueError('odoo_route_unverified')
        payload = json.loads(response.read(MAX_OUTPUT + 1))
        if (not isinstance(payload, dict) or not isinstance(payload.get('name'), str)
                or not isinstance(payload.get('primary_color'), str)):
            raise ValueError('odoo_route_unverified')
    finally:
        client.close()
    return {'database': database}


def restore_inventory_matches(original, current, commercial=None):
    if commercial is None:
        return current == original
    before, after = original['profile'][0], current['profile'][0]
    if (after.get('commercial_revision_id') != commercial['revisionId']
            or after.get('commercial_digest') != commercial['digest']):
        return False
    changed = {'commercial_revision_id', 'commercial_digest', 'commercial_applied_at',
               'features', 'retained_read_features', 'policy_revision', 'write_uid', 'write_date'}
    if ({k: v for k, v in before.items() if k not in changed}
            != {k: v for k, v in after.items() if k not in changed}):
        return False
    if after['policy_revision'] < before['policy_revision']:
        return False
    if any(current[key] != original[key] for key in ('projects', 'tasks')):
        return False
    # Subscription installation can add module and attachment rows. Every
    # backed-up module and attachment must still match its original entry.
    return all(set(map(tuple, original[key])) <= set(map(tuple, current[key]))
               for key in ('modules', 'attachments', 'databaseAttachments'))


class ComposeDatabase:
    """The package's ``DatabaseTransport`` through the compose ``db`` service."""

    def __init__(self, runner):
        self.runner = runner

    def dump(self, db_name, target):
        if db_name != self.runner.database:
            raise EffectError('database_invalid')
        self.runner.dump_database_to(target)

    def table_data(self, dump, table, target):
        self.runner.table_data_to(dump, table, target)


class ComposeFilestore:
    """The capture half of the package's ``BucketSource``: the tenant filestore inside the ``odoo`` service."""

    def __init__(self, runner):
        self.runner = runner

    def reference_key(self, store_fname):
        key = backup_bucket.filestore_reference_key(store_fname)
        if not FILESTORE_KEY.fullmatch(key):
            raise EffectError('attachment_path')
        return key

    def get_files(self, keys, root):
        self.runner.copy_filestore_objects(keys, root)


def unpack_objects(archive, keys, root):
    """Write the members of the ``odoo`` container's tar under ``root``: regular files at requested keys only."""
    wanted, seen = set(keys), set()
    try:
        with tarfile.open(archive, 'r:') as bundle:
            for member in bundle:
                if not member.isfile() or member.name not in wanted or member.name in seen:
                    raise EffectError('archive_invalid')
                seen.add(member.name)
                target = Path(root).joinpath(*member.name.split('/'))
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with bundle.extractfile(member) as content, target.open('xb') as output:
                    shutil.copyfileobj(content, output)
    except (tarfile.TarError, OSError):
        raise EffectError('archive_invalid') from None


def pack_objects(objects, keys, archive):
    """The restored objects as the plain tar the restore container unpacks into the target filestore."""
    with tarfile.open(archive, 'x:') as bundle:
        for key in sorted(keys):
            bundle.add(Path(objects).joinpath(*key.split('/')), arcname=key, recursive=False)


class BackupRunner(Runner):
    def __init__(self, request):
        super().__init__(request)
        self.base += ['--profile', 'restore']
        self.authority = request['authority']
        self.backup_id = self.authority['backupId']
        if not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', self.backup_id):
            raise EffectError('artifact_identity_invalid')
        self.artifact = self.root / 'backups' / self.backup_id
        self.store_root = self.artifact / STORE_DIRECTORY
        self.tenant = request['job']['binding']['tenantId']
        # The private plaintext directory of the running capture or restore; set while one is open.
        self.work_root = None
        self.operation = request['job']['operation']
        self.target = validate_database(self.authority['targetDatabase']) if self.operation == 'restore' else None
        if self.target == self.database:
            raise EffectError('existing_target_refused')
        self.complete_path = self.root / 'restore-effects' / (request['job']['requestId'] + '.complete')

    def attempt_name(self, stage):
        attempt = self.request.get('attemptId') or self.request['job']['requestId']
        return self.config['projectName'] + '-effect-' + attempt[:8] + '-' + stage

    def helper_args(self, service, stage, script):
        self.current_container = self.attempt_name(stage)
        return self.base + ['run', '--rm', '--no-deps', '-T', '--name', self.current_container,
                            '--entrypoint', '/opt/venv/bin/python', service, '-c', script]

    def helper(self, service, stage, script, *, stdin=''):
        try:
            # Compose emits progress on stderr independently of the helper's JSON.
            return self.command(self.helper_args(service, stage, script), stdin=stdin, timeout=180, stdout_only=True)
        finally:
            self.current_container = None

    def stream(self, args, *, destination=None, source=None, limit=MAX_ARCHIVE):
        # Binary artifacts bypass JSON/log buffers. Docker descendant is tracked.
        incoming = open(source, 'rb') if source else subprocess.DEVNULL
        # Created 0600 from the first moment: the artifact directory is readable by the worker's group.
        outgoing = os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') if destination else subprocess.DEVNULL
        # The stage's own refusal word goes to a private file, never to the log the group can read.
        reason = tempfile.TemporaryFile()
        try:
            self.child = subprocess.Popen(args, stdin=incoming, stdout=outgoing, stderr=reason)
            deadline = time.monotonic() + 600
            while self.child.poll() is None:
                if time.monotonic() >= deadline or (destination and Path(destination).stat().st_size > limit):
                    self.cancel()
                    raise EffectError('artifact_limit')
                time.sleep(0.1)
            if self.child.returncode:
                reason.seek(0)
                refusal = reason.read(4096).decode('utf-8', 'replace')
                raise EffectError(next((code for code in STREAM_REFUSALS if code in refusal), 'artifact_command_failed'))
            if destination:
                outgoing.flush(); os.fsync(outgoing.fileno())
                if Path(destination).stat().st_size > limit:
                    raise EffectError('archive_limit')
        except subprocess.TimeoutExpired:
            self.cancel()
            raise EffectError('artifact_timeout') from None
        finally:
            reason.close()
            if source: incoming.close()
            if destination: outgoing.close()
            self.child = None
            self.current_container = None

    def pg_stream(self, service, stage, script, database, *, destination=None, source=None):
        self.current_container = self.attempt_name(stage)
        # Fixed script, validated positional DB argument. Password stays in service env.
        args = self.base + ['run', '--rm', '--no-deps', '-T', '--name', self.current_container,
            '--entrypoint', '/bin/sh', service, '-c', script, 'liwan-backup', database]
        self.stream(args, destination=destination, source=source)

    def db_client(self, stage, argv, *, destination, source=None):
        """Run one of the package's PostgreSQL client lines inside a ``db`` container, through ``exec``."""
        self.current_container = self.attempt_name(stage)
        self.stream(self.base + ['run', '--rm', '--no-deps', '-T', '--name', self.current_container,
                                 '--entrypoint', '/bin/sh', DB_SERVICE, '-c', DB_CLIENT_SCRIPT, 'sh', *argv],
                    destination=destination, source=source)

    def dump_database_to(self, destination):
        """Stream a custom-format archive of the tenant database out of the ``db`` container.

        The argv is the package's one ``pg_dump`` line in its container form, so the flags stay a single fact.
        """
        self.db_client('dump', build_dump_argv(db_name=self.database, pg_host=DB_SERVICE,
                                               pg_user=POSTGRES_ADMIN_ROLE, container=True), destination=destination)

    def table_data_to(self, dump, table, destination):
        """One table's ``COPY`` script read back out of the dump: archive on stdin, script on stdout, no database."""
        self.db_client('table-data', build_pg_restore_table_argv(table=table, container=True),
                       destination=destination, source=dump)

    def copy_filestore_objects(self, keys, root):
        """Copy the named filestore objects that exist to ``root/<key>``: one tar through the ``odoo`` service.

        The key list and the tar stay in this attempt's private directory, outside the snapshot the package
        archives, and are removed before the call returns.
        """
        with tempfile.TemporaryDirectory(dir=self.work_root, prefix='objects-') as scratch:
            wanted, archive = Path(scratch) / 'keys.json', Path(scratch) / FILESTORE_ARCHIVE
            wanted.write_text(json.dumps(list(keys), separators=(',', ':')))
            script = 'root=' + repr('/var/lib/odoo/filestore/' + self.database) + '\n' + PACK_OBJECTS
            self.stream(self.helper_args('odoo', 'pack', script), destination=archive, source=wanted)
            unpack_objects(archive, keys, root)

    def inspect_service(self, service):
        ids = self.command(self.base + ['ps', '-a', '-q', service]).strip().splitlines()
        if len(ids) != 1:
            raise EffectError('service_unavailable')
        value = json.loads(self.command(['docker', 'inspect', ids[0]]))[0]
        labels = value['Config'].get('Labels', {})
        if labels.get('com.docker.compose.project') != self.config['projectName'] or labels.get('com.docker.compose.service') != service:
            raise EffectError('foreign_project')
        return value

    def inventory(self, service, database):
        validation='import hashlib\nclass EffectError(Exception): pass\nMAX_DATABASE_ATTACHMENT='+str(MAX_DATABASE_ATTACHMENT)+'\nMAX_MEMBERS='+str(MAX_MEMBERS)+'\nMAX_ARCHIVE='+str(MAX_ARCHIVE)+'\n'+inspect.getsource(database_attachment_digest)
        script = CONNECTION + validation + '\nfrom contextlib import closing\n' + inspect.getsource(read_inventory) + '\nprint(json.dumps(read_inventory(connect,' + repr(database) + '),default=str,separators=(\",\",\":\")))'
        # Streamed to a file: the helper's JSON grows with the attachment count and must not pass
        # through the 64 KiB command buffer. A runaway ends in the stream's artifact_limit or archive_limit error.
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'inventory.json'
            self.stream(self.helper_args(service, 'inventory', script), destination=destination, limit=MAX_INVENTORY)
            return json.loads(destination.read_text())

    def files_exist(self, service, database):
        script = 'import json;from pathlib import Path;p=Path(' + repr('/var/lib/odoo/filestore/' + database) + ');print(json.dumps(p.exists() or p.is_symlink()))'
        return json.loads(self.helper(service, 'exists-files', script))

    def database_exists(self, service, database):
        script = CONNECTION + '\nwith connect("postgres") as c:\n with c.cursor() as cr:\n  cr.execute("SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname=%s)",(' + repr(database) + ',));print(json.dumps(cr.fetchone()[0]))\n'
        return json.loads(self.helper(service, 'exists-db', script))

    def check_files(self, service, database, inventory):
        # Every referenced file gets SHA1, size and containment checks. DB-backed
        # attachments are independently streamed and hashed by inventory().
        # The rows travel on stdin: one argv string is capped at 128 KiB (MAX_ARG_STRLEN) and the list grows with the tenant.
        script = '''import hashlib,json,re,sys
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
        self.helper(service, 'check-files', 'database=' + repr(database) + '\n' + script, stdin=json.dumps(inventory['attachments'], separators=(',', ':')))

    def verify_odoo_readiness(self, service, database):
        database = validate_database(database)
        if service not in ('odoo', 'restore-odoo'):
            raise EffectError('service_unavailable')
        # The exact Host dbfilter selects the intended registry. Branding reads
        # its tenant profile and root company on the running Odoo process.
        script = ('import configparser,json\nMAX_OUTPUT='+str(MAX_OUTPUT)+'\n'
                  + inspect.getsource(read_odoo_readiness)
                  + "\nconfig=configparser.ConfigParser(interpolation=None)\n"
                    "config.read('/etc/odoo/odoo.conf')\n"
                  + f"print(json.dumps(read_odoo_readiness(config['options'], {database!r}, restore={service == 'restore-odoo'})))\n")
        response = self.command(self.base + ['exec', '-T', service, '/opt/venv/bin/python', '-'],
                                stdin=script, timeout=40, stdout_only=True)
        if json.loads(response) != {'database': database}:
            raise EffectError('restore_readback_mismatch')

    def store(self):
        return s3_client.FilesystemStore(self.store_root)

    def read_artifact(self):
        """The one artifact of this backup, after the manifest, identity and ciphertext checks.

        The manifest must be the bytes the control plane recorded, carry a valid authentication tag for the
        operator's key, name this tenant as a ``candidate``, and pin the ciphertext the store holds. A backup
        is checked against the job that reserved it; a restore against the two digests its approval pinned.
        Nothing is decrypted here.
        """
        no_symlink(self.store_root)
        if not self.store_root.is_dir():  # checked first: opening a filesystem store creates its root
            raise EffectError('artifact_invalid')
        reservation = self.read_reservation()
        refs = backup_artifact.footprints(self.store(), self.tenant, kinds=(KIND_CANDIDATE,))[KIND_CANDIDATE]
        if len(refs) != 1:
            raise EffectError('artifact_invalid')
        ref = refs[0]
        manifest_path = self.store_root.joinpath(*ref.manifest_key.split('/'))
        no_symlink(manifest_path)
        if manifest_path.stat().st_size > MAX_MANIFEST:
            raise EffectError('manifest_invalid')
        if self.authority.get('manifestSha256'):
            require_hash(manifest_path, self.authority['manifestSha256'])
        try:
            manifest = BackupManifest.from_json(manifest_path.read_bytes(), self.passphrase_file())
        except BackupError:
            raise EffectError('manifest_invalid') from None
        if (manifest.tenant, manifest.kind, manifest.captured_at) != (ref.tenant, ref.kind, ref.captured_at):
            raise EffectError('artifact_identity_invalid')
        if self.operation == 'backup' and reservation['digest'] != self.request['payloadDigest']:
            raise EffectError('artifact_identity_invalid')
        if self.operation == 'restore' and (manifest.database_sha256 != self.authority['databaseSha256']
                                            or manifest.contents_sha256 != self.authority['filestoreSha256']):
            raise EffectError('artifact_hash_mismatch')
        ciphertext = self.store_root.joinpath(*ref.artifact_key.split('/'))
        require_hash(ciphertext, manifest.ciphertext_sha256)
        if ciphertext.stat().st_size != manifest.ciphertext_bytes:
            raise EffectError('artifact_hash_mismatch')
        return ref, manifest, reservation

    def read_reservation(self):
        """What the capture reserved: the job it ran for and the two images it captured from."""
        path = self.artifact / RESERVATION_NAME
        no_symlink(path)
        if not path.is_file() or path.stat().st_size > MAX_MANIFEST:
            raise EffectError('artifact_invalid')
        reservation = json.loads(path.read_text())
        if not isinstance(reservation, dict) or set(reservation) != {'digest', 'attemptId', 'sourceImageId', 'postgresImageId'}:
            raise EffectError('artifact_invalid')
        return reservation

    @contextmanager
    def private_directory(self):
        """An owner-only directory inside the artifact directory, removed when the block ends.

        Every plaintext byte of a capture or a restore lives under it. A killed attempt leaves it behind;
        ``remove_plaintext_orphans`` sweeps it.
        """
        with tempfile.TemporaryDirectory(dir=self.artifact, prefix=PLAINTEXT_DIRECTORY) as private:
            self.work_root = Path(private)
            try:
                yield self.work_root
            finally:
                self.work_root = None

    def fetch_plaintext(self, ref, manifest, private):
        """The artifact's verified plaintext tree: the dump, and the objects exactly as its index pins them."""
        try:
            fetched = fetch_artifact(self.store(), ref, private / 'artifact', passphrase_file=self.passphrase_file())
            index = (fetched.artifact_dir / backup_artifact.CONTENTS_MEMBER).read_bytes()
            objects = fetched.artifact_dir / backup_artifact.OBJECTS_DIRECTORY
            differing = backup_bucket.compare(index, objects)
            keys = backup_bucket.parse_index(index)
        except (BackupError, OSError):
            raise EffectError('artifact_hash_mismatch') from None
        dump = fetched.artifact_dir / backup_artifact.DATABASE_MEMBER
        if (fetched.manifest != manifest or differing or hashlib.sha256(index).hexdigest() != manifest.contents_sha256
                or dump.is_symlink() or sha256_file(dump) != manifest.database_sha256):
            raise EffectError('artifact_hash_mismatch')
        return dump, objects, sorted(keys)

    def passphrase_file(self):
        """The operator's backup key file, from the one variable the release path already sets."""
        try:
            return backup_artifact.passphrase_from_environment(os.environ)
        except BackupError:
            raise EffectError('backup_key_unavailable') from None

    def reconcile(self):
        """Sweep the plaintext a killed attempt left, and only when nothing else is live.

        A gate another attempt left, or a live effect container, means somebody else may be capturing or
        restoring right now: its private directory is not an orphan. The refusal leaves everything untouched.
        """
        attempt = self.request.get('attemptId') or ''
        owner = gate_owner(self.root)
        if owner not in (None, attempt):
            raise EffectError('runtime_requires_intervention')
        self.assert_no_effect_containers(ignore_attempt=attempt, code='runtime_requires_intervention')
        self.remove_plaintext_orphans()
        return 'done'

    def remove_plaintext_orphans(self):
        """Delete the plaintext a killed attempt left behind.

        A SIGKILL inside the private block leaves ``.plaintext-*`` under ``backups/<id>/`` with a dump and
        the tenant's files in it, and its TemporaryDirectory never runs. Only a caller that holds the runtime gate,
        or a reconcile that proved nothing else is live, sweeps: those directories hold tenant data.
        """
        backups = self.root / 'backups'
        if backups.is_symlink() or not backups.is_dir():
            return
        for artifact_dir in backups.glob('*'):
            if artifact_dir.is_symlink() or not artifact_dir.is_dir():
                continue
            for orphan in artifact_dir.glob(PLAINTEXT_DIRECTORY + '*'):
                if orphan.is_symlink() or not orphan.is_dir():
                    continue
                try:
                    shutil.rmtree(orphan)
                except OSError:
                    # A removal that fails leaves tenant data in plaintext. Name the path, never what it
                    # holds, and keep going: one stuck directory must not block the capture or the other removals.
                    sys.stderr.write(f'liwan backup: plaintext directory left in place: {orphan}\n')

    def capture(self):
        """One encrypted ``candidate`` artifact of the tenant, captured while the shared Odoo keeps serving.

        The package takes one dump, reads the attachment rows back out of that dump, fetches exactly the
        files they name and checks each against the row's size and SHA-1; a shortfall restarts from a new
        dump and a lasting one leaves no manifest. Nothing is stopped and no session is drained.
        """
        self.assert_no_effect_containers()
        self.remove_plaintext_orphans()
        # Without the key no artifact can be written, and that is knowable before anything is reserved.
        passphrase = self.passphrase_file()
        source_image=self.inspect_service('odoo')['Image'];postgres_image=self.inspect_service(DB_SERVICE)['Image']
        permit('reserve')
        backups=self.root/'backups';backups.mkdir(mode=0o700,exist_ok=True);no_symlink(backups)
        self.artifact.mkdir(mode=0o700);self.artifact.chmod(0o750)  # explicit: UMask=0077 masks mkdir's mode; the worker's group reads the reservation and the manifest
        reservation=self.artifact/RESERVATION_NAME
        reserve(reservation,{'digest':self.request['payloadDigest'],'attemptId':self.request['attemptId'],
            'sourceImageId':source_image,'postgresImageId':postgres_image})
        reservation.chmod(0o640)
        permit('capture')
        source = CaptureSource(db_name=self.database, bucket=ComposeFilestore(self), transport=ComposeDatabase(self))
        with self.private_directory() as private:
            try:
                capture_artifact(store=self.store(), tenant=self.tenant, source=source, kind=KIND_CANDIDATE,
                                 work_root=private, passphrase_file=passphrase)
            except BackupError:
                # The package's message can name a path or a count; only the fact crosses the boundary.
                raise EffectError('capture_refused') from None
        ref, _manifest, _reservation = self.read_artifact()
        permit('complete')
        self.publish_artifact(ref)

    def publish_artifact(self, ref):
        """Open the finished artifact to the worker's group: the manifest to read, the ciphertext never."""
        directory = self.store_root.joinpath(*ref.manifest_key.split('/')).parent
        for name in (backup_artifact.ARTIFACT_CIPHERTEXT_NAME, backup_artifact.CHECKSUMS_NAME):
            (directory / name).chmod(0o600)
        (directory / backup_artifact.MANIFEST_NAME).chmod(0o640)
        for entry in (directory, *directory.parents):
            entry.chmod(0o750)
            if entry == self.store_root:
                break

    def restore(self):
        ref, manifest, reservation = self.read_artifact()  # the manifest, identity and ciphertext checks precede mutations
        if self.inspect_service('restore-odoo')['Image']!=reservation['sourceImageId'] or self.inspect_service('restore-db')['Image']!=reservation['postgresImageId']:
            raise EffectError('restore_image_mismatch')
        for service in ('odoo','restore-odoo'):
            require_new_target(self.database_exists(service,self.target),self.files_exist(service,self.target))
        # A new restore may follow a capture that a signal killed inside its private block: the plaintext it
        # left is this attempt's to remove, because the runtime gate is held from here on.
        self.remove_plaintext_orphans()
        permit('reserve')
        reservations=self.root/'restore-effects';reservations.mkdir(mode=0o700,exist_ok=True);no_symlink(reservations)
        reserve(reservations/(self.target+'.json'),{'approvalId':self.authority['approvalId'],'backupId':self.backup_id,'digest':self.request['payloadDigest'],'attemptId':self.request['attemptId'],'fence':self.request['fence']})
        # The archive restores account state unchanged. The target classification is new.
        classification=self.root/'classifications'/(self.target+'.json')
        reserve(classification,{'schema_version':1,'database':self.target,'commercial_mode':'saas','entitlement_source':'control_plane','expected_valid_until':None,'valid_until_action':'preserve'})
        classification.chmod(0o644)
        permit('restore-database')
        with self.private_directory() as private:
            dump, objects, keys = self.fetch_plaintext(ref, manifest, private)
            self.pg_stream('restore-db','restore-create',create_database_script(self.target),self.target)
            try:
                self.pg_stream('restore-db','restore-db',restore_database_script(self.target),self.target,source=dump)
                self.pg_stream('restore-db','restore-ai',restore_ai_script(),self.target,source=dump)
            except BaseException:
                # The stages are not one transaction: this operation created the target, so a failed phase drops it whole.
                self.pg_stream('restore-db','restore-drop',drop_target_script(self.target),self.target)
                raise
            permit('restore-filestore')
            archive = private / FILESTORE_ARCHIVE
            pack_objects(objects, keys, archive)
            validate_archive(archive)
            # Validation is repeated INSIDE the destination before writing its first file.
            unpack='import os,sys,tarfile,tempfile,shutil\nfrom pathlib import Path,PurePosixPath\nclass EffectError(Exception): pass\nMAX_ARCHIVE='+str(MAX_ARCHIVE)+'\nMAX_MEMBERS='+str(MAX_MEMBERS)+'\n'+inspect.getsource(safe_members)+'''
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
            self.stream(self.helper_args('restore-odoo','unpack','database='+repr(self.target)+'\n'+unpack),source=archive)
        permit('verify')
        inventory=self.restored_inventory()
        # The restored rows must name exactly the objects the artifact carried: none missing, none unreferenced.
        if {row[1] for row in inventory['attachments'] if row[1] is not None}!=set(keys):
            raise EffectError('restore_readback_mismatch')
        permit('complete')
        # The inventory read from the fresh target is what a later observation compares the target with.
        reserve(self.complete_path,{'approvalId':self.authority['approvalId'],'backupId':self.backup_id,'targetDatabase':self.target,'digest':self.request['payloadDigest'],'attemptId':self.request['attemptId'],'fence':self.request['fence'],'manifestSha256':self.authority['manifestSha256'],'inventory':inventory})

    def restored_inventory(self):
        """The target's inventory, after every file it references and its Odoo route were checked."""
        inventory=self.inventory('restore-odoo',self.target)
        self.check_files('restore-odoo',self.target,inventory)
        self.verify_odoo_readiness('restore-odoo', self.target)
        return inventory

    def apply(self):
        self.preflight()
        if self.operation=='backup': self.capture()
        elif self.operation=='restore': self.restore()
        else: raise EffectError('operation_unavailable')
        emit({'result':{'applied':True}})

    def observe(self):
        self.preflight()
        if (self.root/GATE_NAME).exists(): return {'state':'unknown'}
        if self.operation=='backup':
            if not self.artifact.exists(): return {'state':'absent'}
            if not self.authority.get('manifestSha256'): return {'state':'unknown'}
            self.read_artifact()
            return verified_observation(self.request,True)
        if not self.complete_path.exists():
            reserved=self.root/'restore-effects'/(self.target+'.json')
            if reserved.exists() or self.database_exists('restore-odoo',self.target) or self.files_exist('restore-odoo',self.target):return {'state':'partial'}
            return {'state':'absent'}
        no_symlink(self.complete_path)
        completion=json.loads(self.complete_path.read_text())
        expected={'approvalId':self.authority['approvalId'],'backupId':self.backup_id,'targetDatabase':self.target,'digest':self.request['payloadDigest'],'manifestSha256':self.authority['manifestSha256']}
        if any(completion.get(k)!=v for k,v in expected.items()):return {'state':'partial'}
        # Effects ran by now: a writer here is not a retryable pre-gate refusal.
        self.assert_no_effect_containers(code='runtime_writer_after_effect')
        self.read_artifact()
        if not isinstance(completion.get('inventory'),dict):return {'state':'partial'}
        if not restore_inventory_matches(completion['inventory'],self.restored_inventory(),self.request.get('commercial')):
            raise EffectError('restore_readback_mismatch')
        return verified_observation(self.request,True)


def main():
    runner=None
    try:
        raw=sys.stdin.readline(MAX_OUTPUT+1)
        if len(raw)>MAX_OUTPUT:raise EffectError('input_invalid')
        request=json.loads(raw);runner=BackupRunner(request)
        install_termination_handler(runner)
        if request['action']=='observe':emit({'result':runner.observe()})
        elif request['action']=='reconcile':emit({'result':{'state':runner.reconcile()}})
        elif request['action']=='apply':runner.apply_owned()
        else:raise EffectError('operation_unavailable')
        return 0
    except Exception as exc:
        emit({'error_code':classify_error(exc)});return 1

if __name__=='__main__':
    sys.exit(main())
