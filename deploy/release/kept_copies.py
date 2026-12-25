"""The copies a release keeps: what each is known by, what a look into its store says, and the list of those that could not be settled.

A copy is known by its own number (the oid of a snapshot database, the inode of a filestore copy). Its store is known by a token the run
wrote into it before it made any copy (``databases.write_token_sql``, ``write_token_file``). A copy is dropped only when the number is
there and the store shows the token, and counts as gone only in a store that shows the token. Everything else is unknown and goes to
``<pool state>/unsettled-copies.json``, which every ``run`` and every hourly prune looks at again. ``release.py`` runs the SQL and tells
the owner once of each copy that entered the list.
"""
from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import stat
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from deploy.release import databases
from deploy.release.common import EXIT_REFUSED, ReleaseError, read_json, sync_mkdir, sync_path, unlink_synced, write_json, zoned_time
from deploy.release.source import COMMIT
from deploy.release.tenant_postgres import identifier

DATABASE, FILES = 'database', 'files'
OURS, OTHER, GONE, UNKNOWN, WAITING = 'ours', 'other', 'gone', 'unknown', 'waiting'
NOT_A_FOLDER = 0  # what a link or a file at the name of a filestore copy counts as: no recorded number is 0
ID_PREFIX = 12  # characters of the token, or of the commit, in the id of a copy
IDS_IN_ALERT = 20  # an id has up to 80 characters, and Telegram refuses a message above 4096
TOKEN_BYTES = 16
TOKEN = re.compile(r'[0-9a-f]{32}')


@dataclass(frozen=True)
class Copy:
    """One recorded copy. ``token`` is None only in a record of releases 22 to 27, which wrote none."""
    kind: str
    control: bool
    name: str
    path: str | None
    workspace: str
    identity: int
    token: str | None
    commit: str

    @property
    def id(self) -> str:
        return f'{self.name}@{(self.token or self.commit)[:ID_PREFIX]}'

    @property
    def place(self) -> tuple:
        """The name it stands at, for a comparison with the names a release needs."""
        return snapshot_place(self.workspace, self.control) if self.kind == DATABASE else files_place(self.path)

    def thing(self, number: int) -> tuple:
        """What has ``number`` at the name of this copy, as records name it."""
        return self.kind, self.control, self.name, number


@dataclass(frozen=True)
class Seen:
    """One look into the store of a copy: whether it shows the token, the number of what has the exact name, the names under which a
    workspace deletion left the folder with the recorded number, and whether a database with the recorded number has a name nothing
    knows: no workspace, no record and not one the product gives."""
    token: bool
    at_name: int | None
    deleting: tuple[str, ...] = ()
    renamed: bool = False


@dataclass(frozen=True)
class Left:
    """A copy that is not settled, its state, and whether it is ours, could not be removed and sits at the exact name."""
    copy: Copy
    state: str
    holds_name: bool = False


@dataclass(frozen=True)
class Entry:
    """``announced`` is when the owner was told; None, and no field in the file, until an alert was delivered."""
    copy: Copy
    since: str
    announced: str | None = None


class NotRemoved(Exception):
    """The copy is ours and its removal failed; the cause is the ``__cause__``."""

    def __init__(self, seen: Seen):
        super().__init__('not removed')
        self.seen = seen


def snapshot_place(database: str, control: bool) -> tuple:
    return DATABASE, control, databases.snapshot_name(database)


def files_place(path: str) -> tuple:
    """A data folder that moved and left a link is one place under both paths."""
    return FILES, False, str(Path(path).parent.resolve() / Path(path).name)


def recorded(record: dict, items: Iterable[dict]) -> list[Copy]:
    """Every copy a run or its grace record names, in the order it made them; ``items`` are its databases."""
    copies = []
    for item in items:
        snapshot = record.get('snapshots', {}).get(item['database'])
        if not snapshot:
            continue
        known = {'control': item['control'], 'workspace': item['database'], 'token': record.get('copiesToken'), 'commit': record['commit']}
        copies.append(Copy(DATABASE, name=databases.snapshot_name(item['database']), path=None, identity=snapshot['oid'], **known))
        if item['filestore']:
            path = item['filestore'] + databases.FILESTORE_SNAPSHOT_SUFFIX
            copies.append(Copy(FILES, name=Path(path).name, path=path, identity=snapshot['filestoreInode'], **known))
    return copies


def state(copy: Copy, seen: Seen, claimed: frozenset = frozenset()) -> str:
    """What a look says of ``copy``. ``claimed`` holds the things other records name: those are never this one's."""
    found = seen.at_name == copy.identity or bool(seen.deleting)
    if copy.thing(seen.at_name) in claimed or (found and copy.thing(copy.identity) in claimed):
        return WAITING
    if found and (copy.token is None or seen.token):
        return OURS
    if seen.at_name not in (None, copy.identity):
        return OTHER
    if seen.token and seen.at_name is None and not seen.renamed:
        return GONE
    return UNKNOWN


def why_unknown(copy: Copy, seen: Seen) -> str:
    if seen.at_name == copy.identity or seen.deleting:
        return 'it is there with the recorded number, but the place does not show the token of its release'
    if seen.renamed:
        return 'a database with the recorded number has another name, and nothing shows that it is something else'
    if copy.token is None:
        return 'it was not found, and the record of the release says nothing about the place it was in'
    return 'it was not found, and the place does not show the token of its release: another disk or database cluster, or none, is there'


# --- the store of the filestore copies ---------------------------------------------------------------------------
def write_token_file(folder_path: Path, token: str, keep: set[str]) -> None:
    """Make ``folder_path`` show ``token``, and take away every token that ``keep`` does not hold."""
    with databases.opened_folder(folder_path) as folder:
        mine = databases.COPIES_TOKEN_PREFIX + token
        handle = os.open(mine, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
        for name in os.listdir(folder):
            shown = name.removeprefix(databases.COPIES_TOKEN_PREFIX)
            # The Odoo user can make a folder of such a name, or be faster: neither may stop a release.
            if shown != name and TOKEN.fullmatch(shown) and shown not in keep | {token} and number_at(folder, name) == NOT_A_FOLDER:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=folder)
        os.fsync(folder)


def number_at(folder: int, name: str) -> int | None:
    try:
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return info.st_ino if stat.S_ISDIR(info.st_mode) else NOT_A_FOLDER


def shows_token(folder: int, token: str | None) -> bool:
    if token is None:
        return False
    try:
        return stat.S_ISREG(os.stat(databases.COPIES_TOKEN_PREFIX + token, dir_fd=folder, follow_symlinks=False).st_mode)
    except FileNotFoundError:
        return False


def look_in(folder: int, copy: Copy) -> Seen:
    deleting = tuple(name for name in databases.renamed_by_deletion(folder, copy.name) if number_at(folder, name) == copy.identity)
    return Seen(token=shows_token(folder, copy.token), at_name=number_at(folder, copy.name), deleting=deleting)


def look_at_files(copy: Copy) -> Seen:
    with databases.opened_folder(Path(copy.path).parent) as folder:
        return look_in(folder, copy)


def settle_files(copy: Copy, claimed: frozenset = frozenset()) -> tuple[str, Seen]:
    """Look, remove what is ours and look again, all through one open folder: a path that changes underneath cannot fake a result."""
    with databases.opened_folder(Path(copy.path).parent) as folder:
        seen = look_in(folder, copy)
        if state(copy, seen, claimed) != OURS:
            return state(copy, seen, claimed), seen
        try:
            for name in (*((copy.name,) if seen.at_name == copy.identity else ()), *seen.deleting):
                databases.remove_tree(Path(name), folder)
            os.fsync(folder)
            after = look_in(folder, copy)
            if after.at_name == copy.identity or after.deleting or after.token != seen.token:
                raise OSError(errno.EBUSY, 'it or its place changed while it was removed')
        except OSError as error:
            raise NotRemoved(seen) from error
        return (GONE if after.at_name is None else OTHER), after


# --- the list of what could not be settled -------------------------------------------------------------------------
def entry_payload(entry: Entry) -> dict:
    announced = {} if entry.announced is None else {'announced': entry.announced}
    return {'id': entry.copy.id, **asdict(entry.copy), 'since': entry.since, **announced}


def usable_entry(item: object) -> bool:
    """An entry as ``entry_payload`` writes it: root removes what it names, so nothing else may stand in it."""
    if not isinstance(item, dict) or item.keys() - {'announced'} != {'id', *Copy.__dataclass_fields__, 'since'}:
        return False
    try:
        workspace = identifier(item['workspace'])
    except ValueError:
        return False
    if item['kind'] == DATABASE:
        named = item['name'] == databases.snapshot_name(item['workspace']) and item['path'] is None
    else:
        named = (item['kind'] == FILES and item['control'] is False and item['name'] == item['workspace'] + databases.FILESTORE_SNAPSHOT_SUFFIX
                 and isinstance(item['path'], str) and Path(item['path']).is_absolute() and Path(item['path']).name == item['name'])
    return (bool(workspace) and named and isinstance(item['control'], bool) and type(item['identity']) is int and item['identity'] > 0
            and (item['token'] is None or (isinstance(item['token'], str) and bool(TOKEN.fullmatch(item['token']))))
            and isinstance(item['commit'], str) and bool(COMMIT.fullmatch(item['commit'])) and zoned_time(item['since'])
            and ('announced' not in item or zoned_time(item['announced']))
            and item['id'] == entry_of(item).copy.id)


def entry_of(item: dict) -> Entry:
    return Entry(Copy(**{field: item[field] for field in Copy.__dataclass_fields__}), item['since'], item.get('announced'))


def read_list(path: Path) -> list[Entry]:
    """The copies that are not settled. A damaged list is refused by the name of its file: nothing is dropped, moved or added on a guess."""
    try:
        record = read_json(path)
    except ValueError:
        record = 'it is not JSON'
    if record is None:
        return []
    if not (isinstance(record, dict) and record.keys() == {'items'} and isinstance(record['items'], list) and all(map(usable_entry, record['items']))):
        raise ReleaseError('unsettled_copies_invalid', EXIT_REFUSED,
                           f'{path} is not a usable list of unsettled copies, so nothing was dropped, moved or added '
                           '(deploy/release/README.md, "A damaged grace record")')
    return list(map(entry_of, record['items']))


def write_list(path: Path, entries: list[Entry]) -> None:
    if entries:
        write_json(path, {'items': list(map(entry_payload, entries))})
    else:
        unlink_synced(path)


def with_outcome(entries: list[Entry], copies: list[Copy], left: list[Copy], at: str) -> list[Entry]:
    """``entries`` after a look at ``copies`` of which ``left`` stayed; one that was listed before keeps its times."""
    listed = {entry.copy: entry for entry in entries}
    return [entry for entry in entries if entry.copy not in copies] + [listed.get(copy, Entry(copy, at)) for copy in left]


def alert_reason(entered: list[Entry]) -> str:
    """What the owner reads of the copies that entered the list: their number and the ids the list validated, never a path."""
    ids = ', '.join(entry.copy.id for entry in entered[:IDS_IN_ALERT])
    more = f' and {len(entered) - IDS_IN_ALERT} more' if len(entered) > IDS_IN_ALERT else ''
    return (f'{len(entered)} kept snapshot {"copy" if len(entered) == 1 else "copies"} could not be dropped or shown to be gone: {ids}{more}. '
            'The log and "release.py status" give the command that settles each')


def with_announced(entries: list[Entry], at: str) -> list[Entry]:
    return [entry if entry.announced else replace(entry, announced=at) for entry in entries]


def write_settled(folder: Path, record: dict, at: str) -> None:
    """The audit of one ``settle-copy``: a file of its own, synced, and never written over. A repeated command after a crash writes another."""
    sync_mkdir(folder)
    moment = datetime.fromisoformat(at).astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    again = len(list(folder.glob(f'{record["id"]}.{moment}*')))
    name = f'{record["id"]}.{moment}{f"-{again}" if again else ""}.json'
    handle = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(handle, 'w', encoding='utf-8') as file:
        file.write(json.dumps(record, indent=2, sort_keys=True) + '\n')
        file.flush()
        os.fsync(file.fileno())
    sync_path(folder)
