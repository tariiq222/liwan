# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Packs a finished export tree into the one zip file that is downloaded, in resumable steps.

Planning steps count the files and the parts first. Then a step appends one part, at most ``STEP_BYTES`` of source, to the
zip, and the raw central directory records of that part to a file of its own. The last step copies that file behind the
entries and closes the zip, so no step reads or holds what the earlier ones packed. The state dict (``new_state``), which
the caller commits after each step, holds the committed length of both files and the last packed file: a step first cuts
both files back to it, so a step that was killed anywhere is simply repeated. The packed sources are deleted (``delete_packed``) after the commit of their part, never before, and each step
syncs what the commit relies on.

Layout of a build directory: ``export.zip`` and ``work/`` (``tree/`` with the sources, ``directory`` with the records).
``work/`` goes when the export is published.
"""
import contextlib
import os
import shutil
import struct
import zipfile

from .tenant_export_archive import FILES, exported_files

ZIP_NAME = 'export.zip'
WORK = 'work'
TREE = f'{WORK}/tree'
DIRECTORY = f'{WORK}/directory'
# One part ends at whichever limit comes first, so neither big files nor many small ones outlast a cron run. A file is
# never split: one larger than the limit is a part of its own (the build step before this one holds each file in memory).
STEP_BYTES = 256 << 20
STEP_FILES = 20_000
# Files counted by one planning step: with a directory per record that is about 10 s of processor time.
PLAN_FILES = 100_000
CHUNK = 1 << 20
FILE_MODE = 0o644
# Already compressed (a spreadsheet is a zip) or incompressible content is stored, so no CPU is spent on it.
STORED_SUFFIXES = frozenset({'.xlsx', '.zip', '.png', '.jpg', '.jpeg', '.pdf', '.docx'})
# The records that end a zip (APPNOTE.TXT 4.3.14 to 4.3.16); the zip64 pair is needed above the limits of the plain one.
END = struct.Struct('<4s4H2LH')
END64 = struct.Struct('<4sQ2H2L4Q')
END64_LOCATOR = struct.Struct('<4sLQL')
ZIP64_VERSION = 45
MAX_COUNT = 0xFFFF
MAX_OFFSET = 0xFFFFFFFF


def _parts(files):
    """The ``(path, size)`` pairs of ``files`` cut into parts, each a list of such pairs."""
    part, total = [], 0
    for path, size in files:
        if part and (total + size > STEP_BYTES or len(part) >= STEP_FILES):
            yield part
            part, total = [], 0
        part.append((path, size))
        total += size
    if part:
        yield part


def new_state():
    """The state before the first step: nothing planned (``run_plan_step``) and nothing packed (``run_step``) yet."""
    return {
        'planned': False, 'files': 0, 'bytes': 0, 'steps': 0, 'copied_files': 0, 'copied_bytes': 0,
        'part': 0, 'packed_files': 0, 'packed_bytes': 0, 'offset': 0, 'directory': 0, 'cursor': '',
    }


def run_plan_step(build, state):
    """Count the next files and the parts they make, update ``state`` and return True while files may remain.

    A step ends with a part, so the parts it counts are the ones ``run_step`` packs.
    """
    tree = build / TREE
    copied = f'{tree}/{FILES}/'
    counted = 0
    for part in _parts(exported_files(tree, state['cursor'])):
        copied_sizes = [size for path, size in part if str(path).startswith(copied)]
        state['steps'] += 1
        state['files'] += len(part)
        state['bytes'] += sum(size for _path, size in part)
        state['copied_files'] += len(copied_sizes)
        state['copied_bytes'] += sum(copied_sizes)
        state['cursor'] = part[-1][0].relative_to(tree).as_posix()
        counted += len(part)
        if counted >= PLAN_FILES:
            return True
    state.update(planned=True, cursor='')
    return False


def needed_bytes(state):
    """The free disk the next step needs, once the sources of the committed parts are deleted."""
    return min(STEP_BYTES, state['bytes'] - state['packed_bytes']) + state['directory']


def delete_packed(build, state):
    """Delete the sources of the committed parts: those up to ``cursor``, the last packed file."""
    tree = build / TREE
    for path, _size in exported_files(tree):
        if path.relative_to(tree).as_posix() > state['cursor']:
            return
        path.unlink()
        with contextlib.suppress(OSError):  # not empty yet
            path.parent.rmdir()


def run_step(build, state):
    """Append the next part, update ``state`` and return True while parts remain.

    The sources of the committed parts must be deleted already. The last step raises unless as many files and bytes were
    packed as were planned and no file is left over.
    """
    tree = build / TREE
    part = next(_parts(exported_files(tree)), None)
    if not part:
        msg = f'tenant export: no file is left to pack after part {state["part"]} of {state["steps"]}'
        raise ValueError(msg)
    with _cut_back(build / ZIP_NAME, state['offset']) as zipped, _cut_back(build / DIRECTORY, state['directory']) as directory:
        _append_part(zipped, directory, tree, part, state)
        more = state['part'] < state['steps']
        if not more:
            _close_zip(zipped, directory, tree, state)
        for stream in (zipped, directory):
            stream.flush()
            os.fsync(stream.fileno())
    for path in (build / WORK, build):
        _sync_names(path)
    return more


def delete_work(build):
    """Delete all but the zip, once the published export is committed."""
    shutil.rmtree(build / WORK, ignore_errors=True)


def _cut_back(path, size):
    """Open ``path`` at ``size``, its committed length, without what a killed step wrote after it."""
    stream = path.open('r+b' if size else 'w+b')
    if stream.seek(0, os.SEEK_END) < size:
        stream.close()
        msg = f'tenant export: {path.name} is shorter than its committed parts'
        raise ValueError(msg)
    stream.truncate(size)
    stream.seek(size)
    return stream


def _append_part(zipped, directory, tree, part, state):
    """Write the entries of ``part`` to the zip and their directory records to ``directory``."""
    with zipfile.ZipFile(zipped, 'w', allowZip64=True) as archive:
        for path, _size in part:
            _append(archive, tree, path)
    # Closed, the writer has put the records of this part and an end record after the entries: the records move to their own
    # file, and the next part starts where they were.
    offset = archive.start_dir
    zipped.seek(-END.size, os.SEEK_END)
    records_size = END.unpack(zipped.read(END.size))[5]
    zipped.seek(offset)
    directory.write(zipped.read(records_size))
    zipped.truncate(offset)
    added = archive.infolist()
    state.update(
        part=state['part'] + 1, offset=offset, directory=directory.tell(), cursor=part[-1][0].relative_to(tree).as_posix(),
        packed_files=state['packed_files'] + len(added),
        packed_bytes=state['packed_bytes'] + sum(info.file_size for info in added),
    )


def _close_zip(zipped, directory, tree, state):
    """Copy the directory records of every part behind the entries and write the records that end a zip."""
    # A file added after the planning can take the place of a planned one of the same size: the totals agree, but the last
    # planned file is left over.
    left_over = next(exported_files(tree, state['cursor']), None)
    if left_over or (state['packed_files'], state['packed_bytes']) != (state['files'], state['bytes']):
        msg = f'tenant export: the zip holds other files than planned: {state}'
        raise ValueError(msg)
    count, offset, size = state['files'], state['offset'], state['directory']
    directory.seek(0)
    zipped.seek(offset)
    shutil.copyfileobj(directory, zipped, CHUNK)
    if count > MAX_COUNT or max(offset, size) > MAX_OFFSET:
        # The size field counts what follows it: the record without its signature and that field, 12 bytes.
        zipped.write(END64.pack(
            b'PK\x06\x06', END64.size - 12, ZIP64_VERSION, ZIP64_VERSION, 0, 0, count, count, size, offset,
        ))
        zipped.write(END64_LOCATOR.pack(b'PK\x06\x07', 0, offset + size, 1))
    count, size, offset = min(count, MAX_COUNT), min(size, MAX_OFFSET), min(offset, MAX_OFFSET)
    zipped.write(END.pack(b'PK\x05\x06', 0, 0, count, count, size, offset, 0))


def _sync_names(path):
    """Sync a directory, so the files created in it survive a power cut."""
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
