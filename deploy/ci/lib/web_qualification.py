"""Issue a short-lived isolated lab fixture, never a release or operational proof.

CLI: python3 -B -m deploy.ci.lib.web_qualification --root /private/temp/lab
The harness pins all filenames and the disposable key. Only canonical envelope
bytes are written to stdout, with no newline. No message selects inputs or keys.
"""
from __future__ import annotations

import argparse
import sys
import time

from deploy.release import proof
from deploy.release.web_admission import (PRIVATE_KEY, _run, qualification_key,
    qualification_root, read_lab_json, validate_qualification)


def issue_qualification(payload, *, private_key, observed, now_ms: int) -> bytes:
    """Sign only fully bound, currently valid, independently supplied lab evidence."""
    try:
        accepted = validate_qualification(payload, observed=observed, now_ms=now_ms)
        key = qualification_key(private_key, private=True)
        return proof.sign(accepted, key, run=_run)
    except (ValueError, TypeError, OSError, proof.ProofError):
        raise ValueError('web_qualification_invalid') from None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('web_qualification_arguments')


def main(argv=None):
    try:
        parser = _Parser(add_help=False, allow_abbrev=False)
        parser.add_argument('--root', required=True)
        argv = list(sys.argv[1:] if argv is None else argv)
        if len(argv) != 2 or argv[0] != '--root':
            raise ValueError('web_qualification_arguments')
        args = parser.parse_args(argv)
        root = qualification_root(args.root)
        payload = read_lab_json(root, 'qualification-payload.json')
        observed = read_lab_json(root, 'qualification-observed.json')
        signed = issue_qualification(payload, private_key=root / PRIVATE_KEY,
                                     observed=observed, now_ms=time.time_ns() // 1_000_000)
        sys.stdout.buffer.write(signed)
        return 0
    except (ValueError, TypeError, OSError):
        sys.stderr.write('web_qualification_refused\n')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
