"""Validated local IVR snapshots, immutable tenant media, and call-bound continuations."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import io
import math
import os
import re
import tempfile
import threading
import wave
import weakref
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from pbx_agent.destinations import E164_PATTERN, TARGET_PATTERNS
from pbx_agent.signing import CALL_ID, TENANT_ID

MAX_IVR_BODY_BYTES = 16 * 1024 * 1024
# Five menus take at most 5 * 3 * (120-second prompt + 30-second timeout).
MEDIA_GRACE_SECONDS = 3600
CONTINUATION_SECONDS = 3600
MAX_MENU_DEPTH = 5
IVR_CHOICE = "liwan_ivr_choice"
DIGEST = re.compile(r"[a-f0-9]{64}\.wav")
SNAPSHOT = re.compile(r"snapshot-[a-f0-9]{64}\.json")
MENU_KEY = r"^[a-zA-Z0-9_-]{1,48}$"


class IvrDestination(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    type: Literal["extension", "queue", "hangup", "menu"]
    target: str | None

    @model_validator(mode="after")
    def valid_target(self):
        if self.type == "hangup":
            if self.target is not None:
                raise ValueError("hangup has no target")
        elif self.type == "menu":
            if self.target is None or not re.fullmatch(MENU_KEY, self.target):
                raise ValueError("invalid menu key")
        elif self.target is None or not TARGET_PATTERNS[self.type].fullmatch(self.target):
            raise ValueError("invalid destination")
        return self


class IvrOption(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    digit: str = Field(pattern=r"^[0-9]$")
    destination: IvrDestination

    @model_validator(mode="after")
    def routed_option(self):
        if self.destination.type == "hangup":
            raise ValueError("options must target a queue, extension or menu")
        return self


class IvrMenu(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    prompt_id: StrictInt = Field(gt=0)
    timeout_seconds: StrictInt = Field(ge=2, le=30)
    attempts: StrictInt = Field(ge=1, le=3)
    options: tuple[IvrOption, ...] = Field(min_length=1, max_length=10)
    fallback: IvrDestination

    @model_validator(mode="after")
    def unique_digits(self):
        if self.fallback.type == "menu":
            raise ValueError("fallback cannot target a menu")
        if len({option.digit for option in self.options}) != len(self.options):
            raise ValueError("duplicate digit")
        return self


class IvrBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    line_id: StrictInt = Field(gt=0)
    did: str = Field(pattern=E164_PATTERN)
    menu_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")


class IvrPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: StrictInt = Field(gt=0)
    content_base64: str = Field(max_length=2_600_000)

    @model_validator(mode="after")
    def normalized_wav(self):
        data = self.audio()
        try:
            with wave.open(io.BytesIO(data), "rb") as audio:
                frames = audio.getnframes()
                if (audio.getcomptype() != "NONE" or audio.getnchannels() != 1 or audio.getsampwidth() != 2
                        or audio.getframerate() != 8000 or not 0 < frames <= 960000
                        or len(audio.readframes(frames + 1)) != frames * 2):
                    raise ValueError("prompt must be mono 8kHz 16bit PCM WAV up to 120 seconds")
        except (wave.Error, EOFError) as error:
            raise ValueError("invalid WAV") from error
        return self

    def audio(self) -> bytes:
        try:
            return base64.b64decode(self.content_base64, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError("invalid base64") from error

    @property
    def duration_ms(self) -> int:
        with wave.open(io.BytesIO(self.audio()), "rb") as audio:
            return math.ceil(audio.getnframes() / 8)

    @property
    def filename(self) -> str:
        return hashlib.sha256(self.audio()).hexdigest() + ".wav"


class IvrPromptRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: StrictInt = Field(gt=0)
    filename: str = Field(pattern=r"^[a-f0-9]{64}\.wav$")
    duration_ms: StrictInt = Field(gt=0, le=120000)


class IvrConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    database: str = Field(min_length=1, max_length=64)
    revision: StrictInt = Field(gt=0)
    menus: tuple[IvrMenu, ...] = Field(max_length=32)
    bindings: tuple[IvrBinding, ...] = Field(max_length=1000)
    closed_prompt_id: StrictInt | None = Field(gt=0)

    @model_validator(mode="after")
    def valid_references(self):
        keys = {menu.key for menu in self.menus}
        prompt_ids = {prompt.id for prompt in self.prompts}
        if len(keys) != len(self.menus) or len(prompt_ids) != len(self.prompts):
            raise ValueError("duplicate menu or prompt")
        if len({binding.did for binding in self.bindings}) != len(self.bindings):
            raise ValueError("duplicate DID binding")
        if any(binding.menu_key not in keys for binding in self.bindings):
            raise ValueError("unknown menu")
        menus = {menu.key: menu for menu in self.menus}
        heights = {}

        def depth(key, path):
            if key not in menus:
                raise ValueError("unknown submenu")
            if key in path:
                raise ValueError("menu cycle")
            if key in heights:
                return heights[key]
            height = 1
            for option in menus[key].options:
                if option.destination.type == "menu":
                    height = max(height, 1 + depth(option.destination.target, (*path, key)))
            if height > MAX_MENU_DEPTH:
                raise ValueError("at most five menu levels")
            heights[key] = height
            return height

        for key in menus:
            depth(key, ())
        referenced = {menu.prompt_id for menu in self.menus}
        if self.closed_prompt_id is not None:
            referenced.add(self.closed_prompt_id)
        if referenced != prompt_ids:
            raise ValueError("include exactly referenced prompts")
        return self


class IvrRequest(IvrConfig):
    prompts: tuple[IvrPrompt, ...] = Field(max_length=8)

    def snapshot(self, tenant_id: str, company_id: int):
        return IvrRow(tenant_id=tenant_id, company_id=company_id,
                      prompts=[IvrPromptRef(id=prompt.id, filename=prompt.filename, duration_ms=prompt.duration_ms) for prompt in self.prompts],
                      **self.model_dump(exclude={"prompts"}))


class IvrRow(IvrConfig):
    tenant_id: str = Field(pattern="^" + TENANT_ID.pattern + "$")
    company_id: StrictInt = Field(gt=0)
    prompts: tuple[IvrPromptRef, ...] = Field(max_length=8)

    def destinations(self):
        for menu in self.menus:
            yield menu.fallback
            for option in menu.options:
                if option.destination.type != "menu":
                    yield option.destination


class IvrRevisionConflict(ValueError):
    """A repeated activation revision carries different routing or media."""


class IvrTenantPurged(ValueError):
    """A lifecycle tombstone prevents publishing or recreating tenant media."""


_MEDIA_LOCKS = weakref.WeakValueDictionary()
_MEDIA_LOCK_GUARD = threading.Lock()


class PromptMedia:
    """Disk materialization of the signed snapshot: immutable digest names, isolated by tenant.

    Publication stages every file before committing the DB revision. Retired files live for one hour after their last
    active sweep; calls never switch media midway through an activation. Failed publications become sweepable orphans.
    """

    def __init__(self, root: Path):
        self.root = root

    def lock(self, tenant_id: str):
        key = str(self.tenant_dir(tenant_id))
        with _MEDIA_LOCK_GUARD:
            lock = _MEDIA_LOCKS.get(key)
            if lock is None:
                lock = _MEDIA_LOCKS[key] = threading.RLock()
            return lock

    def publish(self, store, row: IvrRow, *, prompts: tuple[IvrPrompt, ...], is_purged):
        with self.lock(row.tenant_id):
            if is_purged(row.tenant_id):
                raise IvrTenantPurged("tenant was purged")
            self.stage(row, prompts=prompts)
            if is_purged(row.tenant_id):
                raise IvrTenantPurged("tenant was purged")
            return store.upsert_ivr(row)

    def tenant_dir(self, tenant_id: str) -> Path:
        if not TENANT_ID.fullmatch(tenant_id):
            raise ValueError("invalid tenant")
        root = self.root.resolve()
        directory = root / tenant_id
        if self.root.is_symlink() or directory.is_symlink() or directory.resolve() != directory:
            raise ValueError("unsafe media directory")
        return directory

    def path(self, row: IvrRow, prompt_id: int) -> Path | None:
        prompt = next((prompt for prompt in row.prompts if prompt.id == prompt_id), None)
        if prompt is None:
            return None
        candidate = self.tenant_dir(row.tenant_id) / prompt.filename
        if candidate.is_symlink() or not candidate.is_file():
            return None
        return candidate

    def stage(self, row: IvrRow, *, prompts: tuple[IvrPrompt, ...]) -> None:
        self.stage_tenant(row.tenant_id, prompts=prompts)
        data = row.model_dump_json().encode()
        self._write(self.tenant_dir(row.tenant_id) / self.snapshot_name(row), data)

    @staticmethod
    def snapshot_name(row: IvrRow) -> str:
        return "snapshot-" + hashlib.sha256(row.model_dump_json().encode()).hexdigest() + ".json"

    def retain(self, row: IvrRow, *, now: float, is_purged=lambda _: False) -> str | None:
        """Pin an existing activation for a new call; never recreate a purged directory."""
        with self.lock(row.tenant_id):
            name = self.snapshot_name(row)
            path = self.tenant_dir(row.tenant_id) / name
            if is_purged(row.tenant_id) or path.is_symlink() or not path.parent.is_dir():
                return None
            if not path.is_file():
                # Existing cells already hold validated DB routing and immutable WAVs. Upgrade only within the
                # existing tenant directory, under the same lock as purge, after verifying every prompt digest.
                for prompt in row.prompts:
                    audio = self.path(row, prompt.id)
                    if audio is None or hashlib.sha256(audio.read_bytes()).hexdigest() + ".wav" != prompt.filename:
                        return None
                if is_purged(row.tenant_id):
                    return None
                self._write(path, row.model_dump_json().encode())
            os.utime(path, (now, now))
            return name

    def restore(self, tenant_id: str, name: str, *, now: float) -> IvrRow | None:
        if not SNAPSHOT.fullmatch(name):
            return None
        with self.lock(tenant_id):
            path = self.tenant_dir(tenant_id) / name
            if path.is_symlink() or not path.is_file() or path.stat().st_mtime < now - CONTINUATION_SECONDS:
                return None
            data = path.read_bytes()
            if len(data) > 256 * 1024 or "snapshot-" + hashlib.sha256(data).hexdigest() + ".json" != name:
                return None
            try:
                row = IvrRow.model_validate_json(data)
            except ValueError:
                return None
            return row if row.tenant_id == tenant_id else None

    @staticmethod
    def _write(destination: Path, data: bytes) -> None:
        if destination.is_symlink():
            raise ValueError("unsafe media file")
        if destination.is_file() and destination.read_bytes() == data:
            os.utime(destination, None)
            return
        descriptor, name = tempfile.mkstemp(prefix=".stage-", dir=destination.parent)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.chmod(name, 0o640)
            os.replace(name, destination)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def stage_tenant(self, tenant_id: str, *, prompts: tuple[IvrPrompt, ...]) -> None:
        """Stage validated immutable prompts for an owning tenant configuration."""
        directory = self.tenant_dir(tenant_id)
        directory.mkdir(parents=True, mode=0o750, exist_ok=True)
        for prompt in prompts:
            self._write(directory / prompt.filename, prompt.audio())

    def sweep(self, store, tenant_id: str, *, now: float) -> None:
        with self.lock(tenant_id):
            # Strict DB read: failure must not collect a current snapshot's media.
            rows = store.list_ivr(tenant_id)
            current = {prompt.filename for row in rows for prompt in row.prompts}
            current.update(self.snapshot_name(row) for row in rows)
            directory = self.tenant_dir(tenant_id)
            if not directory.is_dir():
                return
            retained = set()
            for path in directory.iterdir():
                if SNAPSHOT.fullmatch(path.name):
                    row = self.restore(tenant_id, path.name, now=now)
                    if row is not None:
                        retained.update(prompt.filename for prompt in row.prompts)
            for path in directory.iterdir():
                if path.is_symlink() or not path.is_file():
                    continue
                if path.name in current:
                    os.utime(path, (now, now))
                elif path.name not in retained and (DIGEST.fullmatch(path.name) or SNAPSHOT.fullmatch(path.name)
                                                   or path.name.startswith(".stage-")) and path.stat().st_mtime < now - MEDIA_GRACE_SECONDS:
                    path.unlink()

    def purge(self, tenant_id: str) -> int:
        with self.lock(tenant_id):
            directory = self.tenant_dir(tenant_id)
            if not directory.is_dir():
                return 0
            deleted = 0
            for path in directory.iterdir():
                if path.is_file() or path.is_symlink():
                    path.unlink()
                    deleted += 1
            directory.rmdir()
            return deleted


class IvrContinuation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    call: str
    tenant: str
    company: StrictInt = Field(gt=0)
    line: StrictInt = Field(gt=0)
    revision: StrictInt = Field(gt=0)
    snapshot: str = Field(pattern=r"^snapshot-[a-f0-9]{64}\.json$")
    menu: str = Field(pattern=MENU_KEY)
    depth: StrictInt = Field(ge=1, le=MAX_MENU_DEPTH)
    exp: StrictInt


def continuation_token(tenant, *, call_id: str, company_id: int, line_id: int, menu: IvrMenu, revision: int,
                       snapshot: str, now: float, depth: int = 1, expires: int | None = None) -> str | None:
    if not CALL_ID.fullmatch(call_id):
        return None
    continuation = IvrContinuation(call=call_id, tenant=tenant.tenant_id, company=company_id, line=line_id,
                                   menu=menu.key, revision=revision, snapshot=snapshot, depth=depth,
                                   exp=expires if expires is not None else int(now) + CONTINUATION_SECONDS)
    body = continuation.model_dump_json().encode()
    encoded = base64.urlsafe_b64encode(body).decode().rstrip("=")
    signature = hmac.new(tenant.reverse_key, b"ivr\n" + encoded.encode(), hashlib.sha256).hexdigest()
    return encoded + "." + signature


def verify_continuation(tenant, token: str, *, call_id: str, now: float) -> dict | None:
    if len(token) > 1024 or not CALL_ID.fullmatch(call_id):
        return None
    encoded, _, signature = token.partition(".")
    expected = hmac.new(tenant.reverse_key, b"ivr\n" + encoded.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        body = IvrContinuation.model_validate_json(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))).model_dump()
        if (body["call"] != call_id or body["tenant"] != tenant.tenant_id or body["exp"] <= now
                or body["exp"] > now + CONTINUATION_SECONDS):
            return None
        return body
    except (ValueError, KeyError, TypeError, binascii.Error):
        return None
