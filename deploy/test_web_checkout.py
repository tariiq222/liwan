"""The destructive checkout boundary runs only in disposable, real Git fixtures."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.ci.lib import web_checkout as checkout
from deploy.ci.lib.web_candidate import compose_candidate
from deploy.test_web_candidate import EDITED, History, LOCALE


TEST_PATHS = (
    "apps/web/e2e/tasmim6-6c-calendar.spec.ts",
    "odoo-addons/liwan_finance/tests/test_finance_closing.py",
    "odoo-addons/liwan_hr/tests/test_payroll_eos.py",
)


DISABLED_SPARSE_CONFIG = (b"[core]\n\tsparseCheckout = false\n\tsparseCheckoutCone = false\n"
                         b"[index]\n\tsparse = false\n")


def actions_checkout(history, commit):
    """Reproduce actions/checkout's sparse-disable and checkout sequence."""
    history.git("sparse-checkout", "disable")
    history.git("config", "--local", "--unset-all", "extensions.worktreeConfig")
    history.git("checkout", "--progress", "--force", commit)
    metadata = history.repo / ".git/config.worktree"
    return metadata.read_bytes() if metadata.exists() else None


class WebCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.h = History(self.root)
        self.h.git("tag", "-a", "release/19.0.1.0.30", "-m", "accepted", self.h.base)
        self.h.merge({LOCALE: EDITED}, before=lambda h: h.write("README.md", "prior main\n"))
        self.h.write("README.md", "latest main\n")
        self.main = self.h.commit()
        self.receipt = compose_candidate(self.h.repo, base=self.h.base, change=self.h.change,
                                         main=self.main, output=self.root / "receipt.tar")
        del self.receipt["mainCommit"]
        self.env = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
                    "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                    "GITHUB_SHA": self.main, "GITHUB_WORKSPACE": str(self.h.repo),
                    "RUNNER_ENVIRONMENT": "github-hosted"}

    def checkout(self, *, repo=None, receipt=None, env=None):
        return checkout.checkout_source(repo or self.h.repo,
                                            expected=self.receipt if receipt is None else receipt,
                                            environ=self.env if env is None else env)

    def refused(self, **kwargs):
        before = (self.h.repo / ".git/HEAD").read_bytes(), (self.h.repo / ".git/index").read_bytes()
        with self.assertRaises(ValueError):
            self.checkout(**kwargs)
        self.assertEqual(((self.h.repo / ".git/HEAD").read_bytes(), (self.h.repo / ".git/index").read_bytes()), before)

    def test_checkout_exact_base_plus_whole_reviewed_change_with_clean_bytes(self):
        result = self.checkout()
        commit = result["checkoutCommit"]
        self.assertEqual(self.h.git("rev-parse", "HEAD").decode(), commit)
        self.assertEqual(self.h.git("rev-parse", "HEAD^{tree}").decode(), self.receipt["candidateTree"])
        self.assertEqual(self.h.git("rev-parse", "HEAD^1").decode(), self.h.base)
        self.assertEqual(self.h.git("show", "HEAD:README.md"), b"base")
        self.assertEqual((self.h.repo / "README.md").read_bytes(), b"base\n")
        self.assertEqual((self.h.repo / LOCALE).read_bytes(), EDITED.encode())
        self.assertEqual(self.h.git("status", "--porcelain=v1", "--ignored"), b"")
        self.assertEqual(self.h.git("branch", "--show-current"), b"")
        self.assertEqual(result["source"], {**self.receipt, "mainCommit": self.main})
        self.assertRegex(self.h.git("show", "-s", "--format=%s", "HEAD").decode(),
                         r"^chore\(web\): .{1,60}$")
        self.assertEqual(self.h.git("rev-parse", "refs/heads/main").decode(), self.main)

    def test_fresh_actions_detached_main_checkout_is_accepted(self):
        self.h.git("checkout", "--detach", self.main)
        self.h.git("config", "remote.origin.url", "https://github.com/tariiq222/liwan")
        self.h.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        self.h.git("config", "gc.auto", "0")
        result = self.checkout()
        self.assertEqual(self.h.git("rev-parse", "HEAD").decode(), result["checkoutCommit"])
        self.assertEqual(self.h.git("rev-parse", "refs/heads/main").decode(), self.main)

    def test_actions_sparse_disable_retains_identical_source_and_metadata(self):
        original = self.checkout()
        self.h.git("switch", "-q", "main")
        residue = actions_checkout(self.h, self.main)
        self.assertIn(residue, (None, DISABLED_SPARSE_CONFIG))
        self.assertEqual(self.checkout(), original)
        metadata = self.h.repo / ".git/config.worktree"
        self.assertEqual(metadata.read_bytes() if metadata.exists() else None, residue)
        self.assertEqual((self.h.repo / "package-lock.json").read_bytes(), b'{"lockfileVersion":3}\n')
        self.assertEqual((self.h.repo / LOCALE).read_bytes(), EDITED.encode())
        self.assertEqual(self.h.git("status", "--porcelain=v1", "--ignored"), b"")

    def test_exact_disabled_sparse_metadata_and_no_residue_are_both_accepted(self):
        metadata = self.h.repo / ".git/config.worktree"
        metadata.write_bytes(DISABLED_SPARSE_CONFIG)
        with_metadata = self.checkout()
        self.assertEqual(metadata.read_bytes(), DISABLED_SPARSE_CONFIG)
        self.h.git("switch", "-q", "main")
        metadata.unlink()
        self.assertEqual(self.checkout(), with_metadata)
        self.assertFalse(metadata.exists())

    def test_disabled_sparse_metadata_rejects_all_other_contents(self):
        metadata = self.h.repo / ".git/config.worktree"
        alternatives = [b"", DISABLED_SPARSE_CONFIG[:-1], DISABLED_SPARSE_CONFIG + b"\n",
                        DISABLED_SPARSE_CONFIG.replace(b"\n", b"\r\n"),
                        DISABLED_SPARSE_CONFIG.replace(b"false", b"False", 1),
                        DISABLED_SPARSE_CONFIG.replace(b"false", b"true ", 1),
                        b"[core]\n\tsparseCheckout = false\n",
                        DISABLED_SPARSE_CONFIG.replace(b" = false", b"", 1),
                        DISABLED_SPARSE_CONFIG + b"[core]\n\tsparseCheckout = false\n",
                        DISABLED_SPARSE_CONFIG + b"[core]\n\thooksPath = /invalid\n",
                        DISABLED_SPARSE_CONFIG + b"[include]\n\tpath = /invalid\n",
                        DISABLED_SPARSE_CONFIG + b"[credential]\n\thelper = /invalid\n",
                        b"x" * (len(DISABLED_SPARSE_CONFIG) + 1)]
        for key in (b"sparseCheckout", b"sparseCheckoutCone", b"sparse"):
            alternatives.append(DISABLED_SPARSE_CONFIG.replace(key + b" = false", key + b" = true"))
        for value in alternatives:
            with self.subTest(value=value):
                metadata.write_bytes(value)
                self.refused()
                self.assertEqual(metadata.read_bytes(), value)

    def test_disabled_sparse_metadata_rejects_links_and_special_files(self):
        metadata = self.h.repo / ".git/config.worktree"
        outside = self.root / "sparse-config"
        outside.write_bytes(DISABLED_SPARSE_CONFIG)
        for kind in ("symlink", "hardlink", "directory", "fifo"):
            with self.subTest(kind=kind):
                if kind == "symlink":
                    metadata.symlink_to(outside)
                elif kind == "hardlink":
                    metadata.hardlink_to(outside)
                elif kind == "directory":
                    metadata.mkdir()
                else:
                    os.mkfifo(metadata)
                self.refused()
                metadata.rmdir() if kind == "directory" else metadata.unlink()
                self.assertEqual(outside.read_bytes(), DISABLED_SPARSE_CONFIG)

    def test_disabled_sparse_metadata_does_not_admit_enabled_extension_or_sparse_patterns(self):
        (self.h.repo / ".git/config.worktree").write_bytes(DISABLED_SPARSE_CONFIG)
        for value in ("true", "false"):
            with self.subTest(extension=value):
                self.h.git("config", "--local", "extensions.worktreeConfig", value)
                self.refused()
                self.h.git("config", "--local", "--unset-all", "extensions.worktreeConfig")
        (self.h.repo / ".git/info/sparse-checkout").write_text("/*\n")
        self.refused()

    def test_disabled_sparse_metadata_does_not_hide_hooks_index_flags_or_dirty_bytes(self):
        metadata = self.h.repo / ".git/config.worktree"
        metadata.write_bytes(DISABLED_SPARSE_CONFIG)
        hook = self.h.repo / ".git/hooks/post-checkout"
        marker = self.root / "executed"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        hook.chmod(0o755)
        self.refused()
        self.assertFalse(marker.exists())
        hook.unlink()
        for flag in ("--assume-unchanged", "--skip-worktree"):
            self.h.git("update-index", flag, "README.md")
            self.refused()
            self.h.git("update-index", "--no-assume-unchanged", "README.md")
            self.h.git("update-index", "--no-skip-worktree", "README.md")
        self.h.write("README.md", "hidden dirt\n")
        self.refused()
        self.assertEqual(metadata.read_bytes(), DISABLED_SPARSE_CONFIG)

    def test_synthetic_commit_is_deterministic(self):
        first = self.checkout()["checkoutCommit"]
        self.h.git("switch", "-q", "main")
        second = self.checkout()["checkoutCommit"]
        self.assertEqual(first, second)

    def test_every_required_actions_context_value_is_enforced_before_switch(self):
        for key, value in self.env.items():
            for replacement in (None, "wrong"):
                env = dict(self.env)
                if replacement is None:
                    del env[key]
                else:
                    env[key] = replacement
                with self.subTest(key=key, replacement=replacement):
                    self.refused(env=env)

    def test_alias_workspace_and_subdirectory_are_refused(self):
        alias = self.root / "alias"
        alias.symlink_to(self.h.repo, target_is_directory=True)
        self.refused(env={**self.env, "GITHUB_WORKSPACE": str(alias)})
        self.refused(repo=self.h.repo / "apps")

    def test_linked_worktree_is_refused(self):
        linked = self.root / "linked"
        self.h.git("worktree", "add", "--detach", str(linked), self.main)
        self.refused(repo=linked, env={**self.env, "GITHUB_WORKSPACE": str(linked)})

    def test_changed_receipt_fields_or_shape_are_refused(self):
        for key in self.receipt:
            altered = copy.deepcopy(self.receipt)
            altered[key] = ["apps/web/i18n/locales/en/common.json"] if key == "paths" else "0" * len(altered[key])
            with self.subTest(key=key):
                self.refused(receipt=altered)
        self.refused(receipt={**self.receipt, "mainCommit": self.main})

    def test_wrong_peeled_release_base_is_refused(self):
        self.h.git("tag", "-f", "release/19.0.1.0.30", self.main)
        self.refused()

    def test_changed_selected_path_on_current_main_is_refused(self):
        self.h.write(LOCALE, EDITED.replace("أهلا", "Hello"))
        self.env["GITHUB_SHA"] = self.h.commit()
        self.refused()

    def test_dirty_tracked_untracked_and_ignored_bytes_are_refused(self):
        self.h.write("README.md", "dirt\n")
        self.refused()
        self.h.write("README.md", "latest main\n")
        self.h.write("untracked", "private\n")
        self.refused()
        (self.h.repo / "untracked").unlink()
        (self.h.repo / ".git/info/exclude").write_text("private/\n")
        self.h.write("private/secret", "ignored private bytes\n")
        self.refused()

    def test_staged_changes_and_assume_unchanged_or_skip_worktree_are_refused(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            self.h.git("update-index", flag, "README.md")
            self.h.write("README.md", "hidden dirt\n")
            self.refused()
            self.h.git("update-index", "--no-assume-unchanged", "README.md")
            self.h.git("update-index", "--no-skip-worktree", "README.md")
            self.h.write("README.md", "latest main\n")
        self.h.write("README.md", "staged\n")
        self.h.git("add", "README.md")
        self.refused()

    def test_unsafe_local_git_config_never_executes_hooks_or_filters(self):
        marker = self.root / "executed"
        for key in ("core.hooksPath", "core.fsmonitor", "core.attributesFile", "filter.test.smudge",
                    "include.path", "core.worktree", "extensions.worktreeConfig", "http.extraheader"):
            with self.subTest(key=key):
                self.h.git("config", key, "true" if key == "extensions.worktreeConfig" else str(marker))
                self.refused()
                self.h.git("config", "--unset", key)
        self.assertFalse(marker.exists())

    def test_empty_residue_and_hidden_executable_mode_are_refused(self):
        extra = self.h.repo / "empty-residue"
        extra.mkdir()
        self.refused()
        extra.rmdir()
        self.h.git("config", "core.filemode", "false")
        (self.h.repo / "README.md").chmod(0o755)
        self.refused()

    def test_local_attributes_and_nonzero_automatic_gc_are_refused(self):
        self.h.git("config", "gc.auto", "1")
        self.refused()
        self.h.git("config", "--unset", "gc.auto")
        (self.h.repo / ".git/info/attributes").write_text("* text eol=crlf\n")
        self.refused()

    def test_active_hooks_and_alternate_object_store_are_refused(self):
        hook = self.h.repo / ".git/hooks/post-checkout"
        hook.write_text("#!/bin/sh\nexit 99\n")
        hook.chmod(0o755)
        self.refused()
        hook.unlink()
        alternate = self.h.repo / ".git/objects/info/alternates"
        alternate.write_text(str(self.root) + "\n")
        self.refused()

    def test_nested_object_store_symlink_is_refused_before_object_writes(self):
        outside = self.root / "outside-info"
        outside.mkdir()
        info = self.h.repo / ".git/objects/info"
        info.rmdir()
        info.symlink_to(outside, target_is_directory=True)
        self.refused()
        self.assertEqual(list(outside.iterdir()), [])

    def test_broken_hooks_directory_symlink_is_refused(self):
        hooks = self.h.repo / ".git/hooks"
        for sample in hooks.iterdir():
            sample.unlink()
        hooks.rmdir()
        hooks.symlink_to(self.root / "missing-hooks", target_is_directory=True)
        self.refused()

    def test_main_must_be_checked_out_at_expected_sha(self):
        self.h.git("switch", "-qc", "other")
        self.refused()

    def test_cli_rejects_arguments_and_non_actions_without_mutation(self):
        module = checkout
        before = self.h.git("rev-parse", "HEAD")
        for arguments in (["web_checkout", "--repo", str(self.h.repo)], ["web_checkout"]):
            with patch("sys.argv", arguments), patch.dict(os.environ, {}, clear=True), patch("pathlib.Path.cwd", return_value=self.h.repo), redirect_stderr(io.StringIO()):
                self.assertEqual(module.main(), 2)
        self.assertEqual(self.h.git("rev-parse", "HEAD"), before)

    def test_valid_cli_prints_exact_source_and_checkout_identity(self):
        module = checkout
        pin = self.root / "pin.json"
        pin.write_text(json.dumps(self.receipt))
        output = io.StringIO()
        with patch.object(module, "PIN", pin), patch("sys.argv", ["web_checkout"]), patch.dict(os.environ, self.env, clear=True), patch("pathlib.Path.cwd", return_value=self.h.repo), redirect_stdout(output):
            self.assertEqual(module.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["source"], {**self.receipt, "mainCommit": self.main})
        self.assertEqual(result["checkoutCommit"], self.h.git("rev-parse", "HEAD").decode())

    def test_checked_in_source_pin_is_strict_receipt_without_main(self):
        module = checkout
        pin = module.load_source()
        self.assertNotIn("mainCommit", pin)
        self.assertEqual(pin["baseCommit"], "1d17cac4b4399b68f25dae38515a38fae9d3bd74")
        self.assertEqual(pin["paths"], ["apps/web/i18n/locales/ar/findWorkspace.json"])


class _DateHistoryFixture:
    """Real disposable histories include an unrelated HR test only on main."""

    BASE_FILES = {}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.h = History(self.root)
        self.before = {path: "header\noriginal date\n" + "footer\n" * 8 for path in TEST_PATHS}
        self.after = {path: text.replace("original date", "correct date")
                      for path, text in self.before.items()}
        for path, text in self.before.items():
            self.h.write(path, text)
        for path, text in self.BASE_FILES.items():
            self.h.write(path, text)
        self.h.base = self.h.commit()
        self.h.git("tag", "-a", "release/19.0.1.0.30", "-m", "accepted", self.h.base)
        self.h.merge({LOCALE: EDITED})
        self.source_change = self.h.change
        # The independently authored expected validation tree has no extra HR test.
        for path, text in self.after.items():
            self.h.write(path, text)
        validation = self.h.commit()
        self.test_tree = self.h.git("rev-parse", validation + "^{tree}").decode()
        self.h.git("switch", "-qc", "expected-validation")
        self.h.git("switch", "-q", "main")
        for path, text in self.before.items():
            self.h.write(path, text)
        self.h.write(TEST_PATHS[2], self.before[TEST_PATHS[2]] + "unrelated HR test\n")
        self.h.commit()
        self.h.git("branch", "-D", "reviewed")
        reviewed_after = {**self.after, TEST_PATHS[2]: self.after[TEST_PATHS[2]] + "unrelated HR test\n"}
        self.h.merge(reviewed_after)
        self.main = self.h.change
        self.correction = self.h.change
        self.parent = self.h.parent
        self.receipt = compose_candidate(self.h.repo, base=self.h.base, change=self.source_change,
                                         main=self.main, output=self.root / "receipt.tar")
        del self.receipt["mainCommit"]
        patch_bytes = self.h.git("diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                                 "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
                                 self.parent, self.correction, "--") + b"\n"
        self.blobs = tuple((path,
                            self.h.git("rev-parse", self.parent + ":" + path).decode(),
                            self.h.git("rev-parse", self.correction + ":" + path).decode(),
                            self.h.git("rev-parse", self.h.base + ":" + path).decode(),
                            self.h.git("rev-parse", validation + ":" + path).decode())
                           for path in TEST_PATHS)
        self.pins = {"TEST_SOURCE": (self.h.base, self.source_change, self.receipt["candidateTree"]),
                     "TEST_CORRECTION": self.correction, "TEST_PARENT": self.parent,
                     "TEST_PATCH_SHA256": hashlib.sha256(patch_bytes).hexdigest(),
                     "TEST_BLOBS": self.blobs, "TEST_TREE": self.test_tree}
        self.env = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
                    "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                    "GITHUB_SHA": self.main, "GITHUB_WORKSPACE": str(self.h.repo),
                    "RUNNER_ENVIRONMENT": "github-hosted"}

class TestCopyCheckoutTests(_DateHistoryFixture, unittest.TestCase):
    def checkout(self):
        # Override the trusted policy only for the synthetic history, never via CLI/env.
        with patch.multiple(checkout, **self.pins):
            return checkout.checkout_test_copy(self.h.repo, expected=self.receipt, environ=self.env)

    def refused(self):
        before = (self.h.repo / ".git/HEAD").read_bytes(), (self.h.repo / ".git/index").read_bytes()
        with self.assertRaises(ValueError):
            self.checkout()
        self.assertEqual(((self.h.repo / ".git/HEAD").read_bytes(),
                          (self.h.repo / ".git/index").read_bytes()), before)

    def test_test_copy_retains_canonical_identity_and_changes_only_reviewed_test_bytes(self):
        result = self.checkout()
        self.assertEqual(result["source"], {**self.receipt, "mainCommit": self.main})
        self.assertEqual(self.h.git("rev-parse", result["checkoutCommit"] + "^{tree}").decode(),
                         self.receipt["candidateTree"])
        evidence = result["testCopy"]
        self.assertEqual(evidence, {"correctionCommit": self.correction, "parentCommit": self.parent,
                                    "tree": self.test_tree, "checkoutCommit": evidence["checkoutCommit"]})
        self.assertEqual(self.h.git("rev-parse", "HEAD").decode(), evidence["checkoutCommit"])
        self.assertEqual(self.h.git("rev-parse", "HEAD^1").decode(), result["checkoutCommit"])
        self.assertEqual(self.h.git("rev-parse", "HEAD^{tree}").decode(), self.test_tree)
        changed = self.h.git("diff-tree", "--no-commit-id", "--name-only", "-r",
                             result["checkoutCommit"], "HEAD").decode().splitlines()
        self.assertEqual(changed, list(TEST_PATHS))
        for path, expected in self.after.items():
            self.assertEqual((self.h.repo / path).read_text(), expected)
        self.assertEqual((self.h.repo / LOCALE).read_bytes(), EDITED.encode())
        self.assertEqual((self.h.repo / "README.md").read_bytes(), b"base\n")
        self.assertTrue((self.h.repo / "bin/tool").stat().st_mode & 0o111)
        self.assertEqual(self.h.git("status", "--porcelain=v1", "--ignored"), b"")
        self.assertEqual(self.h.git("rev-parse", "refs/heads/main").decode(), self.main)

    def test_actions_sparse_disable_retains_identical_test_copy_and_metadata(self):
        original = self.checkout()
        self.h.git("switch", "-q", "main")
        residue = actions_checkout(self.h, self.main)
        self.assertIn(residue, (None, DISABLED_SPARSE_CONFIG))
        self.assertEqual(self.checkout(), original)
        metadata = self.h.repo / ".git/config.worktree"
        self.assertEqual(metadata.read_bytes() if metadata.exists() else None, residue)
        self.h.git("switch", "-q", "main")
        # Exercise the exact known file even on Git versions leaving no residue.
        metadata.write_bytes(DISABLED_SPARSE_CONFIG)
        self.assertEqual(self.checkout(), original)
        self.assertEqual(metadata.read_bytes(), DISABLED_SPARSE_CONFIG)
        self.assertEqual((self.h.repo / "package-lock.json").read_bytes(), b'{"lockfileVersion":3}\n')
        self.assertEqual((self.h.repo / LOCALE).read_bytes(), EDITED.encode())
        self.h.git("switch", "-q", "main")
        metadata.unlink()
        self.assertEqual(self.checkout(), original)

    def test_test_copy_is_deterministic_and_cannot_change_canonical_source_mode(self):
        original = checkout.checkout_source(self.h.repo, expected=self.receipt, environ=self.env)
        self.assertEqual(set(original), {"source", "checkoutCommit"})
        self.assertEqual(self.h.git("rev-parse", "HEAD^{tree}").decode(), self.receipt["candidateTree"])
        self.assertEqual((self.h.repo / TEST_PATHS[2]).read_text(), self.before[TEST_PATHS[2]])
        self.h.git("switch", "-q", "main")
        first = self.checkout()
        self.h.git("switch", "-q", "main")
        second = self.checkout()
        self.assertEqual(first, second)
        self.assertEqual(original["checkoutCommit"], first["checkoutCommit"])

    def test_exact_cli_option_prints_separate_canonical_and_test_identities(self):
        pin = self.root / "pin.json"
        pin.write_text(json.dumps(self.receipt))
        output = io.StringIO()
        with patch.multiple(checkout, **self.pins), patch.object(checkout, "PIN", pin), \
                patch("sys.argv", ["web_checkout", "--test-copy"]), \
                patch.dict(os.environ, self.env, clear=True), \
                patch("pathlib.Path.cwd", return_value=self.h.repo), redirect_stdout(output):
            self.assertEqual(checkout.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["testCopy"]["tree"], self.test_tree)
        self.assertEqual(result["source"]["candidateTree"], self.receipt["candidateTree"])
        self.assertNotEqual(result["checkoutCommit"], result["testCopy"]["checkoutCommit"])

    def test_cli_malformed_duplicate_or_extra_options_never_change_the_checkout(self):
        before = (self.h.repo / ".git/HEAD").read_bytes(), (self.h.repo / ".git/index").read_bytes()
        for arguments in (["--test-copy=true"], ["--test-copy", "--test-copy"],
                          ["--test-copy", "private-input"], ["--test-cop"], ["--"],
                          ["--repo", str(self.h.repo), "--test-copy"]):
            with self.subTest(arguments=arguments), patch("sys.argv", ["web_checkout", *arguments]), \
                    redirect_stderr(io.StringIO()) as errors, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(checkout.main(), 2)
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("private-input", errors.getvalue())
                self.assertLess(len(errors.getvalue()), 100)
        self.assertEqual(((self.h.repo / ".git/HEAD").read_bytes(),
                          (self.h.repo / ".git/index").read_bytes()), before)

    def test_unrelated_source_pin_cannot_opt_into_the_trusted_test_policy(self):
        with self.assertRaises(ValueError):
            checkout.checkout_test_copy(self.h.repo, expected=self.receipt, environ=self.env)
        self.assertEqual(self.h.git("rev-parse", "HEAD").decode(), self.main)

    def test_missing_history_wrong_parent_or_different_complete_diff_are_refused(self):
        for key in ("TEST_CORRECTION", "TEST_PARENT", "TEST_PATCH_SHA256", "TEST_TREE"):
            original = self.pins[key]
            self.pins[key] = "0" * len(original)
            with self.subTest(key=key):
                self.refused()
            self.pins[key] = original

    def test_every_review_input_and_validation_output_identity_is_enforced(self):
        original = self.pins["TEST_BLOBS"]
        for number in range(len(original)):
            for column in range(1, 5):
                rows = [list(row) for row in original]
                rows[number][column] = "0" * 40
                self.pins["TEST_BLOBS"] = tuple(tuple(row) for row in rows)
                with self.subTest(path=original[number][0], identity=column):
                    self.refused()
        self.pins["TEST_BLOBS"] = original

    def test_current_main_test_drift_missing_path_and_mode_changes_are_refused(self):
        path = TEST_PATHS[0]
        target = self.h.repo / path
        reviewed = target.read_text()
        for scenario in ("drift", "missing", "mode"):
            if scenario == "missing":
                target.unlink()
            else:
                self.h.write(path, "unreviewed date\n" if scenario == "drift" else reviewed)
                if scenario == "mode":
                    target.chmod(0o755)
            self.env["GITHUB_SHA"] = self.h.commit()
            with self.subTest(scenario=scenario):
                self.refused()
            self.h.write(path, reviewed)
            target.chmod(0o644)
            self.env["GITHUB_SHA"] = self.h.commit()

    def test_test_copy_requires_actions_and_clean_canonical_workspace_too(self):
        for key, original in tuple(self.env.items()):
            self.env[key] = "wrong"
            with self.subTest(context=key):
                self.refused()
            self.env[key] = original
        self.h.write("README.md", "private local work\n")
        self.refused()
        self.assertEqual((self.h.repo / "README.md").read_bytes(), b"private local work\n")

    def test_real_policy_pins_the_reviewed_diff_and_excludes_unrelated_hr_tests(self):
        self.assertEqual(checkout.TEST_SOURCE,
                         ("1d17cac4b4399b68f25dae38515a38fae9d3bd74",
                          "2d4d9889d9711343e746e9479dce923b9ff098fb",
                          "1a21e7c1419bf429fcaadb0e7719c129fd4dad3b"))
        self.assertEqual(checkout.TEST_CORRECTION, "ffd422c0248b1cd8c7ae3feaa3c8c50797bd02d2")
        self.assertEqual(checkout.TEST_PARENT, "0ded664a05a5f6861c3155bbaafb562d57f76ad2")
        self.assertEqual(checkout.TEST_PATCH_SHA256,
                         "5f2118d9b41a8b7c24dcab82b5bc7d5a37f05073d6f9997a49a78b83420ae290")
        self.assertEqual(checkout.TEST_TREE, "bd298cf321a39a8a921640198b06b3e4fdabf71e")
        self.assertEqual(tuple(row[0] for row in checkout.TEST_BLOBS), TEST_PATHS)
        self.assertEqual(checkout.TEST_BLOBS[2][1:],
                         ("496709e01ccdb4acd45ce5246e913b9534a015b9",
                          "e62755755146e0cbb30d1d39a9455e10cf4a9d8d",
                          "a37853aab4d5c053dcdfca52ac59b77e9df1caf7",
                          "8a3e4ca478e14de653a88113654d399e9f93138f"))


class TestCardsCheckoutTests(unittest.TestCase):
    """The card correction is independent of the older date-only test copy."""

    PATH = "apps/web/app/composables/__tests__/useAppCards.test.ts"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.h = History(self.root)
        self.before = "header\nawait settle()\n" + "unchanged expectation\n" * 8
        self.after = self.before.replace("await settle()", "await vi.waitFor(expectation)")
        self.h.write(self.PATH, self.before)
        for path in TEST_PATHS:
            self.h.write(path, "original date test\n")
        self.h.base = self.h.commit()
        self.h.git("tag", "-a", "release/19.0.1.0.30", "-m", "accepted", self.h.base)
        self.h.merge({LOCALE: EDITED})
        self.source_change = self.h.change
        self.h.write(self.PATH, self.after)
        validation = self.h.commit()
        self.tree = self.h.git("rev-parse", validation + "^{tree}").decode()
        self.h.write(self.PATH, self.before)
        self.h.write("README.md", "unrelated main change\n")
        self.h.commit()
        self.h.git("branch", "-D", "reviewed")
        self.h.merge({self.PATH: self.after})
        self.main = self.h.change
        self.parent = self.h.parent
        self.correction = self.h.change
        self.receipt = compose_candidate(self.h.repo, base=self.h.base, change=self.source_change,
                                         main=self.main, output=self.root / "receipt.tar")
        del self.receipt["mainCommit"]
        patch_bytes = self.h.git("diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                                 "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
                                 self.parent, self.correction, "--") + b"\n"
        before = self.h.git("rev-parse", self.parent + ":" + self.PATH).decode()
        after = self.h.git("rev-parse", self.correction + ":" + self.PATH).decode()
        self.pins = {"TEST_SOURCE": (self.h.base, self.source_change, self.receipt["candidateTree"]),
                     "CARDS_CORRECTION": self.correction, "CARDS_PARENT": self.parent,
                     "CARDS_PATCH_SHA256": hashlib.sha256(patch_bytes).hexdigest(),
                     "CARDS_BLOBS": ((self.PATH, before, after, before, after),),
                     "CARDS_TREE": self.tree}
        self.env = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
                    "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                    "GITHUB_SHA": self.main, "GITHUB_WORKSPACE": str(self.h.repo),
                    "RUNNER_ENVIRONMENT": "github-hosted"}

    def checkout(self):
        with patch.multiple(checkout, **self.pins):
            return checkout.checkout_test_cards(self.h.repo, expected=self.receipt, environ=self.env)

    def refused(self):
        before = (self.h.repo / ".git/HEAD").read_bytes(), (self.h.repo / ".git/index").read_bytes()
        with self.assertRaises(ValueError):
            self.checkout()
        self.assertEqual(((self.h.repo / ".git/HEAD").read_bytes(),
                          (self.h.repo / ".git/index").read_bytes()), before)

    def test_only_exact_cli_selects_cards_and_prints_accurate_separate_receipt(self):
        pin = self.root / "pin.json"
        pin.write_text(json.dumps(self.receipt))
        output = io.StringIO()
        with patch.multiple(checkout, create=True, **self.pins), patch.object(checkout, "PIN", pin), \
                patch("sys.argv", ["web_checkout", "--test-cards"]), \
                patch.dict(os.environ, self.env, clear=True), \
                patch("pathlib.Path.cwd", return_value=self.h.repo), redirect_stdout(output), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(checkout.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["source"], {**self.receipt, "mainCommit": self.main})
        self.assertEqual(result["testCopy"], {"correctionCommit": self.correction,
                                             "parentCommit": self.parent, "tree": self.tree,
                                             "checkoutCommit": self.h.git("rev-parse", "HEAD").decode()})
        self.assertNotEqual(result["checkoutCommit"], result["testCopy"]["checkoutCommit"])

    def test_cards_tree_changes_only_the_reviewed_test_and_keeps_dates_and_modes(self):
        result = self.checkout()
        self.assertEqual(self.h.git("rev-parse", "HEAD^1").decode(), result["checkoutCommit"])
        self.assertEqual(self.h.git("rev-parse", "HEAD^{tree}").decode(), self.tree)
        self.assertEqual(self.h.git("diff-tree", "--no-commit-id", "--name-status", "-r",
                                    result["checkoutCommit"], "HEAD").decode(), "M\t" + self.PATH)
        self.assertEqual((self.h.repo / self.PATH).read_text(), self.after)
        for path in TEST_PATHS:
            self.assertEqual((self.h.repo / path).read_text(), "original date test\n")
        self.assertEqual((self.h.repo / "README.md").read_bytes(), b"base\n")
        self.assertEqual((self.h.repo / LOCALE).read_bytes(), EDITED.encode())
        self.assertTrue((self.h.repo / "bin/tool").stat().st_mode & 0o111)
        self.assertEqual(self.h.git("status", "--porcelain=v1", "--ignored"), b"")
        self.assertEqual(self.h.git("rev-parse", "refs/heads/main").decode(), self.main)

    def test_canonical_default_and_repeated_cards_receipts_are_deterministic(self):
        canonical = checkout.checkout_source(self.h.repo, expected=self.receipt, environ=self.env)
        self.assertEqual(set(canonical), {"source", "checkoutCommit"})
        self.assertEqual((self.h.repo / self.PATH).read_text(), self.before)
        self.h.git("switch", "-q", "main")
        first = self.checkout()
        self.h.git("switch", "-q", "main")
        self.assertEqual(self.checkout(), first)
        self.assertEqual(first["checkoutCommit"], canonical["checkoutCommit"])

    def test_mixed_duplicate_malformed_and_extra_cli_flags_refuse_before_loading_source(self):
        for args in (["--test-cards", "--test-copy"], ["--test-copy", "--test-cards"],
                     ["--test-cards", "--test-cards"], ["--test-cards=true"],
                     ["--test-card"], ["--test-cards", "private-input"],
                     ["--test-cards", "--correction", self.correction]):
            with self.subTest(args=args), patch("sys.argv", ["web_checkout", *args]), \
                    patch.object(checkout, "load_source") as load, \
                    redirect_stderr(io.StringIO()) as errors, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(checkout.main(), 2)
                load.assert_not_called()
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("private-input", errors.getvalue())
                self.assertLess(len(errors.getvalue()), 100)
        self.assertEqual(self.h.git("rev-parse", "HEAD").decode(), self.main)

    def test_altered_correction_parent_complete_patch_and_output_tree_are_refused(self):
        for key in ("CARDS_CORRECTION", "CARDS_PARENT", "CARDS_PATCH_SHA256", "CARDS_TREE"):
            original = self.pins[key]
            self.pins[key] = "0" * len(original)
            with self.subTest(key=key):
                self.refused()
            self.pins[key] = original

    def test_every_reviewed_and_candidate_blob_and_path_are_enforced(self):
        original = self.pins["CARDS_BLOBS"]
        for column in range(5):
            row = list(original[0])
            row[column] = "README.md" if column == 0 else "0" * 40
            self.pins["CARDS_BLOBS"] = (tuple(row),)
            with self.subTest(column=column):
                self.refused()
        self.pins["CARDS_BLOBS"] = original

    def test_complete_reviewed_diff_rejects_an_extra_file_or_unrelated_mode_change(self):
        for scenario in ("extra-file", "unrelated-mode"):
            if scenario == "extra-file":
                self.h.write("extra-test.ts", "unreviewed test\n")
            else:
                (self.h.repo / "bin/tool").chmod(0o644)
            extra = self.h.commit()
            # Keep both reviewed card blobs correct while replacing the merge's
            # complete tree with one containing an unrelated extra change.
            branch = self.h.git("rev-parse", self.correction + "^2").decode()
            rewritten = self.h.git("commit-tree", extra + "^{tree}", "-p", self.parent,
                                   "-p", branch, "-m", "unreviewed complete correction").decode()
            self.h.git("checkout", "--detach", rewritten)
            self.env["GITHUB_SHA"] = rewritten
            self.pins["CARDS_CORRECTION"] = rewritten
            with self.subTest(scenario=scenario):
                self.refused()
            self.h.git("checkout", "--detach", self.correction)
            self.env["GITHUB_SHA"] = self.correction
            self.pins["CARDS_CORRECTION"] = self.correction

    def test_reviewed_merge_must_be_in_current_main_history(self):
        self.h.git("switch", "--detach", self.parent)
        self.env["GITHUB_SHA"] = self.parent
        self.refused()

    def test_current_main_changed_missing_or_executable_test_is_refused(self):
        target = self.h.repo / self.PATH
        for scenario in ("drift", "missing", "mode"):
            if scenario == "missing":
                target.unlink()
            else:
                self.h.write(self.PATH, "unreviewed test\n" if scenario == "drift" else self.after)
                if scenario == "mode":
                    target.chmod(0o755)
            self.env["GITHUB_SHA"] = self.h.commit()
            with self.subTest(scenario=scenario):
                self.refused()
            self.h.write(self.PATH, self.after)
            target.chmod(0o644)
            self.env["GITHUB_SHA"] = self.h.commit()

    def test_cards_requires_the_same_exact_source_and_actions_boundary(self):
        original = self.pins["TEST_SOURCE"]
        for column in range(3):
            altered = list(original)
            altered[column] = "0" * 40
            self.pins["TEST_SOURCE"] = tuple(altered)
            with self.subTest(source_identity=column):
                self.refused()
        self.pins["TEST_SOURCE"] = original
        for key, value in tuple(self.env.items()):
            self.env[key] = "wrong"
            with self.subTest(key=key):
                self.refused()
            self.env[key] = value
        self.h.write("README.md", "private work\n")
        self.refused()
        self.assertEqual((self.h.repo / "README.md").read_text(), "private work\n")

    def test_real_cards_policy_pins_the_entire_reviewed_single_file_correction(self):
        self.assertEqual(checkout.CARDS_CORRECTION, "95905196b20055c53157d2971e5e0c15fbf30923")
        self.assertEqual(checkout.CARDS_PARENT, "c34755491fca40fadc27589a4c86fd29a19ff084")
        self.assertEqual(checkout.CARDS_PATCH_SHA256,
                         "58f405ee44eb42ab8f7b11078ee347c862d01e44dbdef026aba08dc640119f87")
        self.assertEqual(checkout.CARDS_TREE, "c13c80eb5851b4671bc0a8576bce7f972bc3684b")
        self.assertEqual(checkout.CARDS_BLOBS,
                         ((self.PATH, "b3c737d256b7127084bfd11cb36306070409af31",
                           "99eddb74a41556d03c1537b44c5b927019d3d5c5",
                           "b3c737d256b7127084bfd11cb36306070409af31",
                           "99eddb74a41556d03c1537b44c5b927019d3d5c5"),))


class TestBrowserCheckoutTests(_DateHistoryFixture, unittest.TestCase):
    PATH = "apps/web/e2e/finance-cheques-mocked.spec.ts"
    CARD = TestCardsCheckoutTests.PATH
    BASE_FILES = {PATH: "header\nreal clock\n" + "expectations\n" * 8,
                  CARD: "original card test\n"}

    def setUp(self):
        super().setUp()
        self.cheque_after = self.BASE_FILES[self.PATH].replace("real clock", "fixed clock")
        self.h.git("switch", "-q", "expected-validation")
        self.h.write(self.PATH, self.cheque_after)
        validation = self.h.commit()
        self.browser_tree = self.h.git("rev-parse", validation + "^{tree}").decode()
        self.h.git("switch", "-q", "main")
        self.h.write(self.CARD, "later main card changes\n")
        self.h.commit()
        self.h.git("branch", "-D", "reviewed")
        self.h.merge({self.PATH: self.cheque_after})
        self.browser_parent = self.h.parent
        self.browser_correction = self.h.change
        self.main = self.h.change
        self.env["GITHUB_SHA"] = self.main
        patch_bytes = self.h.git("diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                                 "--no-renames", "--src-prefix=a/", "--dst-prefix=b/",
                                 self.browser_parent, self.browser_correction, "--") + b"\n"
        before = self.h.git("rev-parse", self.browser_parent + ":" + self.PATH).decode()
        after = self.h.git("rev-parse", self.browser_correction + ":" + self.PATH).decode()
        self.pins.update({"BROWSER_CORRECTION": self.browser_correction,
                          "BROWSER_PARENT": self.browser_parent,
                          "BROWSER_PATCH_SHA256": hashlib.sha256(patch_bytes).hexdigest(),
                          "BROWSER_BLOBS": ((self.PATH, before, after, before, after),),
                          "BROWSER_TREE": self.browser_tree})

    def checkout(self):
        with patch.multiple(checkout, **self.pins):
            return checkout.checkout_test_browser(self.h.repo, expected=self.receipt, environ=self.env)

    def refused(self):
        before = (self.h.repo / ".git/HEAD").read_bytes(), (self.h.repo / ".git/index").read_bytes()
        with self.assertRaises(ValueError):
            self.checkout()
        self.assertEqual(((self.h.repo / ".git/HEAD").read_bytes(),
                          (self.h.repo / ".git/index").read_bytes()), before)

    def test_exact_browser_cli_receipt_identifies_both_reviewed_corrections(self):
        pin = self.root / "pin.json"
        pin.write_text(json.dumps(self.receipt))
        output = io.StringIO()
        with patch.multiple(checkout, create=True, **self.pins), patch.object(checkout, "PIN", pin), \
                patch("sys.argv", ["web_checkout", "--test-browser"]), \
                patch.dict(os.environ, self.env, clear=True), \
                patch("pathlib.Path.cwd", return_value=self.h.repo), redirect_stdout(output), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(checkout.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["source"], {**self.receipt, "mainCommit": self.main})
        self.assertEqual(result["testCopy"], {
            "corrections": [{"correctionCommit": self.correction, "parentCommit": self.parent},
                            {"correctionCommit": self.browser_correction,
                             "parentCommit": self.browser_parent}],
            "tree": self.browser_tree, "checkoutCommit": self.h.git("rev-parse", "HEAD").decode()})

    def test_browser_adds_only_cheque_over_dates_with_one_commit_and_no_cards(self):
        with patch.multiple(checkout, **self.pins):
            dates = checkout.checkout_test_copy(self.h.repo, expected=self.receipt, environ=self.env)
        self.h.git("switch", "-q", "main")
        result = self.checkout()
        self.assertEqual(self.h.git("rev-list", "--parents", "-n", "1", "HEAD").decode().split(),
                         [result["testCopy"]["checkoutCommit"], result["checkoutCommit"]])
        self.assertEqual(self.h.git("diff-tree", "--no-commit-id", "--name-status", "-r",
                                    dates["testCopy"]["tree"], "HEAD").decode(), "M\t" + self.PATH)
        self.assertEqual(self.h.git("rev-parse", "HEAD^{tree}").decode(), self.browser_tree)
        self.assertEqual((self.h.repo / self.PATH).read_text(), self.cheque_after)
        self.assertEqual((self.h.repo / self.CARD).read_text(), self.BASE_FILES[self.CARD])
        for path, text in self.after.items():
            self.assertEqual((self.h.repo / path).read_text(), text)
        self.assertEqual((self.h.repo / LOCALE).read_bytes(), EDITED.encode())
        self.assertEqual((self.h.repo / "README.md").read_bytes(), b"base\n")
        self.assertTrue((self.h.repo / "bin/tool").stat().st_mode & 0o111)
        self.assertEqual(self.h.git("status", "--porcelain=v1", "--ignored"), b"")
        self.assertEqual(self.h.git("rev-parse", "refs/heads/main").decode(), self.main)

    def test_browser_is_deterministic_and_leaves_canonical_and_date_receipts_unchanged(self):
        canonical = checkout.checkout_source(self.h.repo, expected=self.receipt, environ=self.env)
        self.assertEqual((self.h.repo / self.PATH).read_text(), self.BASE_FILES[self.PATH])
        self.h.git("switch", "-q", "main")
        with patch.multiple(checkout, **self.pins):
            dates = checkout.checkout_test_copy(self.h.repo, expected=self.receipt, environ=self.env)
        self.assertEqual(set(dates["testCopy"]), {"correctionCommit", "parentCommit", "tree", "checkoutCommit"})
        self.h.git("switch", "-q", "main")
        first = self.checkout()
        self.h.git("switch", "-q", "main")
        self.assertEqual(self.checkout(), first)
        self.assertEqual(first["checkoutCommit"], canonical["checkoutCommit"])
        self.h.git("switch", "-q", "main")
        with patch.multiple(checkout, **self.pins):
            self.assertEqual(checkout.checkout_test_copy(self.h.repo, expected=self.receipt,
                                                         environ=self.env), dates)

    def test_browser_mixed_duplicate_or_arbitrary_flags_refuse_before_loading_source(self):
        for args in (["--test-browser", "--test-copy"], ["--test-copy", "--test-browser"],
                     ["--test-browser", "--test-cards"], ["--test-cards", "--test-browser"],
                     ["--test-browser", "--test-browser"], ["--test-browser=true"],
                     ["--test-browser", "private-input"], ["--test-browse"],
                     ["--test-browser", "--correction", self.browser_correction]):
            with self.subTest(args=args), patch("sys.argv", ["web_checkout", *args]), \
                    patch.object(checkout, "load_source") as load, \
                    redirect_stderr(io.StringIO()) as errors, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(checkout.main(), 2)
                load.assert_not_called()
                self.assertEqual(output.getvalue(), "")
                self.assertNotIn("private-input", errors.getvalue())
                self.assertLess(len(errors.getvalue()), 100)

    def test_both_corrections_require_pinned_history_complete_diffs_and_output_trees(self):
        for key in ("TEST_CORRECTION", "TEST_PARENT", "TEST_PATCH_SHA256", "TEST_TREE",
                    "BROWSER_CORRECTION", "BROWSER_PARENT", "BROWSER_PATCH_SHA256", "BROWSER_TREE"):
            original = self.pins[key]
            self.pins[key] = "0" * len(original)
            with self.subTest(key=key):
                self.refused()
            self.pins[key] = original

    def test_browser_authenticates_every_cheque_blob_and_path(self):
        original = self.pins["BROWSER_BLOBS"]
        for column in range(5):
            row = list(original[0])
            row[column] = self.CARD if column == 0 else "0" * 40
            self.pins["BROWSER_BLOBS"] = (tuple(row),)
            with self.subTest(column=column):
                self.refused()
        self.pins["BROWSER_BLOBS"] = original

    def test_browser_refuses_missing_correction_history_and_current_cheque_drift_or_modes(self):
        self.h.git("checkout", "--detach", self.browser_parent)
        self.env["GITHUB_SHA"] = self.browser_parent
        self.refused()
        self.h.git("switch", "-q", "main")
        target = self.h.repo / self.PATH
        for scenario in ("drift", "missing", "mode"):
            if scenario == "missing":
                target.unlink()
            else:
                self.h.write(self.PATH, "unreviewed test\n" if scenario == "drift" else self.cheque_after)
                if scenario == "mode":
                    target.chmod(0o755)
            self.env["GITHUB_SHA"] = self.h.commit()
            with self.subTest(scenario=scenario):
                self.refused()
            self.h.write(self.PATH, self.cheque_after)
            target.chmod(0o644)
            self.env["GITHUB_SHA"] = self.h.commit()

    def test_real_browser_policy_pins_reviewed_cheque_and_combined_tree(self):
        self.assertEqual(checkout.BROWSER_CORRECTION, "d6d67e44aff521c7e579f81d65f22c937e0cf98c")
        self.assertEqual(checkout.BROWSER_PARENT, "9c31e2df5b81c26fa34131d763a391cc10257712")
        self.assertEqual(checkout.BROWSER_PATCH_SHA256,
                         "6464fb6c177d6bc5511f59d7ef6cece0eeb61ff273d6822bb70337c9a9ac3951")
        self.assertEqual(checkout.BROWSER_TREE, "1b575084a213caae20193c99729231d3f2f2299a")
        self.assertEqual(checkout.BROWSER_BLOBS,
                         ((self.PATH, "27dfb97ef156a8faefb972d55ee121582377b911",
                           "1464a86e91190cb42a4a7a6e61dc84dd9f379d08",
                           "27dfb97ef156a8faefb972d55ee121582377b911",
                           "1464a86e91190cb42a4a7a6e61dc84dd9f379d08"),))


if __name__ == "__main__":
    unittest.main()
