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
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from deploy import s3_client
from deploy.backup import artifact as backup_artifact
from deploy.backup import bucket as backup_bucket
from deploy.backup import capture as capture_artifact, fetch_artifact
from deploy.backup import watch
from deploy.backup.dump import build_pg_dump_argv as build_dump_argv, build_pg_restore_table_argv, build_psql_argv
from deploy.backup.disk_space import Disk, require_restore_storage
from deploy.backup.errors import BackupError, BackupFormatError, NamedRefusalError, StorageInsufficientError
from deploy.backup.keyring import keyring_from_environment
from deploy.backup.manifest import KIND_CANDIDATE, BackupManifest
from deploy.backup.snapshot import CaptureSource, database_size_sql, read_size
from deploy.backup import tenant_restore
from deploy.backup.tenant_restore import pack_objects, validate_archive
from deploy.restore.stack import DB_SERVICE, RESTORE_DB_SERVICE as RESTORE_SERVICE
from tools.shared_saas_lifecycle.odoo_effect import (
    Runner, EffectError, no_symlink, reserve, permit, emit, validate_database,
    require_new_target, verified_observation, MAX_OUTPUT, classify_error, gate_owner,
    install_termination_handler, STREAM_REFUSALS, GATE_NAME,
)
from deploy.release.tenant_postgres import POSTGRES_ADMIN_ROLE
MAX_MANIFEST = 64 * 1024  # the package manifest is a few hundred bytes of digests and sizes
# The restored target's inventory is kept whole in the completion record: so much for each attachment row the manifest
# counts, and so much for the modules, the tenant profile and the rows a subscription install adds afterwards.
INVENTORY_ROW_BYTES = 256
INVENTORY_BASE_BYTES = 8 * 1024 * 1024
# What a capture stream may hold beyond the size the source reports. A dump is compressed and leaves the indexes out, but a
# value PostgreSQL stored compressed can weigh more in it, so it may also reach twice the size of the database.
CAPTURE_MARGIN_BYTES = 64 * 1024 * 1024
TAR_MEMBER_BYTES = 1024  # the header of a tar member and the padding of its last block
REASON_TAIL = 4096
# One console backup under `<stateDir>/backups/<backupId>/`: the reservation, a filesystem store of its own
# holding the one encrypted `candidate` artifact, and the private plaintext directory of a running attempt.
RESERVATION_NAME = 'reservation.json'
STORE_DIRECTORY = 'store'
PLAINTEXT_DIRECTORY = '.plaintext-'
FILESTORE_ARCHIVE = 'filestore.tar'
# How a filestore names an attachment's file: `<first two hex of the SHA-1>/<SHA-1>`.
FILESTORE_KEY = re.compile(r'[a-f0-9]{2}/[a-f0-9]{40}')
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



def sha256_file(path):
    no_symlink(Path(path))
    if not Path(path).is_file():
        raise EffectError('artifact_invalid')
    value = hashlib.sha256()
    with open(path, 'rb') as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
            watch.moved()
    return value.hexdigest()


def require_hash(path, expected):
    if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected) or sha256_file(path) != expected:
        raise EffectError('artifact_hash_mismatch')


def database_attachment_digest(kind, checksum, file_size, actual_size, read_chunk):
    """DB binary validation, one bounded chunk at a time; the return value contains digests only."""
    if kind == 'url':
        return None
    if kind != 'binary' or type(file_size) is not int or file_size < 0:
        raise EffectError('attachment_metadata_invalid')
    size = 0 if actual_size is None else actual_size
    if type(size) is not int or size != file_size or size < 0:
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
CONNECTION = '''import configparser, json, os, sys, psycopg2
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
      database_attachments=[]
      for attachment_id,kind,checksum,size,actual_size in database_rows:
       def read_chunk(offset,length):
        print('.',end='',file=sys.stderr,flush=True)  # a sign of progress for the stream that waits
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


def report_progress():
    emit({'progress': True})



class ComposeDatabase:
    """The package's ``DatabaseTransport`` through the compose ``db`` service."""

    def __init__(self, runner):
        self.runner = runner

    def dump(self, db_name, target):
        if db_name != self.runner.database:
            raise EffectError('database_invalid')
        self.runner.dump_database_to(target)

    def database_bytes(self, db_name):
        if db_name != self.runner.database:
            raise EffectError('database_invalid')
        return self.runner.database_bytes()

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

    def get_files(self, sizes, root):
        self.runner.copy_filestore_objects(sizes, root)
        return set()


def unpack_objects(archive, keys, root):
    """Write the members of the ``odoo`` container's tar under ``root``: regular files at requested keys only."""
    wanted, seen = set(keys), set()
    try:
        with tarfile.open(archive, 'r:') as bundle:
            for member in backup_artifact.tar_members(bundle):
                if not member.isfile() or member.name not in wanted or member.name in seen:
                    raise EffectError('archive_invalid')
                seen.add(member.name)
                target = Path(root).joinpath(*member.name.split('/'))
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with bundle.extractfile(member) as content, target.open('xb') as output:
                    shutil.copyfileobj(content, output)
                watch.moved()
    except (tarfile.TarError, OSError):
        raise EffectError('archive_invalid') from None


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

    def founding_database(self):
        # A restore reads its source but writes only the newly authorized destination.
        return self.target if self.operation == 'restore' else self.database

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

    def stream(self, args, *, destination=None, source=None, limit=None):
        """Run one binary stage between files: no byte of it passes through memory or a log.

        ``limit`` is the most the destination may hold, taken from what is known of this workspace; without one the free
        space of the disk is the limit. A stage has no total time: it is stopped when nothing it reads, writes or
        reports has moved for STALL_SECONDS.
        """
        incoming = open(source, 'rb') if source else subprocess.DEVNULL
        # Created 0600 from the first moment: the artifact directory is readable by the worker's group.
        outgoing = os.fdopen(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') if destination else subprocess.DEVNULL
        # The stage's own refusal word goes to a private file, never to the log the group can read.
        reason = tempfile.TemporaryFile()
        def position():
            # The child shares the offset of the file it reads, so the parent sees how far it is.
            return (os.fstat(outgoing.fileno()).st_size if destination else 0,
                    os.lseek(incoming.fileno(), 0, os.SEEK_CUR) if source else 0, os.fstat(reason.fileno()).st_size)
        try:
            self.child = subprocess.Popen(args, stdin=incoming, stdout=outgoing, stderr=reason)
            try:
                watch.follow(self.child, position, written_to=Path(destination).parent if destination else None, limit=limit)
            except NamedRefusalError as refusal:
                self.cancel()
                raise EffectError(refusal.CODE) from None
            if self.child.returncode:
                reason.seek(max(0, position()[2] - REASON_TAIL))
                said = reason.read().decode('utf-8', 'replace')
                raise EffectError(next((code for code in STREAM_REFUSALS if code in said), 'artifact_command_failed'))
            if destination:
                outgoing.flush(); os.fsync(outgoing.fileno())
                if limit is not None and Path(destination).stat().st_size > limit:
                    raise EffectError('artifact_limit')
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

    def db_client_args(self, stage, argv):
        """One of the package's PostgreSQL client lines inside a ``db`` container, through ``exec``."""
        self.current_container = self.attempt_name(stage)
        return self.base + ['run', '--rm', '--no-deps', '-T', '--name', self.current_container,
                            '--entrypoint', '/bin/sh', DB_SERVICE, '-c', DB_CLIENT_SCRIPT, 'sh', *argv]

    def database_bytes(self):
        """The size of the tenant database on its server, asked in database ``postgres``: the admin reads nothing of the tenant's."""
        argv = build_psql_argv(sql=database_size_sql(self.database), pg_host=DB_SERVICE, pg_user=POSTGRES_ADMIN_ROLE)
        try:
            return read_size(self.command(self.db_client_args('source-size', argv), timeout=180, stdout_only=True))
        finally:
            self.current_container = None

    def dump_database_to(self, destination):
        """Stream a custom-format archive of the tenant database out of the ``db`` container.

        The argv is the package's one ``pg_dump`` line in its container form, so the flags stay a single fact.
        """
        argv = build_dump_argv(db_name=self.database, pg_host=DB_SERVICE, pg_user=POSTGRES_ADMIN_ROLE, container=True)
        self.stream(self.db_client_args('dump', argv), destination=destination, limit=2 * self.database_bytes() + CAPTURE_MARGIN_BYTES)

    def table_data_to(self, dump, table, destination):
        """One table's ``COPY`` script read back out of the dump: archive on stdin, script on stdout, no database.

        The script is not compressed and nothing states its size beforehand, so the free space of the disk is its limit.
        """
        self.stream(self.db_client_args('table-data', build_pg_restore_table_argv(table=table, container=True)),
                    destination=destination, source=dump)

    def copy_filestore_objects(self, sizes, root):
        """Copy the filestore objects ``sizes`` names, with the bytes each should have, to ``root/<key>``: one tar through the ``odoo`` service.

        The key list and the tar stay in this attempt's private directory, outside the snapshot the package
        archives, and are removed before the call returns.
        """
        with tempfile.TemporaryDirectory(dir=self.work_root, prefix='objects-') as scratch:
            wanted, archive = Path(scratch) / 'keys.json', Path(scratch) / FILESTORE_ARCHIVE
            wanted.write_text(json.dumps(list(sizes), separators=(',', ':')))
            script = 'root=' + repr('/var/lib/odoo/filestore/' + self.database) + '\n' + PACK_OBJECTS
            limit = sum(sizes.values()) + len(sizes) * TAR_MEMBER_BYTES + CAPTURE_MARGIN_BYTES
            self.stream(self.helper_args('odoo', 'pack', script), destination=archive, source=wanted, limit=limit)
            unpack_objects(archive, sizes, root)

    def inspect_service(self, service):
        ids = self.command(self.base + ['ps', '-a', '-q', service]).strip().splitlines()
        if len(ids) != 1:
            raise EffectError('service_unavailable')
        value = json.loads(self.command(['docker', 'inspect', ids[0]]))[0]
        labels = value['Config'].get('Labels', {})
        if labels.get('com.docker.compose.project') != self.config['projectName'] or labels.get('com.docker.compose.service') != service:
            raise EffectError('foreign_project')
        return value

    def inventory(self, service, database, attachment_count):
        validation='import hashlib\nclass EffectError(Exception): pass\n'+inspect.getsource(database_attachment_digest)
        script = CONNECTION + validation + '\nfrom contextlib import closing\n' + inspect.getsource(read_inventory) + '\nprint(json.dumps(read_inventory(connect,' + repr(database) + '),default=str,separators=(\",\",\":\")))'
        # Streamed to a file: the helper's JSON grows with the attachment count and must not pass
        # through the 64 KiB command buffer. A runaway ends in the stream's artifact_limit error.
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'inventory.json'
            self.stream(self.helper_args(service, 'inventory', script), destination=destination,
                        limit=INVENTORY_BASE_BYTES + attachment_count * INVENTORY_ROW_BYTES)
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
        with tempfile.TemporaryDirectory() as directory:
            rows = Path(directory) / 'attachments.json'
            rows.write_text(json.dumps(inventory['attachments'], separators=(',', ':')))
            self.stream(self.helper_args(service, 'check-files', tenant_restore.check_files_script(database)), source=rows)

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
            manifest = BackupManifest.from_json(manifest_path.read_bytes(), self.keyring())
        except BackupFormatError:
            raise EffectError('backup_format_retired') from None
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
        no_symlink(ciphertext)
        if not ciphertext.is_file() or ciphertext.stat().st_size != manifest.ciphertext_bytes:
            raise EffectError('artifact_hash_mismatch')
        require_hash(ciphertext, manifest.ciphertext_sha256)
        # Everything this job reads, writes or checks is of this size: the job may take as long as it allows.
        watch.cover(manifest.plaintext_bytes + manifest.database_bytes)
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
            fetched = fetch_artifact(self.store(), ref, private / 'artifact', keyring=self.keyring())
            index = (fetched.artifact_dir / backup_artifact.CONTENTS_MEMBER).read_bytes()
            objects = fetched.artifact_dir / backup_artifact.OBJECTS_DIRECTORY
            differing = backup_bucket.compare(index, objects)
            keys = backup_bucket.parse_index(index)
        except NamedRefusalError as refusal:
            raise EffectError(refusal.CODE) from None
        except (BackupError, OSError):
            raise EffectError('artifact_hash_mismatch') from None
        dump = fetched.artifact_dir / backup_artifact.DATABASE_MEMBER
        if (fetched.manifest != manifest or differing or hashlib.sha256(index).hexdigest() != manifest.contents_sha256
                or dump.is_symlink() or sha256_file(dump) != manifest.database_sha256):
            raise EffectError('artifact_hash_mismatch')
        return dump, objects, sorted(keys)

    def keyring(self):
        """The operator's backup keyring and current key id, from the two variables the release path sets."""
        try:
            return keyring_from_environment(os.environ)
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
        keyring = self.keyring()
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
                                 work_root=private, keyring=keyring)
            except NamedRefusalError as refusal:
                raise EffectError(refusal.CODE) from None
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
        self.require_restore_room(manifest, fetched=False)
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
            # Again: the fetch took its time, and others write on these disks.
            self.require_restore_room(manifest, fetched=True)
            self.pg_stream(RESTORE_SERVICE,'restore-create',tenant_restore.create_database_script(self.target,RESTORE_SERVICE),self.target)
            try:
                self.pg_stream(RESTORE_SERVICE,'restore-db',tenant_restore.restore_database_script(self.target,RESTORE_SERVICE),self.target,source=dump)
                self.pg_stream(RESTORE_SERVICE,'restore-ai',tenant_restore.restore_ai_script(RESTORE_SERVICE),self.target,source=dump)
            except BaseException:
                # The stages are not one transaction: this operation created the target, so a failed phase drops it whole.
                self.pg_stream(RESTORE_SERVICE,'restore-drop',tenant_restore.drop_target_script(self.target,RESTORE_SERVICE),self.target)
                raise
            permit('restore-filestore')
            archive = private / FILESTORE_ARCHIVE
            pack_objects(objects, keys, archive)
            count, size = manifest.contents_object_count, manifest.contents_object_bytes
            try:
                validate_archive(archive, count, size)
            except BackupError as refusal:
                raise EffectError(str(refusal)) from None
            self.stream(self.helper_args('restore-odoo','unpack',tenant_restore.unpack_filestore_script(self.target,count,size)),source=archive)
        permit('verify')
        inventory=self.restored_inventory(manifest)
        # The restored rows must name exactly the objects the artifact carried: none missing, none unreferenced.
        if {row[1] for row in inventory['attachments'] if row[1] is not None}!=set(keys):
            raise EffectError('restore_readback_mismatch')
        permit('complete')
        # The inventory read from the fresh target is what a later observation compares the target with.
        reserve(self.complete_path,{'approvalId':self.authority['approvalId'],'backupId':self.backup_id,'targetDatabase':self.target,'digest':self.request['payloadDigest'],'attemptId':self.request['attemptId'],'fence':self.request['fence'],'manifestSha256':self.authority['manifestSha256'],'inventory':inventory})

    def require_restore_room(self, manifest, *, fetched):
        """Refuse a state or Docker disk, or the one disk that is both, that cannot hold this restore at its largest."""
        docker = json.loads(self.helper('restore-odoo', 'storage', tenant_restore.DOCKER_DISK_SCRIPT))
        try:
            require_restore_storage(Disk.of(self.artifact), Disk.from_figures(docker), manifest, fetched=fetched)
        except StorageInsufficientError as refusal:
            raise EffectError(refusal.CODE) from None

    def restored_inventory(self, manifest):
        """The target's inventory, after every file it references and its Odoo route were checked."""
        inventory=self.inventory('restore-odoo',self.target,manifest.attachment_count)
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
        _ref,manifest,_reservation=self.read_artifact()
        if not isinstance(completion.get('inventory'),dict):return {'state':'partial'}
        if not restore_inventory_matches(completion['inventory'],self.restored_inventory(manifest),self.request.get('commercial')):
            raise EffectError('restore_readback_mismatch')
        return verified_observation(self.request,True)


def main():
    runner=None
    try:
        raw=sys.stdin.readline(MAX_OUTPUT+1)
        if len(raw)>MAX_OUTPUT:raise EffectError('input_invalid')
        request=json.loads(raw);runner=BackupRunner(request)
        install_termination_handler(runner)
        watch.report_progress_to(report_progress)
        with watch.ceiling():
            if request['action']=='observe':emit({'result':runner.observe()})
            elif request['action']=='reconcile':emit({'result':{'state':runner.reconcile()}})
            elif request['action']=='apply':runner.apply_owned()
            else:raise EffectError('operation_unavailable')
        return 0
    except Exception as exc:
        emit({'error_code':classify_error(exc)});return 1

if __name__=='__main__':
    sys.exit(main())
