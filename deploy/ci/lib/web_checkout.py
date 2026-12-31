"""Materialize the pinned staging web source in a fresh GitHub-hosted runner only.

No arguments, network, remote writes or release authorization. The original main
checkout supplies the trusted verifier; the detached synthetic commit contains
only accepted release bytes plus the complete approved presentation change.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from typing import Mapping

from deploy.ci.lib.web_candidate import HEX40, MAX_ENTRIES, SOURCE_KEYS, _Git, compose_candidate, validate_source


RELEASE = "refs/tags/release/19.0.1.0.30"
PIN = Path(__file__).resolve().parents[1] / "staging-web-source.json"
CONTEXT = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
           "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
           "RUNNER_ENVIRONMENT": "github-hosted"}


def _fail(reason: str):
    raise ValueError(reason)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail("duplicate source receipt key")
        result[key] = value
    return result


def _receipt(value: object, main: str) -> dict:
    if not isinstance(value, dict) or set(value) != SOURCE_KEYS - {"mainCommit"}:
        _fail("invalid pinned source receipt")
    return validate_source({**value, "mainCommit": main})


def load_source() -> dict:
    """Read the sole immutable source receipt; main is supplied by Actions."""
    try:
        if PIN.is_symlink() or PIN.stat().st_size > 16 * 1024:
            _fail("invalid pinned source file")
        value = json.loads(PIN.read_text(encoding="utf-8"), object_pairs_hook=_pairs)
        _receipt(value, "0" * 40)
        return value
    except (OSError, UnicodeError, RecursionError, json.JSONDecodeError):
        _fail("invalid pinned source file")


def _regular(path: Path):
    if not stat.S_ISREG(path.lstat().st_mode):
        _fail("unsupported checkout metadata")


def _config(git: _Git, directory: Path):
    config = directory / "config"
    _regular(config)
    if config.stat().st_size > 64 * 1024:
        _fail("unsupported checkout config")
    # Parse this file alone, without following includes or exposing values. Reject
    # every executable/redirecting option before using repository-context Git.
    try:
        result = subprocess.run(["git", "config", "--file", str(config), "--no-includes", "--null", "--list"],
                                env=git.env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        _fail("unsupported checkout config")
    allowed = {"core.repositoryformatversion": {"0"}, "core.filemode": {"true", "false"},
               "core.bare": {"false"}, "core.logallrefupdates": {"true"}, "gc.auto": {"0"},
               "core.ignorecase": {"true", "false"}, "core.precomposeunicode": {"true", "false"},
               "core.symlinks": {"true", "false"}, "core.autocrlf": {"false"},
               "remote.origin.url": {"https://github.com/tariiq222/liwan", "https://github.com/tariiq222/liwan.git"},
               "remote.origin.fetch": {"+refs/heads/*:refs/remotes/origin/*"},
               "branch.main.remote": {"origin"}, "branch.main.merge": {"refs/heads/main"}}
    try:
        for item in result.stdout.split(b"\0")[:-1]:
            key, value = item.decode("utf-8").split("\n", 1)
            if key not in {"user.name", "user.email"} and (key not in allowed or value not in allowed[key]):
                _fail("unsupported checkout config")
    except (UnicodeError, ValueError):
        _fail("unsupported checkout config")


def _context(repo: Path, environ: Mapping[str, str]) -> tuple[_Git, str]:
    if any(environ.get(key) != value for key, value in CONTEXT.items()):
        _fail("checkout requires trusted GitHub-hosted main dispatch")
    main = environ.get("GITHUB_SHA", "")
    workspace = environ.get("GITHUB_WORKSPACE", "")
    if not HEX40.fullmatch(main) or not workspace:
        _fail("invalid Actions source context")
    if (not isinstance(repo, Path) or not repo.is_absolute() or str(repo) != workspace
            or repo.resolve(strict=True) != repo):
        _fail("checkout requires canonical Actions workspace")
    directory = repo / ".git"
    if not directory.is_dir() or directory.is_symlink() or directory.resolve(strict=True) != directory:
        _fail("checkout must be a non-linked disposable repository")
    git = _Git(repo)
    git.env["GIT_ATTR_NOSYSTEM"] = "1"
    count = 0
    for root, folders, files in os.walk(directory, followlinks=False,
                                       onerror=lambda _: _fail("unreadable checkout metadata")):
        for name in folders + files:
            mode = (Path(root) / name).lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                _fail("linked or special checkout metadata is unsupported")
            count += 1
            if count > MAX_ENTRIES:
                _fail("checkout metadata exceeded limit")
    _config(git, directory)
    for name in ("commondir", "worktrees", "config.worktree", "shallow", "info/grafts", "info/attributes",
                 "info/sparse-checkout", "objects/info/alternates", "objects/info/http-alternates"):
        if os.path.lexists(directory / name):
            _fail("unsupported checkout metadata")
    for name in ("HEAD", "index"):
        _regular(directory / name)
    for name in ("objects", "refs"):
        path = directory / name
        if not path.is_dir() or path.resolve(strict=True) != path:
            _fail("unsupported checkout metadata")
    hooks = directory / "hooks"
    if hooks.exists():
        if hooks.resolve(strict=True) != hooks or not hooks.is_dir():
            _fail("unsupported checkout hooks")
        for hook in hooks.iterdir():
            if not hook.name.endswith(".sample") or not stat.S_ISREG(hook.lstat().st_mode):
                _fail("unsupported checkout hooks")
    for option, expected in (("--show-toplevel", repo), ("--absolute-git-dir", directory),
                             ("--git-common-dir", directory)):
        actual = Path(os.fsdecode(git.read("rev-parse", option, limit=4096).strip()))
        if (actual if actual.is_absolute() else repo / actual).resolve(strict=True) != expected:
            _fail("mismatched Git checkout context")
    if (git.read("rev-parse", "--verify", "HEAD", limit=41).strip().decode("ascii") != main
            or git.read("rev-parse", "--abbrev-ref", "HEAD", limit=100).strip() not in {b"main", b"HEAD"}):
        _fail("checkout must start at Actions main commit")
    return git, main


def _clean(git: _Git):
    if git.read("status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching"):
        _fail("checkout must contain no changed, untracked or ignored bytes")
    flags = git.read("ls-files", "-v", "-z").split(b"\0")[:-1]
    if any(not entry.startswith(b"H ") for entry in flags):
        _fail("unsupported checkout index flags")


def _bytes(git: _Git, entries: dict[str, tuple[str, str]]):
    # Git status alone can hide data behind index flags or ignored/empty folders.
    # Compare the actual regular files and directory inventory against the tree.
    directories = {"."}
    for path in entries:
        directories.update(str(parent) for parent in Path(path).parents)
        if Path(path).name == ".gitattributes":
            _fail("source attributes are unsupported")
    seen = set()
    for root, folders, files in os.walk(git.repo, followlinks=False):
        relative = Path(root).relative_to(git.repo)
        if relative == Path("."):
            folders.remove(".git")
        if str(relative) not in directories:
            _fail("unexpected checkout directory")
        for folder in folders:
            if (Path(root) / folder).is_symlink():
                _fail("unsupported checkout directory")
        for name in files:
            path = Path(root) / name
            key = str(path.relative_to(git.repo))
            if key not in entries:
                _fail("unexpected checkout file")
            metadata = path.lstat()
            mode, oid = entries[key]
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 32 * 1024 * 1024
                    or bool(metadata.st_mode & 0o111) != (mode == "100755")):
                _fail("unsupported checkout file")
            raw = path.read_bytes()
            if hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != oid:
                _fail("checkout bytes differ from pinned Git tree")
            seen.add(key)
    if seen != entries.keys():
        _fail("missing checkout file")


def checkout_source(repo: Path, *, expected: dict, environ: Mapping[str, str]) -> dict:
    """Verify everything before detaching HEAD; only the disposable runner changes."""
    try:
        git, main = _context(repo, environ)
        source = _receipt(expected, main)
        _clean(git)
        _bytes(git, git.tree(main))
        base = source["baseCommit"]
        change = source["changeCommit"]
        if git.read("rev-parse", "--verify", RELEASE + "^{commit}", limit=41).strip().decode("ascii") != base:
            _fail("accepted release base does not match source pin")
        if git.read("merge-base", base, change, limit=41).strip().decode("ascii") != base:
            _fail("accepted release is not an ancestor of approved change")
        changed_entries = git.tree(change)
        main_entries = git.tree(main)
        if any(main_entries.get(path) != changed_entries.get(path) for path in source["paths"]):
            _fail("selected source changed on current main")
        with tempfile.TemporaryDirectory(prefix="liwan-web-checkout-") as temporary:
            root = Path(temporary).resolve(strict=True)
            actual = compose_candidate(repo, base=base, change=change, main=main, output=root / "source.tar")
            if actual != source:
                _fail("recomposed source differs from immutable receipt")
            index_git = _Git(repo)
            index_git.env["GIT_INDEX_FILE"] = str(root / "index")
            index_git.read("read-tree", base)
            for path in source["paths"]:
                mode, oid = changed_entries[path]
                index_git.read("update-index", "--add", "--cacheinfo", mode, oid, path)
            tree = index_git.read("write-tree", limit=41).strip().decode("ascii")
            if tree != source["candidateTree"]:
                _fail("materialized tree differs from source receipt")
            index_git.env.update({"GIT_AUTHOR_NAME": "Liwan CI", "GIT_COMMITTER_NAME": "Liwan CI",
                                  "GIT_AUTHOR_EMAIL": "ci@liwan.invalid", "GIT_COMMITTER_EMAIL": "ci@liwan.invalid",
                                  "GIT_AUTHOR_DATE": "2026-12-31T00:00:00Z", "GIT_COMMITTER_DATE": "2026-12-31T00:00:00Z"})
            commit = index_git.read("commit-tree", tree, "-p", base, "-m",
                                    "chore(web): materialize approved staging presentation source", limit=41).strip().decode("ascii")
            if not HEX40.fullmatch(commit):
                _fail("invalid synthetic source commit")
            entries = git.tree(commit)
            if any(Path(path).name == ".gitattributes" for path in entries):
                _fail("source attributes are unsupported")
            _clean(git)
            _bytes(git, main_entries)
            # This is the sole worktree mutation. Never force/reset or clean away
            # existing files; all admission checks above must succeed first.
            git.read("checkout", "--detach", commit)
            if (git.read("rev-parse", "HEAD", limit=41).strip().decode("ascii") != commit
                    or git.read("rev-parse", "HEAD^{tree}", limit=41).strip().decode("ascii") != tree):
                _fail("checked-out source identity differs")
            _clean(git)
            _bytes(git, entries)
            return {"source": source, "checkoutCommit": commit}
    except (OSError, UnicodeError, RuntimeError):
        _fail("invalid disposable source checkout")


def main() -> int:
    try:
        if len(sys.argv) != 1:
            _fail("source checkout accepts no arguments")
        result = checkout_source(Path.cwd(), expected=load_source(), environ=os.environ)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
