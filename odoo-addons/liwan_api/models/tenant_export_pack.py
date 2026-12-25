# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Packs a finished export tree into the one zip file that is downloaded, in resumable steps.

A step appends one part, at most ``STEP_BYTES`` of source, to the zip. The state dict (``plan``), which the caller commits
after each step, names the last committed part, where its entries end and its last file. The end of a committed zip (its
central directory) is also kept in a file of its own, because appending overwrites it: a step first cuts the zip back to the
committed end and writes that directory again, so a step that was killed anywhere is simply repeated. The packed sources are
deleted by the step after the commit of their part, never before, and each step syncs what the commit relies on.

Layout of a build directory: ``export.zip`` and ``work/`` (``tree/`` with the sources, ``directory_0001`` for the end of the
zip after part 1). ``work/`` goes when the export is published.
"""
import contextlib
import os
import shutil
import zipfile

from .tenant_export_archive import exported_files

ZIP_NAME = 'export.zip'
WORK = 'work'
TREE = f'{WORK}/tree'
DIRECTORY_PREFIX = 'directory_'
# One part ends at whichever limit comes first, so neither big files nor many small ones outlast a cron run. A file is
# never split: one larger than the limit is a part of its own (the build step before this one holds each file in memory).
STEP_BYTES = 512 << 20
STEP_FILES = 20_000
CHUNK = 1 << 20
FILE_MODE = 0o644
# Already compressed (a spreadsheet is a zip) or incompressible content is stored, so no CPU is spent on it.
STORED_SUFFIXES = frozenset({'.xlsx', '.zip', '.png', '.jpg', '.jpeg', '.pdf', '.docx'})


def _parts(paths):
    """The files of ``paths`` cut into parts: ``(files, bytes)`` for each."""
    part, size = [], 0
    for path in paths:
        file_size = path.stat().st_size
        if part and (size + file_size > STEP_BYTES or len(part) >= STEP_FILES):
            yield part, size
            part, size = [], 0
        part.append(path)
        size += file_size
    if part:
        yield part, size


def plan(build):
    """The state before the first step: what has to be packed, and nothing packed yet."""
    files = size = steps = 0
    for part, part_size in _parts(exported_files(build / TREE)):
        files, size, steps = files + len(part), size + part_size, steps + 1
    return {'files': files, 'bytes': size, 'steps': steps, 'part': 0, 'offset': 0, 'cursor': ''}


def run_step(build, state):
    """Append the next part, update ``state`` and return True while parts remain.

    The last step raises unless the zip holds as many files and bytes as were planned.
    """
    tree = build / TREE
    _delete_packed(tree, state['cursor'])
    _restore(build, state)
    part, _size = next(_parts(exported_files(tree)), (None, 0))
    if not part:
        msg = f'tenant export: no file is left to pack after part {state["part"]} of {state["steps"]}'
        raise ValueError(msg)
    with zipfile.ZipFile(build / ZIP_NAME, 'a', allowZip64=True) as archive:
        for path in part:
            _append(archive, tree, path)
        packed = {'files': len(archive.infolist()), 'bytes': sum(info.file_size for info in archive.infolist())}
    state.update(part=state['part'] + 1, offset=archive.start_dir, cursor=part[-1].relative_to(tree).as_posix())
    _keep_directory(build, state)
    if state['part'] < state['steps']:
        return True
    if packed != {'files': state['files'], 'bytes': state['bytes']}:
        msg = f'tenant export: the zip holds {packed}, not what was planned'
        raise ValueError(msg)
    return False


def delete_work(build):
    """Delete all but the zip, once the published export is committed."""
    shutil.rmtree(build / WORK, ignore_errors=True)


def _delete_packed(tree, cursor):
    """Delete the sources up to ``cursor``, the last file of the last committed part."""
    last = cursor.split('/')
    for path in exported_files(tree):
        if list(path.relative_to(tree).parts) > last:
            return
        path.unlink()
        with contextlib.suppress(OSError):  # not empty yet
            path.parent.rmdir()


def _directory_file(build, part):
    return build / WORK / f'{DIRECTORY_PREFIX}{part:04d}'


def _restore(build, state):
    """Bring the zip back to its state after the last committed part, whatever a killed step left in it."""
    target = build / ZIP_NAME
    if not state['part']:
        target.unlink(missing_ok=True)
        return
    directory = _directory_file(build, state['part'])
    with target.open('r+b') as zipped:
        if zipped.seek(0, os.SEEK_END) < state['offset']:
            msg = 'tenant export: the zip is shorter than its committed parts'
            raise ValueError(msg)
        zipped.truncate(state['offset'])
        zipped.seek(state['offset'])
        zipped.write(directory.read_bytes())
    for path in directory.parent.glob(f'{DIRECTORY_PREFIX}*'):
        if path != directory:
            path.unlink()


def _keep_directory(build, state):
    """Keep the end of the zip from ``offset`` on, and sync everything the caller's commit will rely on."""
    target, directory = build / ZIP_NAME, _directory_file(build, state['part'])
    with target.open('rb') as zipped:
        zipped.seek(state['offset'])
        directory.write_bytes(zipped.read())
    for path in (target, directory, directory.parent, build):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _append(archive, tree, path):
    # ``from_file`` states the size up front: the zip writer chooses zip64 for an entry from it.
    info = zipfile.ZipInfo.from_file(path, path.relative_to(tree).as_posix())
    info.compress_type = zipfile.ZIP_STORED if path.suffix.lower() in STORED_SUFFIXES else zipfile.ZIP_DEFLATED
    info.external_attr = FILE_MODE << 16
    with path.open('rb') as source, archive.open(info, 'w') as target:
        shutil.copyfileobj(source, target, CHUNK)
