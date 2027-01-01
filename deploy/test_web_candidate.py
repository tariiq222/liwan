"""Real Git histories pin the web-only source boundary; no candidate code runs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from deploy.ci.lib import web_candidate as candidate


LOCALE = "apps/web/i18n/locales/ar/common.json"
PAGE = "apps/web/app/pages/index.vue"
ORIGINAL = '{"title":"مرحبا", "nested":{"label":"Save", "count":"{count}"}}\n'
EDITED = '{"title":"أهلا", "nested":{"label":"Save", "count":"{count}"}}\n'
VUE = '<script setup>const title = "unchanged"</script>\n<template>\n  <div class="flex text-start gap-2"><span>{{ title }}</span></div>\n</template>\n'


class History:
    """Only this disposable test repository is mutable."""

    def __init__(self, root: Path):
        self.repo = root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Source test")
        self.write(LOCALE, ORIGINAL)
        self.write(PAGE, VUE)
        self.write("package-lock.json", '{"lockfileVersion":3}\n')
        self.write("README.md", "base\n")
        self.write("bin/tool", "#!/bin/sh\nexit 1\n")
        (self.repo / "bin/tool").chmod(0o755)
        self.base = self.commit()

    def git(self, *args: str, input: bytes | None = None) -> bytes:
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"}
        for key in list(env):
            if key.startswith("GIT_") and key not in {"GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"}:
                del env[key]
        return subprocess.run(["git", "-C", str(self.repo), *args], input=input,
                              capture_output=True, check=True, env=env).stdout.strip()

    def write(self, path: str, text: str):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD").decode()

    def merge(self, edits: dict[str, str], *, before=None, edit=None) -> tuple[str, str]:
        if before:
            before(self)
            self.commit()
        self.git("switch", "-qc", "reviewed")
        for path, text in edits.items():
            self.write(path, text)
        if edit:
            edit(self)
        self.commit()
        self.git("switch", "-q", "main")
        self.parent = self.git("rev-parse", "HEAD").decode()
        self.git("merge", "--no-ff", "-qm", "reviewed PR", "reviewed")
        self.change = self.git("rev-parse", "HEAD").decode()
        return self.change, self.change


class WebCandidateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.history = History(self.root)
        self.output = self.root / "source.tar"

    def compose(self, **overrides):
        h = self.history
        args = {"base": h.base, "change": h.change, "main": h.change, "output": self.output}
        args.update(overrides)
        return candidate.compose_candidate(h.repo, **args)

    def refused(self, **overrides):
        with self.assertRaises(ValueError) as error:
            self.compose(**overrides)
        self.assertLess(len(str(error.exception)), 100)
        self.assertFalse(self.output.exists())

    @staticmethod
    def snapshot(root):
        return {str(path.relative_to(root)): (path.lstat().st_mode,
                os.readlink(path) if path.is_symlink() else
                hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
                for path in root.rglob("*")}

    def test_output_inside_worktree_git_or_symlink_parent_is_refused_without_writes(self):
        for number, relative in enumerate(("source.tar", ".git/shallow", ".git/info/source.tar", "apps/source.tar")):
            with self.subTest(relative=relative):
                root = self.root / str(number)
                root.mkdir()
                h = History(root)
                h.merge({LOCALE: EDITED})
                alias = root / "alias"
                alias.symlink_to(h.repo, target_is_directory=True)
                output = (alias if number == 3 else h.repo) / relative
                before = self.snapshot(h.repo)
                with self.assertRaises(ValueError):
                    candidate.compose_candidate(h.repo / "apps/web", base=h.base, change=h.change,
                                                main=h.change, output=output)
                self.assertEqual(self.snapshot(h.repo), before)

    def test_linked_worktree_output_cannot_modify_common_or_private_git_directory(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        linked = self.root / "linked"
        h.git("worktree", "add", "--detach", str(linked), h.change)
        private = h.repo / ".git/worktrees/linked"
        before = self.snapshot(h.repo), self.snapshot(linked)
        for output in (h.repo / ".git/info/source.tar", private / "source.tar", linked / "source.tar"):
            with self.subTest(output=output):
                with self.assertRaises(ValueError):
                    candidate.compose_candidate(linked / "apps/web", base=h.base, change=h.change,
                                                main=h.change, output=output)
                self.assertEqual((self.snapshot(h.repo), self.snapshot(linked)), before)

    def test_destination_parent_swap_cannot_redirect_archive_or_cleanup_into_git(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        destination = self.root / "destination"
        destination.mkdir()
        original = self.root / "original-destination"
        self.output = destination / "source.tar"
        before = self.snapshot(h.repo)
        real_blobs = candidate._Git.blobs

        def swapping_blobs(git, oids):
            destination.rename(original)
            destination.symlink_to(h.repo / ".git/info", target_is_directory=True)
            yield from real_blobs(git, oids)

        with patch.object(candidate._Git, "blobs", swapping_blobs):
            with self.assertRaises(ValueError):
                self.compose()
        self.assertEqual(self.snapshot(h.repo), before)
        self.assertEqual(list(original.iterdir()), [])

    def test_vue_prop_shorthand_and_customized_native_elements_do_not_qualify(self):
        originals = [
            '<template><div .class="computedClass" class="text-start">Title</div></template>',
            '<template><div is="vue:Widget" class="text-start">Title</div></template>',
            '<template><button is="custom-button" class="text-start">Title</button></template>',
            '<template><div xmlns="urn:custom" class="text-start">Title</div></template>',
            '<template><svg><div class="text-start">Title</div></svg></template>',
            '<template><section xmlns="urn:custom"><div class="text-start">Title</div></section></template>',
        ]
        for number, text in enumerate(originals):
            with self.subTest(number=number):
                root = self.root / str(number)
                root.mkdir()
                h = History(root)
                h.write(PAGE, text)
                h.base = h.commit()
                h.merge({PAGE: text.replace("text-start", "text-end")})
                with self.assertRaises(ValueError):
                    candidate.compose_candidate(h.repo, base=h.base, change=h.change, main=h.change,
                                                output=root / "source.tar")
                self.assertFalse((root / "source.tar").exists())

    def test_complete_base_context_is_exact_and_repeatable_without_checkout_mutation(self):
        h = self.history
        h.merge({LOCALE: EDITED}, before=lambda h: h.write("README.md", "unrelated prior change\n"))
        h.write("README.md", "later main\n")
        main = h.commit()
        h.write(LOCALE, "worktree dirt")
        h.write("untracked", "never in tar")
        before = h.git("status", "--porcelain=v1", "--untracked-files=all")
        index_before = h.git("ls-files", "--stage")
        receipt = self.compose(main=main)
        self.assertEqual(set(receipt), {"baseCommit", "baseTree", "changeCommit", "parentCommit", "mainCommit", "candidateTree", "lockSha256", "paths", "archiveSha256"})
        self.assertEqual(receipt["paths"], [LOCALE])
        self.assertEqual(receipt["parentCommit"], h.parent)
        self.assertEqual(receipt["mainCommit"], main)
        self.assertEqual(receipt["baseTree"], h.git("rev-parse", h.base + "^{tree}").decode())
        self.assertEqual(receipt["lockSha256"], hashlib.sha256(b'{"lockfileVersion":3}\n').hexdigest())
        with tarfile.open(self.output) as archive:
            self.assertEqual(archive.getnames(), sorted([LOCALE, PAGE, "README.md", "bin/tool", "package-lock.json"]))
            self.assertEqual(archive.extractfile(LOCALE).read(), EDITED.encode())
            self.assertEqual(archive.extractfile("README.md").read(), b"base\n")
            self.assertEqual(archive.getmember("bin/tool").mode, 0o755)
            self.assertTrue(all(m.mtime == 0 and m.uid == 0 and m.gid == 0 for m in archive))
        second = self.root / "second.tar"
        self.assertEqual(self.compose(main=main, output=second), receipt)
        self.assertEqual(self.output.read_bytes(), second.read_bytes())
        self.assertEqual(receipt["archiveSha256"], hashlib.sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(h.git("status", "--porcelain=v1", "--untracked-files=all"), before)
        self.assertEqual(h.git("ls-files", "--stage"), index_before)
        self.assertEqual(candidate.validate_source(receipt), receipt)

    def test_candidate_tree_matches_independent_git_root(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        result = self.compose()
        self.assertEqual(result["candidateTree"], h.git("rev-parse", h.change + "^{tree}").decode())

    def test_existing_lower_initial_camelcase_locales_compose_with_exact_receipt_paths(self):
        for language in ("ar", "en"):
            for namespace in ("findWorkspace", "taskLifecycle"):
                path = f"apps/web/i18n/locales/{language}/{namespace}.json"
                with self.subTest(path=path):
                    root = self.root / language / namespace
                    root.mkdir(parents=True)
                    self.history = h = History(root)
                    self.output = root / "source.tar"
                    h.write(path, ORIGINAL)
                    h.base = h.commit()
                    h.merge({path: EDITED})
                    before = self.snapshot(h.repo)
                    source = self.compose()
                    self.assertEqual(source["paths"], [path])
                    self.assertEqual(candidate.validate_source(source), source)
                    self.assertEqual(source["candidateTree"], h.git("rev-parse", h.change + "^{tree}").decode())
                    with tarfile.open(self.output) as archive:
                        self.assertEqual(archive.extractfile(path).read(), EDITED.encode())
                        self.assertNotIn(path.lower(), archive.getnames())
                    self.assertEqual(self.snapshot(h.repo), before)

    def test_locale_path_aliases_are_refused_in_composition_and_receipts(self):
        self.history.merge({LOCALE: EDITED})
        source = self.compose()
        aliases = [
            "apps/web/i18n/locales/ar/FindWorkspace.json",
            "apps/web/i18n/locales/AR/findWorkspace.json",
            "apps/web/i18n/locales/fr/findWorkspace.json",
            "apps/Web/i18n/locales/ar/findWorkspace.json",
            "apps/web/i18n/locales/ar/findWorkspace.JSON",
            "apps/web/i18n/locales/ar/nested/findWorkspace.json",
            "apps/web/i18n/locales/ar/find.Workspace.json",
            "apps/web/i18n/locales/ar/findWorkspace.json/extra",
        ]
        for number, path in enumerate(aliases):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    candidate.validate_source({**source, "paths": [path]})
                root = self.root / str(number)
                root.mkdir()
                self.history = h = History(root)
                self.output = root / "source.tar"
                # Pin the spelling in Git even on a case-insensitive filesystem.
                old = h.git("hash-object", "-w", "--stdin", input=ORIGINAL.encode()).decode()
                h.git("update-index", "--add", "--cacheinfo", f"100644,{old},{path}")
                tree = h.git("write-tree").decode()
                h.base = h.git("commit-tree", tree, "-p", h.base, "-m", "alias base").decode()
                new = h.git("hash-object", "-w", "--stdin", input=EDITED.encode()).decode()
                h.git("update-index", "--cacheinfo", f"100644,{new},{path}")
                tree = h.git("write-tree").decode()
                side = h.git("commit-tree", tree, "-p", h.base, "-m", "reviewed alias").decode()
                h.change = h.git("commit-tree", tree, "-p", h.base, "-p", side,
                                 "-m", "alias merge").decode()
                self.refused()

    def test_camelcase_locale_eligibility_keeps_addition_preimage_and_whole_review_guards(self):
        path = "apps/web/i18n/locales/ar/findWorkspace.json"
        for scenario in ("addition", "preimage", "mixed"):
            with self.subTest(scenario=scenario):
                root = self.root / scenario
                root.mkdir()
                self.history = h = History(root)
                self.output = root / "source.tar"
                if scenario != "addition":
                    h.write(path, ORIGINAL)
                    h.base = h.commit()
                edits = {path: EDITED}
                if scenario == "mixed":
                    edits["README.md"] = "outside reviewed presentation scope\n"
                before = (lambda h: h.write(path, ORIGINAL.replace("Save", "Send"))) if scenario == "preimage" else None
                h.merge(edits, before=before)
                self.refused()

    def test_static_native_alignment_swap_with_existing_sfc_script(self):
        self.history.merge({PAGE: VUE.replace("text-start", "text-center")})
        self.assertEqual(self.compose()["paths"], [PAGE])

    def test_export_attributes_never_drop_or_substitute_bytes(self):
        h = self.history
        h.write(".gitattributes", "README.md export-ignore\napps/web/i18n/locales/ar/common.json export-subst\n")
        h.base = h.commit()
        h.merge({LOCALE: EDITED})
        self.compose()
        with tarfile.open(self.output) as archive:
            self.assertEqual(archive.extractfile("README.md").read(), b"base\n")
            self.assertEqual(archive.extractfile(LOCALE).read(), EDITED.encode())

    def test_refuses_non_merge_or_wrong_chain_or_stale_base(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        side = h.git("rev-parse", "reviewed").decode()
        for kwargs in ({"change": side}, {"main": side}, {"base": h.change},
                       {"base": h.base[:12]}, {"change": h.change.upper()}, {"main": "main"}):
            with self.subTest(kwargs=kwargs):
                self.refused(**kwargs)

    def test_refuses_partial_file_rebase_even_for_disjoint_translation_keys(self):
        h = self.history
        h.merge({LOCALE: EDITED.replace('"Save"', '"Send"')}, before=lambda h: h.write(LOCALE, ORIGINAL.replace('"Save"', '"Send"')))
        self.refused()

    def test_refuses_merge_resolution_or_omitted_pr_changes(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        h.write(LOCALE, EDITED.replace("أهلا", "Welcome"))
        h.git("add", "-A")
        h.git("commit", "--amend", "--no-edit", "-q")
        h.change = h.git("rev-parse", "HEAD").decode()
        self.refused()

    def test_refuses_noncanonical_tree_with_untracked_empty_directory(self):
        h = self.history
        empty = h.git("mktree", input=b"").decode()
        raw = h.git("ls-tree", h.base) + b"\n040000 tree " + empty.encode() + b"\tempty\n"
        tree = h.git("mktree", input=raw).decode()
        h.base = h.git("commit-tree", tree, "-p", h.base, "-m", "empty directory fixture").decode()
        h.git("reset", "--hard", h.base)
        h.merge({LOCALE: EDITED})
        self.refused()

    def test_long_pax_paths_and_git_tree_order_are_preserved(self):
        h = self.history
        long_path = "docs/" + "segment/" * 25 + "unicode-عربي.txt"
        for path in (long_path, "a.c", "a/z", "a0"):
            h.write(path, "kept\n")
        h.base = h.commit()
        h.merge({LOCALE: EDITED})
        source = self.compose()
        self.assertEqual(source["candidateTree"], h.git("rev-parse", h.change + "^{tree}").decode())
        with tarfile.open(self.output) as archive:
            self.assertEqual(archive.extractfile(long_path).read(), b"kept\n")

    def test_refuses_side_pr_edits_silently_removed_by_merge(self):
        root = self.root / "mixed"
        root.mkdir()
        self.history = h = History(root)
        h.merge({LOCALE: EDITED, "README.md": "unreviewed scope"})
        h.write("README.md", "base\n")
        h.git("add", "-A")
        h.git("commit", "--amend", "--no-edit", "-q")
        h.change = h.git("rev-parse", "HEAD").decode()
        self.refused()

    def test_refuses_mixed_or_new_or_deleted_or_renamed_files(self):
        scenarios = [
            ({LOCALE: EDITED, "README.md": "mixed"}, None),
            ({"apps/web/i18n/locales/ar/new.json": '{"title":"New"}'}, None),
            ({}, lambda h: (h.repo / LOCALE).unlink()),
            ({}, lambda h: (h.repo / LOCALE).rename(h.repo / "apps/web/i18n/locales/ar/renamed.json")),
        ]
        for number, (edits, edit) in enumerate(scenarios):
            with self.subTest(number=number):
                root = self.root / str(number)
                root.mkdir()
                self.history = History(root)
                self.history.merge(edits, edit=edit)
                self.refused()

    def test_refuses_executable_selected_file_and_mode_change(self):
        self.history.merge({LOCALE: EDITED}, edit=lambda h: (h.repo / LOCALE).chmod(0o755))
        self.refused()

    def test_refuses_any_base_symlink_or_gitlink(self):
        h = self.history
        (h.repo / "link").symlink_to("README.md")
        h.base = h.commit()
        h.merge({LOCALE: EDITED})
        self.refused()
        (h.repo / "link").unlink()
        h.git("add", "-A")
        h.git("update-index", "--add", "--cacheinfo", "160000," + h.base + ",submodule")
        h.git("commit", "-qm", "gitlink fixture")
        h.base = h.git("rev-parse", "HEAD").decode()
        h.git("branch", "-D", "reviewed")
        h.merge({LOCALE: ORIGINAL})
        self.refused()

    def test_refuses_duplicate_non_string_structural_or_unsafe_json_changes(self):
        invalid = [
            '{"title":"A","title":"B","nested":{"label":"Save","count":"{count}"}}',
            '{"title":7,"nested":{"label":"Save","count":"{count}"}}',
            '{"title":"A","nested":{"label":"Save","count":"{count}"},"added":"B"}',
            ORIGINAL.replace('"مرحبا"', '"<b>Title</b>"'),
            ORIGINAL.replace('"مرحبا"', '"Hello {user}"'),
            ORIGINAL.replace('"مرحبا"', '"@:other.title"'),
            ORIGINAL.replace('"مرحبا"', '"a | b"'),
            ORIGINAL.replace('"مرحبا"', '"a\\ncontrol"'),
            ORIGINAL.replace('"مرحبا"', '"a\\u202eb"'),
            ORIGINAL.replace('"{count}"', '"Changed"'),
            ORIGINAL.replace('"مرحبا"', '[]'),
        ]
        for number, text in enumerate(invalid):
            with self.subTest(number=number):
                root = self.root / str(number)
                root.mkdir()
                self.history = History(root)
                self.history.merge({LOCALE: text})
                self.refused()

    def test_refuses_vue_script_style_expression_binding_comment_or_class_expansion(self):
        invalid = [
            VUE.replace('"unchanged"', '"changed"'),
            VUE + '<style>div { color: red }</style>',
            VUE.replace('class="flex text-start gap-2"', ':class="`flex text-end gap-2`"'),
            VUE.replace("text-start", "text-end extra"),
            VUE.replace("text-start", "text-end text-center"),
            VUE.replace('<div ', '<div @click="run()" ').replace("text-start", "text-end"),
            VUE.replace('<div ', '<Widget ').replace('</div>', '</Widget>').replace("text-start", "text-end"),
            VUE.replace("{{ title }}", "{{ other }}").replace("text-start", "text-end"),
        ]
        for number, text in enumerate(invalid):
            with self.subTest(number=number):
                root = self.root / str(number)
                root.mkdir()
                self.history = History(root)
                self.history.merge({PAGE: text})
                self.refused()
        # A class-looking string in a comment is never an eligible attribute.
        h = self.history
        h.git("branch", "-D", "reviewed")
        h.write(PAGE, '<template><!-- <div class="text-start"> --></template>')
        h.base = h.commit()
        h.merge({PAGE: '<template><!-- <div class="text-end"> --></template>'})
        self.refused()

    def test_refuses_semantic_noop_and_change_budget(self):
        h = self.history
        h.merge({LOCALE: ORIGINAL.replace('", "nested"', '",  "nested"')})
        self.refused()
        h.git("branch", "-D", "reviewed")
        h.merge({LOCALE: EDITED.replace("أهلا", "أ" * 9000)})
        self.refused()

    def test_refuses_excess_paths_and_excess_distinct_string_edits(self):
        h = self.history
        paths = [f"apps/web/i18n/locales/en/part{number}.json" for number in range(5)]
        for path in paths:
            h.write(path, '{"title":"Before"}')
        h.base = h.commit()
        h.merge({path: '{"title":"After"}' for path in paths})
        self.refused()
        root = self.root / "many-strings"
        root.mkdir()
        self.history = h = History(root)
        h.write(LOCALE, json.dumps({f"key{number}": "Before" for number in range(33)}))
        h.base = h.commit()
        h.merge({LOCALE: json.dumps({f"key{number}": "After" for number in range(33)})})
        self.refused()

    def test_refuses_empty_merge_and_octopus_commit(self):
        h = self.history
        h.git("switch", "-qc", "reviewed")
        h.git("commit", "--allow-empty", "-qm", "empty PR")
        side = h.git("rev-parse", "HEAD").decode()
        h.git("switch", "-q", "main")
        h.git("merge", "--no-ff", "-qm", "empty merge", "reviewed")
        h.change = h.git("rev-parse", "HEAD").decode()
        self.refused()
        h.git("branch", "-D", "reviewed")
        h.merge({LOCALE: EDITED})
        tree = h.git("rev-parse", h.change + "^{tree}").decode()
        h.change = h.git("commit-tree", tree, "-p", h.parent, "-p", side,
                         "-p", h.git("rev-parse", "reviewed").decode(), "-m", "octopus").decode()
        self.refused()

    def test_existing_directives_components_and_dynamic_classes_never_qualify(self):
        originals = [
            '<template><div @click="save()" class="text-start">Title</div></template>',
            '<template><div :id="name" class="text-start">Title</div></template>',
            '<template><Card class="text-start">Title</Card></template>',
            '<template><div :class="\'text-start\'">Title</div></template>',
            '<template><!-- <div class="text-start"> --></template>',
            '<script setup>const css = \'class="text-start"\'</script><template><div /></template>',
        ]
        for number, text in enumerate(originals):
            with self.subTest(number=number):
                root = self.root / str(number)
                root.mkdir()
                self.history = History(root)
                self.history.write(PAGE, text)
                self.history.base = self.history.commit()
                self.history.merge({PAGE: text.replace("text-start", "text-end")})
                self.refused()

    def test_raw_text_and_inline_event_elements_never_qualify(self):
        originals = [
            '<template><textarea><div class="text-start"></div></textarea></template>',
            '<template><title><span class="text-start"></span></title></template>',
            '<template><div onclick="save()" class="text-start">Title</div></template>',
        ]
        for number, text in enumerate(originals):
            with self.subTest(number=number):
                root = self.root / str(number)
                root.mkdir()
                self.output = root / "source.tar"
                self.history = History(root)
                self.history.write(PAGE, text)
                self.history.base = self.history.commit()
                self.history.merge({PAGE: text.replace("text-start", "text-end")})
                self.refused()

    def test_malformed_repeated_sfc_blocks_are_refused_in_bounded_time(self):
        h = self.history
        malformed = "<script></script>" * 32 + "<div>missing template</div>"
        h.write(PAGE, malformed)
        h.base = h.commit()
        h.merge({PAGE: malformed + " "})
        try:
            result = subprocess.run([os.sys.executable, "-B", "-m", "deploy.ci.lib.web_candidate",
                                     "--repo", str(h.repo), "--base", h.base, "--change", h.change,
                                     "--main", h.change, "--output", str(self.output)], capture_output=True, timeout=3)
        except subprocess.TimeoutExpired:
            self.fail("malformed SFC exceeded its bounded refusal time")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertFalse(self.output.exists())

    def test_missing_unrelated_blob_leaves_no_archive_or_temporary_file(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        oid = h.git("rev-parse", h.base + ":README.md").decode()
        (h.repo / ".git/objects" / oid[:2] / oid[2:]).unlink()
        self.refused()
        self.assertEqual(list(self.root.glob(".web-candidate-*")), [])

    def test_configured_filters_hooks_and_environment_cannot_run_candidate_code(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        marker = self.root / "executed"
        h.git("config", "filter.untrusted.smudge", "touch " + str(marker))
        h.git("config", "core.fsmonitor", "touch " + str(marker))
        h.write(".gitattributes", "* filter=untrusted")
        (h.repo / ".git/hooks/post-checkout").write_text("#!/bin/sh\ntouch " + str(marker) + "\n")
        (h.repo / ".git/hooks/post-checkout").chmod(0o755)
        previous = os.environ.get("GIT_DIR")
        try:
            os.environ["GIT_DIR"] = str(self.root / "missing-git")
            self.compose()
        finally:
            if previous is None:
                os.environ.pop("GIT_DIR", None)
            else:
                os.environ["GIT_DIR"] = previous
        self.assertFalse(marker.exists())

    def test_refuses_replace_refs_grafts_and_shallow_history(self):
        h = self.history
        h.merge({LOCALE: EDITED}, before=lambda h: h.write("README.md", "prior"))
        h.git("replace", h.base, h.parent)
        self.refused()
        h.git("replace", "-d", h.base)
        (h.repo / ".git/info/grafts").write_text(h.change + "\n")
        self.refused()
        (h.repo / ".git/info/grafts").unlink()
        (h.repo / ".git/shallow").write_text(h.base + "\n")
        self.refused()

    def test_output_is_never_overwritten_even_when_validation_fails(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        self.output.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.compose()
        self.assertEqual(self.output.read_bytes(), b"keep")
        with self.assertRaises(ValueError):
            self.compose(base="bad")
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_strict_receipt_rejects_unknowns_unsorted_duplicate_or_unsafe_paths(self):
        self.history.merge({LOCALE: EDITED})
        source = self.compose()
        invalid = [None, [], {**source, "extra": 1}, {**source, "baseCommit": "main"},
                   {**source, "archiveSha256": "A" * 64}, {**source, "paths": []},
                   {**source, "paths": [LOCALE, LOCALE]}, {**source, "paths": ["../escape"]},
                   {**source, "paths": ["package-lock.json"]}, {**source, "paths": [LOCALE, PAGE]},
                   {**source, "baseCommit": source["changeCommit"]}]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    candidate.validate_source(value)

    def test_cli_emits_receipt_only_and_refuses_bad_input_without_details(self):
        h = self.history
        h.merge({LOCALE: EDITED})
        command = [os.sys.executable, "-B", "-m", "deploy.ci.lib.web_candidate", "--repo", str(h.repo),
                   "--base", h.base, "--change", h.change, "--main", h.change, "--output", str(self.output)]
        result = subprocess.run(command, capture_output=True, check=True)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(json.loads(result.stdout)["paths"], [LOCALE])
        result = subprocess.run(command, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertLess(len(result.stderr), 100)

    def test_cli_errors_do_not_echo_untrusted_arguments(self):
        result = subprocess.run([os.sys.executable, "-B", "-m", "deploy.ci.lib.web_candidate",
                                 "--unexpected", "sensitive-value-" * 1000], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertLess(len(result.stderr), 100)

    def test_receipt_surrogate_path_has_fixed_bounded_error(self):
        self.history.merge({LOCALE: EDITED})
        source = self.compose()
        source["paths"] = ["\ud800"]
        with self.assertRaises(ValueError) as error:
            candidate.validate_source(source)
        self.assertEqual(str(error.exception), "invalid source paths")


if __name__ == "__main__":
    unittest.main()
