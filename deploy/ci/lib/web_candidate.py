"""Compose a presentation-only source tar from trusted, pinned Git commits.

This is source qualification, not release authorization. The caller must establish
the reviewed PR/main authority and test the exact resulting tree with the trusted
CI harness. No incoming executable tests, worktree files, filters or hooks run.
No objects, refs, index or worktree files are written to the source repository.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import selectors
import secrets
import subprocess
import tarfile
import time
import unicodedata


MAX_PATHS = 4
MAX_EDITS = 32
MAX_EDIT_BYTES = 8192
MAX_SELECTED_BYTES = 128 * 1024
MAX_BLOB_BYTES = 32 * 1024 * 1024
MAX_CONTEXT_BYTES = 512 * 1024 * 1024
MAX_ENTRIES = 100_000
MAX_HISTORY = 10_000
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
LOCALE_PATH = re.compile(r"apps/web/i18n/locales/(?:ar|en)/[a-z][A-Za-z0-9_-]*\.json\Z")
PAGE_PATH = re.compile(r"apps/web/app/pages/(?:[A-Za-z0-9_\[\]-]+/)*[A-Za-z0-9_\[\]-]+\.vue\Z")
SOURCE_KEYS = frozenset({"baseCommit", "baseTree", "changeCommit", "parentCommit", "mainCommit",
                         "candidateTree", "lockSha256", "paths", "archiveSha256"})
ALIGN = re.compile(r"(?<!\S)text-(?:start|end|center)(?!\S)")
NATIVE = frozenset("div span p h1 h2 h3 h4 h5 h6 section article main header footer aside nav ul ol li dl dt dd table thead tbody tfoot tr td th caption label button a strong em small blockquote figure figcaption form fieldset legend address output pre code".split())
VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())


def _fail(reason: str):
    raise ValueError(reason)


def _safe_path(path: object) -> bool:
    return (isinstance(path, str) and all(unicodedata.category(char)[0] != "C" for char in path)
            and 0 < len(path.encode("utf-8")) <= 1024
            and not path.startswith("/") and "\\" not in path
            and len(path.split("/")) <= 64
            and all(part not in {"", ".", ".."} and part.casefold() != ".git" for part in path.split("/")))


def _eligible(path: str) -> bool:
    return bool(LOCALE_PATH.fullmatch(path) or PAGE_PATH.fullmatch(path))


def validate_source(value: object) -> dict:
    """Validate the exact source receipt shape, without inferring review approval."""
    if not isinstance(value, dict) or set(value) != SOURCE_KEYS:
        _fail("invalid source receipt")
    for key in SOURCE_KEYS - {"paths", "lockSha256", "archiveSha256"}:
        if not isinstance(value[key], str) or not HEX40.fullmatch(value[key]):
            _fail("invalid source identity")
    for key in ("lockSha256", "archiveSha256"):
        if not isinstance(value[key], str) or not HEX64.fullmatch(value[key]):
            _fail("invalid source digest")
    paths = value["paths"]
    if (not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PATHS
            or any(not _safe_path(path) or not _eligible(path) for path in paths)
            or paths != sorted(set(paths))):
        _fail("invalid source paths")
    if (value["baseCommit"] == value["changeCommit"]
            or value["changeCommit"] == value["parentCommit"]
            or value["baseTree"] == value["candidateTree"]):
        _fail("invalid source relationship")
    return {**value, "paths": list(paths)}


class _Git:
    """Read-only Git with isolated config/environment and capped pipe output."""

    def __init__(self, repo: Path):
        if not isinstance(repo, Path) or not repo.is_dir():
            _fail("invalid source repository")
        self.repo = repo.resolve()
        self.env = {"PATH": os.defpath, "LC_ALL": "C", "LANG": "C", "HOME": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull,
                    "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}

    def command(self, *args: str) -> list[str]:
        return ["git", "--no-replace-objects", "-c", "core.hooksPath=" + os.devnull,
                   "-c", "core.fsmonitor=false", "-c", "protocol.allow=never", "-C", str(self.repo), *args]

    def read(self, *args: str, limit: int = 16 * 1024 * 1024) -> bytes:
        try:
            with subprocess.Popen(self.command(*args), env=self.env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    chunks = []
                    size = 0
                    deadline = time.monotonic() + 20
                    try:
                        while True:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0 or not selector.select(remaining):
                                _fail("source command timed out")
                            block = os.read(process.stdout.fileno(), 65536)
                            if not block:
                                break
                            size += len(block)
                            if size > limit:
                                _fail("source command exceeded limit")
                            chunks.append(block)
                        if process.wait(timeout=max(0.01, deadline - time.monotonic())) != 0:
                            _fail("source command failed")
                    finally:
                        if process.poll() is None:
                            process.kill()
                            process.wait()
                return b"".join(chunks)
        except (OSError, subprocess.SubprocessError):
            _fail("source command failed")

    def tree(self, commit: str) -> dict[str, tuple[str, str]]:
        raw = self.read("ls-tree", "-rz", "--full-tree", commit)
        entries = {}
        try:
            for entry in raw.split(b"\0")[:-1]:
                meta, name = entry.split(b"\t", 1)
                mode, kind, oid = meta.decode("ascii").split(" ")
                path = name.decode("utf-8")
                if (not _safe_path(path) or path in entries or kind != "blob"
                        or mode not in {"100644", "100755"} or not HEX40.fullmatch(oid)):
                    _fail("unsupported source tree")
                entries[path] = (mode, oid)
                if len(entries) > MAX_ENTRIES:
                    _fail("source tree exceeded limit")
        except (UnicodeError, ValueError) as error:
            if isinstance(error, ValueError) and str(error) in {"unsupported source tree", "source tree exceeded limit"}:
                raise
            _fail("invalid source tree")
        if not entries or (raw and not raw.endswith(b"\0")):
            _fail("invalid source tree")
        actual = self.read("rev-parse", "--verify", commit + "^{tree}", limit=41).strip().decode("ascii")
        if _tree_id(entries) != actual:
            _fail("unsupported source tree")
        return entries

    def blob(self, oid: str, *, limit: int = MAX_BLOB_BYTES) -> bytes:
        raw = self.read("cat-file", "blob", oid, limit=limit)
        if hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != oid:
            _fail("invalid source blob")
        return raw

    def blobs(self, oids):
        """A single bounded batch process; each response is validated before use."""
        try:
            with subprocess.Popen(self.command("cat-file", "--batch"), env=self.env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as process:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        pending = bytearray()
                        deadline = time.monotonic() + 120
                        total = 0

                        def receive():
                            remaining = deadline - time.monotonic()
                            if remaining <= 0 or not selector.select(remaining):
                                _fail("source command timed out")
                            block = os.read(process.stdout.fileno(), 65536)
                            if not block:
                                _fail("invalid source batch")
                            pending.extend(block)

                        for oid in oids:
                            process.stdin.write(oid.encode("ascii") + b"\n")
                            process.stdin.flush()
                            while b"\n" not in pending:
                                if len(pending) > 128:
                                    _fail("invalid source batch")
                                receive()
                            end = pending.index(b"\n")
                            if end > 128:
                                _fail("invalid source batch")
                            header = bytes(pending[:end])
                            del pending[:end + 1]
                            match = re.fullmatch(oid.encode() + rb" blob (0|[1-9][0-9]{0,9})", header)
                            if not match:
                                _fail("invalid source batch")
                            size = int(match[1])
                            total += size
                            if size > MAX_BLOB_BYTES or total > MAX_CONTEXT_BYTES:
                                _fail("source context exceeded limit")
                            while len(pending) < size + 1:
                                receive()
                            if pending[size] != 10:
                                _fail("invalid source batch")
                            raw = bytes(pending[:size])
                            del pending[:size + 1]
                            if hashlib.sha1(b"blob " + str(size).encode() + b"\0" + raw).hexdigest() != oid:
                                _fail("invalid source blob")
                            yield raw
                        process.stdin.close()
                        if pending or process.wait(timeout=max(0.01, deadline - time.monotonic())) != 0:
                            _fail("invalid source batch")
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
        except (OSError, subprocess.SubprocessError):
            _fail("source command failed")


def _json_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key) or key in {"constructor", "prototype"}:
            _fail("invalid translation structure")
        result[key] = value
    return result


def _literal(value: str) -> bool:
    return (0 < len(value) <= 2000 and bool(value.strip())
            and all(unicodedata.category(c)[0] in {"L", "M", "N"}
                    or c in " .,!?:;،؛؟'\"()-–—…/" for c in value))


def _translation(old: str, new: str) -> tuple[int, int]:
    try:
        before = json.loads(old, object_pairs_hook=_json_object)
        after = json.loads(new, object_pairs_hook=_json_object)
    except (ValueError, RecursionError):
        _fail("invalid translation structure")
    changes = 0
    cost = 0

    def visit(left, right, depth=0):
        nonlocal changes, cost
        if depth > 16:
            _fail("invalid translation structure")
        if isinstance(left, dict) and isinstance(right, dict) and left and left.keys() == right.keys():
            for key in left:
                visit(left[key], right[key], depth + 1)
        elif isinstance(left, str) and isinstance(right, str):
            if left != right:
                if not _literal(left) or not _literal(right):
                    _fail("unsafe translation edit")
                changes += 1
                cost += len(left.encode()) + len(right.encode())
        else:
            _fail("invalid translation structure")

    visit(before, after)
    if not changes:
        _fail("empty presentation change")
    return changes, cost


def _alignment_view(source: str) -> tuple[str, list[str]]:
    # A deliberately small SFC grammar: script/style blocks remain byte-exact.
    def skip_blocks(cursor):
        count = 0
        while True:
            while cursor < len(source) and source[cursor].isspace():
                cursor += 1
            opener = re.match(r"<(script|style)\b[^<>]*>", source[cursor:])
            if not opener:
                return cursor
            count += 1
            if count > 8:
                _fail("unsupported Vue structure")
            close = "</" + opener[1] + ">"
            end = source.find(close, cursor + opener.end())
            if end < 0:
                _fail("unsupported Vue structure")
            cursor = end + len(close)

    start = skip_blocks(0)
    end = source.rfind("</template>")
    if (not source.startswith("<template>", start) or end < start + len("<template>")
            or skip_blocks(end + len("</template>")) != len(source)):
        _fail("unsupported Vue structure")
    offset = start + len("<template>")
    body = source[offset:end]
    positions = []
    values = []
    stack = []
    index = 0
    while index < len(body):
        if body.startswith("<!--", index):
            end = body.find("-->", index + 4)
            if end < 0:
                _fail("unsupported Vue structure")
            index = end + 3
            continue
        if body.startswith("{{", index):
            end = body.find("}}", index + 2)
            if end < 0 or "<" in body[index:end]:
                _fail("unsupported Vue structure")
            index = end + 2
            continue
        if body[index] != "<":
            index += 1
            continue
        tag = re.match(r"<(/?)([A-Za-z][A-Za-z0-9-]*)\b", body[index:])
        if not tag:
            _fail("unsupported Vue structure")
        closing, name = tag.groups()
        cursor = index + tag.end()
        if name.lower() in {"script", "style", "textarea", "title", "iframe", "xmp", "noembed", "noframes", "noscript", "plaintext"}:
            _fail("unsupported Vue structure")
        if closing:
            tail = re.match(r"\s*>", body[cursor:])
            if not tail or not stack or stack.pop()[0] != name:
                _fail("unsupported Vue structure")
            index = cursor + tail.end()
            continue
        attrs = []
        while True:
            whitespace = re.match(r"\s*", body[cursor:]).end()
            cursor += whitespace
            if body.startswith("/>", cursor) or body.startswith(">", cursor):
                self_closing = body.startswith("/>", cursor)
                cursor += 2 if self_closing else 1
                break
            attribute = re.match(r"([^\s=<>/\"']+)(?:\s*=\s*([\"'])(.*?)\2)?", body[cursor:], re.DOTALL)
            if not whitespace or not attribute:
                _fail("unsupported Vue structure")
            attr, quote, value = attribute.groups()
            if any(item[0].casefold() == attr.casefold() for item in attrs):
                _fail("unsupported Vue structure")
            if value is not None and "<" in value:
                _fail("unsupported Vue structure")
            attrs.append((attr, quote, value, cursor + attribute.start(3) if value is not None else 0))
            cursor += attribute.end()
        namespace = name.lower() in {"svg", "math"} or any(a[0].casefold().split(":")[0] == "xmlns" for a in attrs)
        # Vue property shorthand, `is` and namespaces can reinterpret native tags.
        ambiguous = any(a[0].startswith((".", ":", "@", "#", "v-")) or ":" in a[0]
                        or a[0].casefold() == "is" or a[0].casefold().startswith("on") for a in attrs)
        if name in NATIVE and not namespace and not ambiguous and not any(item[1] for item in stack):
            for attr, quote, value, start in attrs:
                if attr == "class" and quote and len(ALIGN.findall(value)) == 1:
                    positions.append((offset + start, offset + start + len(value)))
                    values.append(value)
        if not self_closing and name not in VOID:
            stack.append((name, namespace))
        index = cursor
    if stack:
        _fail("unsupported Vue structure")
    normalized = source
    for start, end in reversed(positions):
        normalized = normalized[:start] + ALIGN.sub("__ALIGNMENT__", source[start:end]) + normalized[end:]
    return normalized, values


def _vue(old: str, new: str) -> tuple[int, int]:
    before, old_values = _alignment_view(old)
    after, new_values = _alignment_view(new)
    if before != after or len(old_values) != len(new_values):
        _fail("unsupported Vue edit")
    changes = 0
    cost = 0
    for left, right in zip(old_values, new_values):
        if left != right:
            changes += 1
            cost += len(left.encode()) + len(right.encode())
    if not changes:
        _fail("empty presentation change")
    return changes, cost


def _tree_id(entries: dict[str, tuple[str, str]]) -> str:
    root = {}
    for path, value in entries.items():
        parts = path.split("/")
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                _fail("invalid source tree")
        if parts[-1] in node:
            _fail("invalid source tree")
        node[parts[-1]] = value

    def digest(node):
        raw = bytearray()
        for name, value in sorted(node.items(), key=lambda pair: (pair[0] + ("/" if isinstance(pair[1], dict) else "")).encode()):
            mode, oid = ("40000", digest(value)) if isinstance(value, dict) else value
            raw.extend(mode.encode() + b" " + name.encode() + b"\0" + bytes.fromhex(oid))
        return hashlib.sha1(b"tree " + str(len(raw)).encode() + b"\0" + raw).hexdigest()

    return digest(root)


def _check_destination(directory: int, parent: Path, requested: Path):
    if requested.resolve(strict=True) != parent or parent.resolve(strict=True) != parent:
        _fail("source destination changed")
    actual, pinned = parent.stat(follow_symlinks=False), os.fstat(directory)
    if (actual.st_dev, actual.st_ino) != (pinned.st_dev, pinned.st_ino):
        _fail("source destination changed")


@contextmanager
def _destination(git: _Git, output: Path):
    """Pin a non-source directory; all later writes use its descriptor only."""
    directory = None
    try:
        roots = []
        for option in ("--show-toplevel", "--git-common-dir", "--absolute-git-dir"):
            path = Path(os.fsdecode(git.read("rev-parse", option, limit=4096).strip()))
            roots.append((path if path.is_absolute() else git.repo / path).resolve(strict=True))
        parent = output.parent.resolve(strict=True)
        if any(parent.is_relative_to(root) for root in roots):
            _fail("output must be outside source repository")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory = os.open(parent.anchor, flags)
        for part in parent.parts[1:]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        _check_destination(directory, parent, output.parent)
        try:
            os.stat(output.name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            _fail("output must be new")
        yield directory, parent
    except (OSError, RuntimeError):
        _fail("invalid source destination")
    finally:
        if directory is not None:
            os.close(directory)


def compose_candidate(repo: Path, *, base: str, change: str, main: str, output: Path) -> dict:
    """Compose one whole two-parent merge onto matching files in the accepted base."""
    if any(not isinstance(ref, str) or not HEX40.fullmatch(ref) for ref in (base, change, main)):
        _fail("invalid pinned commit")
    if not isinstance(output, Path) or not output.parent.is_dir() or os.path.lexists(output):
        _fail("output must be new")
    git = _Git(repo)
    if git.read("for-each-ref", "--format=%(refname)", "refs/replace", limit=4096).strip():
        _fail("unsupported source history")
    common = Path(os.fsdecode(git.read("rev-parse", "--git-common-dir", limit=4096).strip()))
    graft = (common if common.is_absolute() else git.repo / common) / "info/grafts"
    if os.path.lexists(graft) or git.read("rev-parse", "--is-shallow-repository", limit=10).strip() != b"false":
        _fail("unsupported source history")
    for ref in (base, change, main):
        if git.read("cat-file", "-t", ref, limit=20).strip() != b"commit":
            _fail("invalid pinned commit")
    chain = git.read("rev-list", "--first-parent", "--max-count=" + str(MAX_HISTORY + 1), main,
                     limit=(MAX_HISTORY + 1) * 41).decode("ascii").splitlines()
    if len(chain) > MAX_HISTORY or base not in chain or change not in chain or chain.index(change) >= chain.index(base):
        _fail("invalid first-parent history")
    parents = git.read("rev-list", "--parents", "-n", "1", change, limit=4096).decode("ascii").split()
    if len(parents) != 3 or parents[0] != change or parents[1] == parents[2]:
        _fail("change must be a two-parent merge")
    parent = parents[1]
    base_entries, prior_entries, changed_entries = (git.tree(ref) for ref in (base, parent, change))
    paths = sorted(path for path in prior_entries.keys() | changed_entries.keys()
                   if prior_entries.get(path) != changed_entries.get(path))
    if not 1 <= len(paths) <= MAX_PATHS:
        _fail("presentation change exceeded limit")
    merge_bases = git.read("merge-base", "--all", parent, parents[2], limit=4096).decode("ascii").splitlines()
    if len(merge_bases) != 1:
        _fail("ambiguous reviewed change")
    branch_base = git.tree(merge_bases[0])
    branch_tip = git.tree(parents[2])
    branch_paths = sorted(path for path in branch_base.keys() | branch_tip.keys()
                          if branch_base.get(path) != branch_tip.get(path))
    if (branch_paths != paths or any(branch_base.get(path) != prior_entries.get(path)
                                    or branch_tip.get(path) != changed_entries.get(path) for path in paths)):
        _fail("partial or resolved reviewed change")
    entries = dict(base_entries)
    edits = 0
    cost = 0
    for path in paths:
        before = prior_entries.get(path)
        after = changed_entries.get(path)
        if (not _eligible(path) or before is None or after is None
                or before[0] != "100644" or after[0] != "100644"
                or base_entries.get(path) != before):
            _fail("unsupported presentation path")
        try:
            old = git.blob(before[1], limit=MAX_SELECTED_BYTES).decode("utf-8")
            new = git.blob(after[1], limit=MAX_SELECTED_BYTES).decode("utf-8")
        except UnicodeError:
            _fail("invalid presentation encoding")
        count, size = _translation(old, new) if LOCALE_PATH.fullmatch(path) else _vue(old, new)
        edits += count
        cost += size
        if edits > MAX_EDITS or cost > MAX_EDIT_BYTES:
            _fail("presentation change exceeded limit")
        entries[path] = after
    if base_entries.get("package-lock.json", (None,))[0] != "100644":
        _fail("missing pinned lockfile")
    lock_digest = hashlib.sha256(git.blob(base_entries["package-lock.json"][1])).hexdigest()
    base_tree = _tree_id(base_entries)
    result_tree = _tree_id(entries)
    with _destination(git, output) as (directory, destination):
        temporary = None
        try:
            name = ".web-candidate-" + secrets.token_hex(16)
            _check_destination(directory, destination, output.parent)
            descriptor = os.open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                                 0o600, dir_fd=directory)
            temporary = name
            with os.fdopen(descriptor, "w+b") as stream:
                with tarfile.open(fileobj=stream, mode="w", format=tarfile.PAX_FORMAT) as archive:
                    ordered = sorted(entries.items())
                    with closing(git.blobs(value[1] for _, value in ordered)) as blobs:
                        for (path, (mode, _)), raw in zip(ordered, blobs, strict=True):
                            info = tarfile.TarInfo(path)
                            info.mode = 0o755 if mode == "100755" else 0o644
                            info.size = len(raw)
                            archive.addfile(info, io.BytesIO(raw))
                stream.flush()
                os.fsync(stream.fileno())
                archive_digest = hashlib.sha256()
                stream.seek(0)
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    archive_digest.update(block)
                receipt = validate_source({"baseCommit": base, "baseTree": base_tree, "changeCommit": change,
                                           "parentCommit": parent, "mainCommit": main, "candidateTree": result_tree,
                                           "lockSha256": lock_digest, "paths": paths, "archiveSha256": archive_digest.hexdigest()})
                _check_destination(directory, destination, output.parent)
                os.link(temporary, output.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            return receipt
        except OSError:
            _fail("source archive failed")
        finally:
            if temporary is not None:
                os.unlink(temporary, dir_fd=directory)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        _fail("invalid source command arguments")


def main() -> int:
    parser = _Parser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--change", required=True)
    parser.add_argument("--main", required=True)
    parser.add_argument("--output", type=Path, required=True)
    try:
        args = parser.parse_args()
        receipt = compose_candidate(args.repo, base=args.base, change=args.change, main=args.main, output=args.output)
    except ValueError as error:
        print(str(error), file=os.sys.stderr)
        return 2
    print(json.dumps(receipt, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
