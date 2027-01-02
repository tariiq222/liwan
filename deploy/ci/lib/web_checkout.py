"""Materialize the pinned staging web source in a fresh GitHub-hosted runner only.

No network, remote writes or release authorization. The original main
checkout supplies the trusted verifier; the detached synthetic commit contains
only accepted release bytes plus the complete approved presentation change.
The exact --test-copy, --test-cards and --test-browser options select distinct
reviewed test corrections. They never change the canonical source or publisher receipt.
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
from typing import Mapping, NamedTuple

from deploy.ci.lib.web_candidate import HEX40, MAX_ENTRIES, SOURCE_KEYS, _Git, compose_candidate, validate_source


RELEASE = "refs/tags/release/19.0.1.0.30"
PIN = Path(__file__).resolve().parents[1] / "staging-web-source.json"
_DISABLED_SPARSE_CONFIG = (b"[core]\n\tsparseCheckout = false\n\tsparseCheckoutCone = false\n"
                          b"[index]\n\tsparse = false\n")
CONTEXT = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
           "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
           "RUNNER_ENVIRONMENT": "github-hosted"}

# This policy is deliberately independent of caller inputs and the publisher's
# source receipt. HR's reviewed postimage includes unrelated tests absent on 30;
# apply the complete reviewed diff, never transplant that main file.
TEST_SOURCE = ("1d17cac4b4399b68f25dae38515a38fae9d3bd74",
               "2d4d9889d9711343e746e9479dce923b9ff098fb",
               "1a21e7c1419bf429fcaadb0e7719c129fd4dad3b")
TEST_CORRECTION = "ffd422c0248b1cd8c7ae3feaa3c8c50797bd02d2"
TEST_PARENT = "0ded664a05a5f6861c3155bbaafb562d57f76ad2"
TEST_PATCH_SHA256 = "5f2118d9b41a8b7c24dcab82b5bc7d5a37f05073d6f9997a49a78b83420ae290"
TEST_TREE = "bd298cf321a39a8a921640198b06b3e4fdabf71e"
# path, reviewed preimage, reviewed postimage, 30 preimage, test-copy postimage
TEST_BLOBS = (
    ("apps/web/e2e/tasmim6-6c-calendar.spec.ts",
     "a6d300c467158a4a82c7d48bfab76f64ceefe4e7", "bbeb14c583474d174c2ca2657ce438b317848142",
     "a6d300c467158a4a82c7d48bfab76f64ceefe4e7", "bbeb14c583474d174c2ca2657ce438b317848142"),
    ("odoo-addons/liwan_finance/tests/test_finance_closing.py",
     "574829056f9d3b53af2e624f7e62cc14ecacecb7", "e4d0d80b6c56a5648a8f39c807751fb330e24353",
     "574829056f9d3b53af2e624f7e62cc14ecacecb7", "e4d0d80b6c56a5648a8f39c807751fb330e24353"),
    ("odoo-addons/liwan_hr/tests/test_payroll_eos.py",
     "496709e01ccdb4acd45ce5246e913b9534a015b9", "e62755755146e0cbb30d1d39a9455e10cf4a9d8d",
     "a37853aab4d5c053dcdfca52ac59b77e9df1caf7", "8a3e4ca478e14de653a88113654d399e9f93138f"),
)

# A separate test policy: the complete card-readiness correction from #1538.
# It applies to the original candidate, never on top of the date test copy.
CARDS_CORRECTION = "95905196b20055c53157d2971e5e0c15fbf30923"
CARDS_PARENT = "c34755491fca40fadc27589a4c86fd29a19ff084"
CARDS_PATCH_SHA256 = "58f405ee44eb42ab8f7b11078ee347c862d01e44dbdef026aba08dc640119f87"
CARDS_TREE = "c13c80eb5851b4671bc0a8576bce7f972bc3684b"
CARDS_BLOBS = (
    ("apps/web/app/composables/__tests__/useAppCards.test.ts",
     "b3c737d256b7127084bfd11cb36306070409af31", "99eddb74a41556d03c1537b44c5b927019d3d5c5",
     "b3c737d256b7127084bfd11cb36306070409af31", "99eddb74a41556d03c1537b44c5b927019d3d5c5"),
)

# Browser tests require the verified date tree followed by complete #1624.
# The final checkout has one synthetic commit directly on the canonical source.
BROWSER_CORRECTION = "d6d67e44aff521c7e579f81d65f22c937e0cf98c"
BROWSER_PARENT = "9c31e2df5b81c26fa34131d763a391cc10257712"
BROWSER_PATCH_SHA256 = "6464fb6c177d6bc5511f59d7ef6cece0eeb61ff273d6822bb70337c9a9ac3951"
BROWSER_TREE = "1b575084a213caae20193c99729231d3f2f2299a"
BROWSER_BLOBS = (
    ("apps/web/e2e/finance-cheques-mocked.spec.ts",
     "27dfb97ef156a8faefb972d55ee121582377b911", "1464a86e91190cb42a4a7a6e61dc84dd9f379d08",
     "27dfb97ef156a8faefb972d55ee121582377b911", "1464a86e91190cb42a4a7a6e61dc84dd9f379d08"),
)


class _TestPolicy(NamedTuple):
    correction: str
    parent: str
    patch_sha256: str
    tree: str
    blobs: tuple
    message: str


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
    # actions/checkout can leave this inert file after disabling sparse checkout
    # and removing extensions.worktreeConfig. Admit only its exact known bytes.
    sparse_config = directory / "config.worktree"
    if os.path.lexists(sparse_config):
        metadata = sparse_config.lstat()
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                or metadata.st_size != len(_DISABLED_SPARSE_CONFIG)
                or sparse_config.read_bytes() != _DISABLED_SPARSE_CONFIG):
            _fail("unsupported checkout metadata")
    for name in ("commondir", "worktrees", "shallow", "info/grafts", "info/attributes",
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


def _test_tree(git: _Git, index_git: _Git, root: Path, source: dict, entries: dict,
               main_entries: dict, policy: _TestPolicy) -> tuple[str, dict]:
    if tuple(source[key] for key in ("baseCommit", "changeCommit", "candidateTree")) != TEST_SOURCE:
        _fail("test copy requires the exact approved source")
    parents = git.read("rev-list", "--parents", "-n", "1", policy.correction, limit=124).split()
    if (len(parents) != 3 or parents[:2] != [policy.correction.encode(), policy.parent.encode()]
            or git.read("merge-base", policy.correction, source["mainCommit"], limit=41).strip()
            != policy.correction.encode()):
        _fail("test correction requires the reviewed main history")
    before = git.tree(policy.parent)
    after = git.tree(policy.correction)
    expected_entries = dict(entries)
    for path, reviewed_before, reviewed_after, candidate_before, test_after in policy.blobs:
        if (before.get(path) != ("100644", reviewed_before)
                or after.get(path) != ("100644", reviewed_after)
                or main_entries.get(path) != ("100644", reviewed_after)
                or entries.get(path) != ("100644", candidate_before)):
            _fail("test correction inputs differ from reviewed identities")
        expected_entries[path] = ("100644", test_after)
    correction = git.read("diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                          "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
                          policy.parent, policy.correction, "--", limit=64 * 1024)
    if hashlib.sha256(correction).hexdigest() != policy.patch_sha256:
        _fail("test correction differs from the complete reviewed diff")
    patch_path = root / "correction.patch"
    patch_path.write_bytes(correction)
    index_git.read("apply", "--cached", "--whitespace=nowarn", "--", str(patch_path))
    tree = index_git.read("write-tree", limit=41).strip().decode("ascii")
    if tree != policy.tree or git.tree(tree) != expected_entries:
        _fail("test copy differs from the pinned validation tree")
    return tree, expected_entries


def _checkout(repo: Path, *, expected: dict, environ: Mapping[str, str],
              test_policies: tuple[_TestPolicy, ...]) -> dict:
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
            result = {"source": source, "checkoutCommit": commit}
            if test_policies:
                for policy in test_policies:
                    tree, entries = _test_tree(git, index_git, root, source, entries, main_entries, policy)
                commit = index_git.read("commit-tree", tree, "-p", commit, "-m",
                                        test_policies[-1].message,
                                        limit=41).strip().decode("ascii")
                if not HEX40.fullmatch(commit):
                    _fail("invalid synthetic test commit")
                corrections = [{"correctionCommit": policy.correction, "parentCommit": policy.parent}
                               for policy in test_policies]
                provenance = corrections[0] if len(corrections) == 1 else {"corrections": corrections}
                result["testCopy"] = {**provenance, "tree": tree, "checkoutCommit": commit}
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
            return result
    except (OSError, UnicodeError, RuntimeError):
        _fail("invalid disposable source checkout")


def checkout_source(repo: Path, *, expected: dict, environ: Mapping[str, str]) -> dict:
    """Canonical build/publisher contract; never applies test corrections."""
    return _checkout(repo, expected=expected, environ=environ, test_policies=())


def _date_policy() -> _TestPolicy:
    return _TestPolicy(TEST_CORRECTION, TEST_PARENT, TEST_PATCH_SHA256, TEST_TREE, TEST_BLOBS,
                       "test(ci): materialize reviewed staging date corrections")


def checkout_test_copy(repo: Path, *, expected: dict, environ: Mapping[str, str]) -> dict:
    """Opted-in tests only, with the same disposable Actions admission boundary."""
    return _checkout(repo, expected=expected, environ=environ, test_policies=(_date_policy(),))


def checkout_test_cards(repo: Path, *, expected: dict, environ: Mapping[str, str]) -> dict:
    """Only the fixed card correction, retaining the canonical source identity."""
    policy = _TestPolicy(CARDS_CORRECTION, CARDS_PARENT, CARDS_PATCH_SHA256, CARDS_TREE, CARDS_BLOBS,
                         "test(ci): materialize reviewed staging card corrections")
    return _checkout(repo, expected=expected, environ=environ, test_policies=(policy,))


def checkout_test_browser(repo: Path, *, expected: dict, environ: Mapping[str, str]) -> dict:
    """One fixed browser policy, preserving separate provenance for both patches."""
    cheque = _TestPolicy(BROWSER_CORRECTION, BROWSER_PARENT, BROWSER_PATCH_SHA256,
                         BROWSER_TREE, BROWSER_BLOBS,
                         "test(ci): materialize reviewed staging browser corrections")
    return _checkout(repo, expected=expected, environ=environ, test_policies=(_date_policy(), cheque))


def main() -> int:
    try:
        materialize = {(): checkout_source, ("--test-copy",): checkout_test_copy,
                       ("--test-cards",): checkout_test_cards,
                       ("--test-browser",): checkout_test_browser}.get(tuple(sys.argv[1:]))
        if materialize is None:
            _fail("source checkout accepts only one exact test-copy, test-cards or test-browser option")
        result = materialize(Path.cwd(), expected=load_source(), environ=os.environ)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
