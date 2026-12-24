# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Durable files of a restore command: a new file that is written whole or not at all, and the replacement of a record."""
from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


def write_new_file(path: Path, data: bytes, mode: int) -> None:
    """Create ``path`` exclusively with ``data`` and ``mode``, durably; a failure after the create removes it again."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(mode)
        parent = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def replace_record(path: Path, payload: Mapping[str, object]) -> None:
    temporary = path.with_name(f'.{path.name}.tmp')
    temporary.unlink(missing_ok=True)
    write_new_file(temporary, (json.dumps(payload, indent=2, sort_keys=True) + '\n').encode(), 0o644)
    os.replace(temporary, path)
