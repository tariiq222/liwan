"""The destructive checkout boundary runs only in disposable, real Git fixtures."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import copy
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


if __name__ == "__main__":
    unittest.main()
