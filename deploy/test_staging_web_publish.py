"""Offline authority/transport regressions for the dedicated web publisher."""
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from deploy.ci.lib import web_publish as publish


def environment():
    return {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "tariiq222/liwan",
            "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "workflow_dispatch",
            "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_SHA": "a" * 40,
            "GITHUB_RUN_ID": "100", "GITHUB_RUN_ATTEMPT": "1",
            "APPROVED_MAIN_SHA": "a" * 40, "APPROVED_CANDIDATE_TREE": "b" * 40}


def evidence():
    source = json.loads((Path(__file__).resolve().parents[1] / "deploy/ci/staging-web-source.json").read_text())
    source.update(mainCommit="a" * 40, candidateTree="b" * 40)
    return {"source": source, "checkoutCommit": "c" * 40,
            "mainCi": {"runId": 90, "attempt": 1, "jobsSha256": "d" * 64},
            "webCi": {"runId": 80, "attempt": 1, "jobsSha256": "e" * 64}}


class AuthorityCase(unittest.TestCase):
    def test_accepts_only_first_native_main_dispatch_and_exact_owner_inputs(self):
        self.assertEqual(publish.context(environment()), 100)
        for key, value in (("GITHUB_RUN_ATTEMPT", "2"), ("GITHUB_REF", "refs/tags/other"),
                           ("GITHUB_REPOSITORY", "fork/liwan"), ("GITHUB_EVENT_NAME", "push"),
                           ("APPROVED_MAIN_SHA", "0" * 40), ("APPROVED_CANDIDATE_TREE", ""),
                           ("RUNNER_ENVIRONMENT", "self-hosted"), ("GITHUB_RUN_ID", "9007199254740992")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                publish.context({**environment(), key: value})

    def test_evidence_binds_inputs_and_strict_ci_sequence(self):
        self.assertEqual(publish.check_evidence(evidence(), environment()), evidence())
        changes = [("source", "candidateTree", "f" * 40), ("source", "mainCommit", "f" * 40),
                   ("mainCi", "runId", 100), ("webCi", "runId", 90),
                   ("webCi", "attempt", True), ("mainCi", "jobsSha256", "not-a-hash")]
        for section, key, value in changes:
            mutated = evidence()
            mutated[section][key] = value
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                publish.check_evidence(mutated, environment())
        for extra in ({**evidence(), "extra": 1}, {**evidence(), "checkoutCommit": "oops"}):
            with self.assertRaises(ValueError):
                publish.check_evidence(extra, environment())

    def test_gate_refuses_mixed_plan_before_candidate_build(self):
        expected = evidence()
        expected["mainCi"]["jobsSha256"] = "f" * 64
        with patch.object(publish.web_evidence, "collect", return_value=evidence()), self.assertRaises(ValueError):
            publish.qualify(Path.cwd(), environment(), expected)

    def test_qualified_gate_is_exact(self):
        with patch.object(publish.web_evidence, "collect", return_value=evidence()) as collect:
            self.assertEqual(publish.qualify(Path.cwd(), environment(), evidence()), evidence())
            collect.assert_called_once()

    def test_duplicate_json_and_invalid_output_cannot_be_used(self):
        for raw in ('{"a":1,"a":2}', 'NaN', '[]'):
            with self.assertRaises(ValueError):
                publish.object_json(raw)


class RegistryCase(unittest.TestCase):
    def registry(self):
        registry = publish.Registry("synthetic-token", "actor")
        registry.request = Mock()
        registry.bearers = {"liwan-web": "synthetic-read-token", "liwan-release": "synthetic-read-token"}
        return registry

    def test_private_gate_refuses_missing_public_unknown_and_wrong_identity(self):
        for document in ({}, {"name": "liwan-web", "visibility": "public"},
                         {"name": "another", "visibility": "private"}):
            registry = self.registry()
            registry.request.return_value = (200, {}, json.dumps(document).encode())
            with self.assertRaises(ValueError):
                registry.require_private("liwan-web")
        registry = self.registry()
        registry.request.return_value = (200, {}, b'{"name":"liwan-web","visibility":"private"}')
        registry.require_private("liwan-web")

    def test_tag_absence_requires_unambiguous_registry_manifest_unknown(self):
        registry = self.registry()
        registry.request.return_value = (404, {}, b'{"errors":[{"code":"MANIFEST_UNKNOWN"}]}')
        self.assertIsNone(registry.manifest("liwan-web", "staging-web-100-amd64", absent=True))
        for status, body in ((401, b''), (404, b''), (302, b''),
                             (404, b'{"errors":[{"code":"DENIED"}]}')):
            registry.request.return_value = (status, {}, body)
            with self.assertRaises(ValueError):
                registry.manifest("liwan-web", "staging-web-100-amd64", absent=True)

    def test_manifest_checks_digest_header_and_bytes(self):
        registry = self.registry()
        raw = b'{"schemaVersion":2,"mediaType":"application/vnd.oci.image.manifest.v1+json"}'
        digest = 'sha256:' + hashlib.sha256(raw).hexdigest()
        registry.request.return_value = (200, {"docker-content-digest": digest}, raw)
        self.assertEqual(registry.manifest("liwan-web", "staging-web-100-amd64")[0], digest)
        registry.request.return_value = (200, {"docker-content-digest": "sha256:" + "f" * 64}, raw)
        with self.assertRaises(ValueError):
            registry.manifest("liwan-web", "staging-web-100-amd64")

    def test_registry_cannot_select_other_packages_or_tags(self):
        registry = self.registry()
        for package, tag in (("liwan-web-vendor", "staging-web-100-amd64"),
                             ("liwan-web", "latest"), ("liwan-release", "a" * 40)):
            with self.assertRaises(ValueError):
                registry.manifest(package, tag)
        registry.request.assert_not_called()

    def test_remote_config_binds_exact_platform_and_local_image_id(self):
        registry = self.registry()
        config = b'{"os":"linux","architecture":"amd64"}'
        image_id = "sha256:" + hashlib.sha256(config).hexdigest()
        registry.manifest = Mock(return_value=("sha256:" + "d" * 64, {"config": {"digest": image_id}, "layers": []}))
        registry.reader = Mock()
        registry.reader.image_identity.return_value = {"platform": "linux/amd64", "imageId": image_id}
        self.assertEqual(registry.image("liwan-web", "staging-web-100-amd64", "linux/amd64", image_id),
                         "ghcr.io/tariiq222/liwan-web@sha256:" + "d" * 64)
        for platform, identity in (("linux/arm64", image_id), ("linux/amd64", "sha256:" + "a" * 64)):
            with self.assertRaises(ValueError):
                registry.image("liwan-web", "staging-web-100-amd64", platform, identity)


class PublishCase(unittest.TestCase):
    def metadata(self, arch="amd64"):
        return {"evidence": evidence(), "platform": "linux/" + arch,
                "imageId": "sha256:" + ("1" if arch == "amd64" else "2") * 64,
                "image": "ghcr.io/tariiq222/liwan-web@sha256:" + ("3" if arch == "amd64" else "4") * 64,
                "tag": "staging-web-100-" + arch}

    def test_both_outputs_bind_same_exact_proof_and_distinct_platforms(self):
        amd, arm = self.metadata(), self.metadata("arm64")
        self.assertEqual(set(publish.check_outputs(amd, arm, evidence(), environment())),
                         {"linux/amd64", "linux/arm64"})
        for mutation in (self.metadata(), {**arm, "tag": "latest"},
                         {**arm, "evidence": {**evidence(), "checkoutCommit": "f" * 40}},
                         {**arm, "image": amd["image"]}, {**arm, "image": "ghcr.io/other/web@sha256:" + "4" * 64}):
            with self.assertRaises(ValueError):
                publish.check_outputs(amd, mutation, evidence(), environment())


    def test_successful_push_rereads_tag_and_immutable_digest_with_scanned_config(self):
        expected, env = evidence(), environment()
        build = {"evidence": expected, "platform": "linux/amd64", "imageId": "sha256:" + "1" * 64,
                 "alias": "liwan-web:staging-web-100-scanned"}
        registry, run = Mock(), Mock()
        registry.manifest.return_value = None
        registry.image.return_value = "ghcr.io/tariiq222/liwan-web@sha256:" + "3" * 64
        @contextmanager
        def logged_in(*args):
            yield run
        with tempfile.TemporaryDirectory() as temporary, patch.object(publish, "docker_login", logged_in), patch.object(publish, "native_platform", return_value="linux/amd64"), patch.object(publish, "inspect_image", return_value=(build["imageId"], "linux/amd64")):
            result = publish.publish_image(registry, Path(temporary), env, build, expected)
        self.assertEqual(result, self.metadata())
        self.assertEqual(run.call_args_list[-1].args[0], ["push", "ghcr.io/tariiq222/liwan-web:staging-web-100-amd64"])
        self.assertEqual(registry.image.call_args_list[0].args[1], "staging-web-100-amd64")
        self.assertEqual(registry.image.call_args_list[1].args[1], "sha256:" + "3" * 64)

    def test_scan_receipt_mismatch_blocks_all_registry_operations(self):
        build = {"evidence": evidence(), "platform": "linux/amd64", "imageId": "sha256:" + "1" * 64,
                 "alias": "liwan-web:staging-web-100-scanned"}
        registry = Mock()
        with tempfile.TemporaryDirectory() as temporary, patch.object(publish, "native_platform", return_value="linux/amd64"), patch.object(publish, "inspect_image", return_value=("sha256:" + "2" * 64, "linux/amd64")):
            with self.assertRaises(ValueError):
                publish.publish_image(registry, Path(temporary), environment(), build, evidence())
        self.assertEqual(registry.mock_calls, [])

    def test_ambiguous_push_is_never_retried(self):
        registry = Mock()
        registry.manifest.return_value = None
        run = Mock(side_effect=ValueError("ambiguous write"))
        with self.assertRaises(ValueError):
            publish.push_once(registry, "liwan-web", "staging-web-100-amd64", run)
        self.assertEqual(run.call_count, 1)

    def test_existing_tag_is_never_overwritten(self):
        registry, run = Mock(), Mock()
        registry.manifest.return_value = ("sha256:" + "a" * 64, {})
        with self.assertRaises(ValueError):
            publish.push_once(registry, "liwan-web", "staging-web-100-amd64", run)
        run.assert_not_called()

    def test_scan_must_succeed_before_receipt_and_identity_survives_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runner = Mock(side_effect=[b'', b'', ValueError("scan failed")])
            with patch.object(publish, "command", runner), patch.object(publish, "inspect_image", return_value=("sha256:" + "1" * 64, "linux/amd64")), patch.object(publish.platform, "machine", return_value="x86_64"), self.assertRaises(ValueError):
                publish.build_scan(root, environment(), evidence())
            self.assertEqual(runner.call_args.args[0], ["bash", "deploy/ci/image.sh"])
            self.assertFalse((root / "build.json").exists())


    def test_scanner_cannot_substitute_alias_and_still_emit_a_receipt(self):
        identity = "sha256:" + "1" * 64
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(publish, "command", return_value=b"") as runner, patch.object(publish, "inspect_image") as inspect, patch.object(publish.platform, "machine", return_value="x86_64"):
                inspect.side_effect = [(identity, "linux/amd64")] * 3 + [("sha256:" + "2" * 64, "linux/amd64")]
                with self.assertRaises(ValueError):
                    publish.build_scan(root, environment(), evidence())
                self.assertEqual(runner.call_args.args[0], ["bash", "deploy/ci/image.sh"])
                self.assertFalse((root / "build.json").exists())

    def test_child_environment_never_contains_credentials_or_controller_paths(self):
        source = {**environment(), "GH_TOKEN": "hidden", "LIWAN_STAGING_WEB_SIGNING_KEY": "hidden",
                  "ACTIONS_RUNTIME_TOKEN": "hidden", "PYTHONPATH": "candidate", "PGPASSWORD": "odoo"}
        clean = publish.child_environment(source)
        self.assertEqual(clean["PGPASSWORD"], "odoo")
        for key in ("GH_TOKEN", "LIWAN_STAGING_WEB_SIGNING_KEY", "ACTIONS_RUNTIME_TOKEN", "PYTHONPATH"):
            self.assertNotIn(key, clean)

    def test_carrier_uses_authenticated_shared_reader_and_exact_manifest_digest(self):
        registry = publish.Registry("synthetic-token", "actor")
        registry.reader = Mock()
        registry.reader.delivery.return_value = b"signed-document"
        digest = "sha256:" + "a" * 64
        registry.manifest = Mock(return_value=(digest, {}))
        self.assertEqual(registry.document("staging-web-100"), b"signed-document")
        registry.reader.delivery.assert_called_once_with(100, expected_digest=digest)


    def test_real_child_build_and_scan_get_exact_flags_and_no_secrets(self):
        catalog = Path("deploy/production-images.json").read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy/ci").mkdir(parents=True)
            (root / "deploy/production-images.json").write_bytes(catalog)
            (root / "bin").mkdir()
            docker = root / "bin/docker"
            docker.write_text("#!" + sys.executable + "\n" +
                "import json,os,sys\n" +
                "if sys.argv[1:3] == ['image','inspect']:\n" +
                " print(json.dumps([{'Id':'sha256:'+'1'*64,'Os':'linux','Architecture':'amd64'}]))\n" +
                "elif sys.argv[1] == 'build':\n" +
                " sys.stdout.write('x' * (9 * 1024 * 1024))\n")
            docker.chmod(0o755)
            (root / "deploy/ci/image.sh").write_text(
                'set -eu\n' +
                'test "$LIWAN_IMAGE_PREBUILT" = 1\n' +
                'test "$LIWAN_IMAGE_BLOCK_HIGH" = 1\n' +
                'test "$GITHUB_SHA" = ' + "a" * 40 + '\n' +
                'test -z "${GH_TOKEN:-}${ACTIONS_RUNTIME_TOKEN:-}${LIWAN_STAGING_WEB_SIGNING_KEY:-}${PYTHONPATH:-}"\n' +
                sys.executable + " -c 'import json,os,pathlib; pathlib.Path(\"scanner-env.json\").write_text(json.dumps(dict(os.environ)))'\n")
            env = {**environment(), "PATH": str(root / "bin") + os.pathsep + os.environ["PATH"],
                   "HOME": str(root), "GH_TOKEN": "synthetic-hidden", "ACTIONS_RUNTIME_TOKEN": "synthetic-hidden",
                   "LIWAN_STAGING_WEB_SIGNING_KEY": "synthetic-hidden", "PYTHONPATH": "untrusted"}
            before = Path.cwd()
            try:
                os.chdir(root)
                with patch.object(publish.platform, "machine", return_value="x86_64"):
                    result = publish.build_scan(root, env, evidence())
            finally:
                os.chdir(before)
            self.assertEqual(result["imageId"], "sha256:" + "1" * 64)
            received = json.loads((root / "scanner-env.json").read_text())
            self.assertEqual(received["GITHUB_SHA"], "a" * 40)
            self.assertEqual(received["LIWAN_IMAGE_BLOCK_HIGH"], "1")
            self.assertEqual(received["LIWAN_IMAGE_PREBUILT"], "1")
            self.assertFalse(any(key in received for key in ("GH_TOKEN", "ACTIONS_RUNTIME_TOKEN", "LIWAN_STAGING_WEB_SIGNING_KEY", "PYTHONPATH")))
            self.assertTrue((root / "build.json").is_file())

    def test_unknown_or_disabled_scan_flags_are_refused(self):
        for flag in ("LIWAN_IMAGE_PREBUILT", "LIWAN_IMAGE_BLOCK_HIGH"):
            for value in ("0", "", "true", "2"):
                with self.subTest(flag=flag, value=value), self.assertRaises(ValueError):
                    publish.child_environment({flag: value})

    def test_ci_tag_and_alias_must_still_name_exact_id_before_scan(self):
        identity = "sha256:" + "1" * 64
        with tempfile.TemporaryDirectory() as temporary:
            with patch.object(publish, "command") as runner, patch.object(publish, "inspect_image") as inspect, patch.object(publish.platform, "machine", return_value="x86_64"):
                inspect.side_effect = [(identity, "linux/amd64"), ("sha256:" + "2" * 64, "linux/amd64"), (identity, "linux/amd64")]
                with self.assertRaises(ValueError):
                    publish.build_scan(Path(temporary), environment(), evidence())
                self.assertFalse(any(call.args[0][:2] == ["bash", "deploy/ci/image.sh"] for call in runner.call_args_list))

    def test_pristine_workspace_qualifier_uses_actual_clean_git_scope_and_switch(self):
        from deploy.test_web_candidate import History, EDITED, LOCALE
        from deploy.test_web_evidence import run, jobs
        from deploy.ci.lib.web_candidate import compose_candidate
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            history = History(root)
            history.write("tools/ci_scope.py", "print('static')\n")
            history.write("tools/ci_stage_cache.py", "import json,sys\nprint(json.dumps({'stages':['static'],'matrices':{}}) if sys.argv[1]=='plan' else '{}')\n")
            for tool in ("odoo_shards", "app_isolation"):
                history.write("tools/" + tool + ".py", "print('{}')\n")
            history.base = history.commit()
            history.git("tag", "release/19.0.1.0.30", history.base)
            history.merge({LOCALE: EDITED}, before=lambda h: h.write("README.md", "prior main\n"))
            history.write("README.md", "current main\n")
            main = history.commit()
            pin = compose_candidate(history.repo, base=history.base, change=history.change, main=main, output=root / "source.tar")
            del pin["mainCommit"]
            env = {**environment(), "GITHUB_SHA": main, "APPROVED_MAIN_SHA": main,
                   "APPROVED_CANDIDATE_TREE": pin["candidateTree"], "GITHUB_WORKSPACE": str(history.repo), "GH_TOKEN": "synthetic-token"}
            gate = publish.web_evidence.ci_gate
            with patch.object(gate, "ROOT", history.repo):
                expected = gate.expected_jobs(main)
                main_run, web_run = run(3, "push"), run(2)
                main_run["head_sha"] = web_run["head_sha"] = main
                data = {
                    "actions/workflows/ci.yml": {"id": 91, "path": ".github/workflows/ci.yml", "state": "active"},
                    "git/ref/heads/main": {"ref": "refs/heads/main", "object": {"type": "commit", "sha": main}},
                    f"actions/workflows/ci.yml/runs?branch=main&head_sha={main}&per_page=100": {"total_count": 2, "workflow_runs": [main_run, web_run]},
                    "actions/runs/3/attempts/1": main_run, "actions/runs/2/attempts/1": web_run,
                    "actions/runs/3/attempts/1/jobs?per_page=100": jobs(main_run, expected=expected),
                    "actions/runs/2/attempts/1/jobs?per_page=100": jobs(web_run, True, expected),
                }
                with patch.object(publish.web_evidence, "Api", return_value=lambda endpoint: deepcopy(data[endpoint])), patch.object(publish.web_evidence.web_checkout, "load_source", return_value=pin):
                    result = publish.qualify(history.repo, env)
                self.assertEqual(history.git("rev-parse", "HEAD").decode(), result["checkoutCommit"])
                self.assertEqual(history.git("rev-parse", "HEAD^{tree}").decode(), pin["candidateTree"])
                self.assertEqual(result["mainCi"]["runId"], 3)
                self.assertEqual(result["webCi"]["runId"], 2)

    def test_workflow_serializes_target_and_protects_sign_and_wake_secrets(self):
        workflow = Path(".github/workflows/staging-web-publish.yml").read_text()
        self.assertIn("group: staging-web-internal-canary", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertNotIn("group: staging-web-publish-${{ github.run_id }}", workflow)
        self.assertIn("environment: staging-web", workflow)
        self.assertEqual(workflow.count('"$GITHUB_WORKSPACE/deploy/ci/lib/web_publish.py" qualify'), 4)
        self.assertNotIn('"$PUBLISH_ROOT/controller/deploy/ci/lib/web_publish.py" qualify', workflow)
        self.assertEqual(workflow.count("LIWAN_STAGING_WEB_SIGNING_KEY: ${{ secrets.LIWAN_STAGING_WEB_SIGNING_KEY }}"), 1)
        self.assertEqual(workflow.count("LIWAN_STAGING_WEB_HOOK_TOKEN: ${{ secrets.LIWAN_STAGING_WEB_HOOK_TOKEN }}"), 1)
        self.assertNotIn("secrets: inherit", workflow)
        self.assertEqual(workflow.count("persist-credentials: false"), 4)
        self.assertEqual(workflow.count("fetch-depth: 0"), 4)


class SigningCase(unittest.TestCase):
    def pins(self):
        expected = evidence()
        source = json.loads((Path(__file__).resolve().parents[1] / "deploy/ci/staging-web-source.json").read_text())
        expected["source"] = {**source, "mainCommit": "a" * 40}
        env = {**environment(), "PATH": os.environ["PATH"], "APPROVED_CANDIDATE_TREE": source["candidateTree"],
               "LIWAN_STAGING_WEB_AUDIENCE": "5" * 64}
        amd, arm = PublishCase().metadata(), PublishCase().metadata("arm64")
        amd["evidence"] = arm["evidence"] = expected
        images = publish.check_outputs(amd, arm, expected, env)
        return expected, env, amd, arm, images

    def temporary(self):
        temporary = tempfile.TemporaryDirectory(prefix="liwan-publisher-test-", dir=Path.home())
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        root.chmod(0o700)
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(root / "fixture.pem")],
                       check=True, capture_output=True, env={"PATH": os.environ["PATH"], "OPENSSL_CONF": os.devnull})
        pem = (root / "fixture.pem").read_text()
        (root / "fixture.pem").unlink()
        return root, pem

    def test_real_ephemeral_signer_removes_key_before_carrier_and_refuses_expiry(self):
        from deploy.release import web_delivery
        expected, env, amd, arm, images = self.pins()
        root, pem = self.temporary()
        with patch.dict(os.environ, {"LIWAN_STAGING_WEB_SIGNING_KEY": pem}), patch.object(publish, "verify_outputs", return_value=images):
            raw = publish.issue(root, env, expected, amd, arm, Mock())
            self.assertNotIn("LIWAN_STAGING_WEB_SIGNING_KEY", os.environ)
        self.assertFalse((root / "signing.pem").exists())
        self.assertEqual(publish.signed_document(root, env, expected, amd, arm), raw)
        payload = web_delivery.parse_delivery(raw)
        self.assertEqual(payload["runId"], 100)
        with patch.object(publish.time, "time", return_value=payload["expiresAt"]), self.assertRaises(ValueError):
            publish.signed_document(root, env, expected, amd, arm)

    def test_signing_failure_always_removes_exclusive_private_file(self):
        from deploy.release import web_delivery
        expected, env, amd, arm, images = self.pins()
        root, pem = self.temporary()
        with patch.dict(os.environ, {"LIWAN_STAGING_WEB_SIGNING_KEY": pem}), patch.object(publish, "verify_outputs", return_value=images), patch.object(web_delivery, "issue_delivery", side_effect=ValueError("synthetic refusal")):
            with self.assertRaises(ValueError):
                publish.issue(root, env, expected, amd, arm, Mock())
        self.assertFalse((root / "signing.pem").exists())
        self.assertFalse((root / "staging-web.json").exists())


    def test_preexisting_key_is_never_overwritten_or_deleted(self):
        expected, env, amd, arm, images = self.pins()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "signing.pem").write_text("existing-test-file")
            with patch.dict(os.environ, {"LIWAN_STAGING_WEB_SIGNING_KEY": "synthetic-key"}), patch.object(publish, "verify_outputs", return_value=images):
                with self.assertRaises(FileExistsError):
                    publish.issue(root, env, expected, amd, arm, Mock())
            self.assertEqual((root / "signing.pem").read_text(), "existing-test-file")

    def test_carrier_refuses_unverified_or_changed_signed_document_before_any_registry_push(self):
        expected, env, amd, arm, images = self.pins()
        registry = Mock()
        with tempfile.TemporaryDirectory() as temporary, patch.object(publish, "signed_document", side_effect=ValueError("signature refused")), patch.object(publish, "command") as runner:
            with self.assertRaises(ValueError):
                publish.publish_carrier(Path(temporary), env, expected, amd, arm, registry)
            runner.assert_not_called()
            registry.require_private.assert_not_called()


class HookCase(unittest.TestCase):
    def test_hook_is_one_fixed_origin_post_and_returns_only_job_ref(self):
        transport = Mock(return_value=(200, {}, b'{"data":{"action":"job","ref":"jrun_abcdefghijklmnop"}}'))
        env = {**environment(), "LIWAN_STAGING_WEB_HOOK_URL": "https://openship.liwanos.com/api/proxy/api/webhooks/incoming/iwh_abcdefghijklmnop",
               "LIWAN_STAGING_WEB_HOOK_TOKEN": "x" * 32}
        self.assertEqual(publish.wake(env, transport), "jrun_abcdefghijklmnop")
        self.assertEqual(transport.call_count, 1)
        self.assertEqual(transport.call_args.args[:3], ("openship.liwanos.com", "POST", "/api/proxy/api/webhooks/incoming/iwh_abcdefghijklmnop"))
        self.assertEqual(transport.call_args.kwargs["body"], b'')

    def test_hook_rejects_wrong_origin_bad_credential_redirect_or_ambiguous_response_without_retry(self):
        env = {**environment(), "LIWAN_STAGING_WEB_HOOK_URL": "https://openship.liwanos.com/api/proxy/api/webhooks/incoming/iwh_abcdefghijklmnop",
               "LIWAN_STAGING_WEB_HOOK_TOKEN": "x" * 32}
        for key, value in (("LIWAN_STAGING_WEB_HOOK_URL", "https://evil.invalid/hook"),
                           ("LIWAN_STAGING_WEB_HOOK_TOKEN", "x\n")):
            transport = Mock()
            with self.assertRaises(ValueError):
                publish.wake({**env, key: value}, transport)
            transport.assert_not_called()
        for status, body in ((302, b''), (500, b''), (200, b'{}'), (200, b'x' * 4097)):
            transport = Mock(return_value=(status, {}, body))
            with self.assertRaises(ValueError):
                publish.wake(env, transport)
            self.assertEqual(transport.call_count, 1)


if __name__ == "__main__":
    unittest.main()
