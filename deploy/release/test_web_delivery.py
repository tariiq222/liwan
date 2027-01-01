"""Operational envelope tests use only disposable local keys, never host roles."""
from __future__ import annotations

import base64
import copy
import importlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from deploy.ci.lib.web_checkout import load_source
from deploy.release import proof


class WebDelivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory(prefix='liwan-web-delivery-test-')
        cls.root = Path(cls.scratch.name).resolve()
        cls.root.chmod(0o700)
        cls.private, cls.public = cls.root / 'private.pem', cls.root / 'public.pem'
        cls.other_private, cls.other_public = cls.root / 'other.pem', cls.root / 'other-public.pem'
        for private, public in ((cls.private, cls.public), (cls.other_private, cls.other_public)):
            cls.openssl('genpkey', '-algorithm', 'ED25519', '-out', str(private))
            cls.openssl('pkey', '-in', str(private), '-pubout', '-out', str(public))
            private.chmod(0o600)
            public.chmod(0o644)
        cls.rsa = cls.root / 'rsa.pem'
        cls.openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048', '-out', str(cls.rsa))
        cls.rsa.chmod(0o600)

    @classmethod
    def tearDownClass(cls):
        cls.scratch.cleanup()

    @staticmethod
    def openssl(*arguments):
        return subprocess.run(['openssl', *arguments], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=10, check=True)

    def setUp(self):
        self.evidence = {'source': {**load_source(), 'mainCommit': 'a' * 40},
                         'checkoutCommit': 'b' * 40,
                         'mainCi': {'runId': 102, 'attempt': 1, 'jobsSha256': 'c' * 64},
                         'webCi': {'runId': 101, 'attempt': 1, 'jobsSha256': 'd' * 64}}
        self.images = {'linux/amd64': 'ghcr.io/tariiq222/liwan-web@sha256:' + '1' * 64,
                       'linux/arm64': 'ghcr.io/tariiq222/liwan-web@sha256:' + '2' * 64}
        self.audience = 'e' * 64
        self.run_id, self.issued_at = 103, 1_800_000_000

    def api(self):
        try:
            return importlib.import_module('deploy.release.web_delivery')
        except ModuleNotFoundError:
            self.fail('operational staging web envelope is missing')

    def issue(self, **changes):
        arguments = dict(evidence=self.evidence, images=self.images, audience=self.audience,
                         run_id=self.run_id, issued_at=self.issued_at, private_key=self.private)
        arguments.update(changes)
        return self.api().issue_delivery(**arguments)

    def verify(self, raw, **changes):
        arguments = dict(public_key=self.public, expected_evidence=self.evidence,
                         expected_images=self.images, audience=self.audience,
                         run_id=self.run_id, now=self.issued_at)
        arguments.update(changes)
        return self.api().verify_delivery(raw, **arguments)

    def signed(self, payload, private=None):
        def run(argv, check=True):
            result = subprocess.run(argv, capture_output=True, timeout=5, check=check)
            return result.returncode, ''
        return proof.sign(payload, private or self.private, run=run)

    def rejected_payload(self, mutate):
        payload = json.loads(self.issue())['payload']
        mutate(payload)
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.verify(self.signed(payload))

    def test_round_trip_binds_exact_evidence_images_and_domain(self):
        raw = self.issue()
        document = json.loads(raw)
        expected = {'kind': 'liwan.staging-web.v1', 'environment': 'staging',
                    'target': 'internal-canary', 'audience': self.audience, 'runId': 103,
                    'issuedAt': 1_800_000_000, 'expiresAt': 1_800_000_900,
                    'evidence': self.evidence, 'images': self.images}
        self.assertEqual(self.verify(raw), expected)
        self.assertEqual(self.api().parse_delivery(raw), expected)
        self.assertEqual(set(document), {'contract', 'payload', 'signature'})
        self.assertEqual(document['contract'], 1)
        self.assertEqual(raw, proof.canonical(document))
        self.assertEqual(len(base64.b64decode(document['signature'])), 64)

    def test_issued_signature_interoperates_with_openssl(self):
        document = json.loads(self.issue())
        message, signature = self.root / 'message', self.root / 'signature'
        message.write_bytes(proof.canonical(document['payload']))
        signature.write_bytes(base64.b64decode(document['signature']))
        self.openssl('pkeyutl', '-verify', '-pubin', '-inkey', str(self.public), '-rawin',
                     '-in', str(message), '-sigfile', str(signature))

    def test_verifies_independently_signed_payload(self):
        payload = json.loads(self.issue())['payload']
        self.assertEqual(self.verify(self.signed(payload)), payload)

    def test_parse_is_untrusted_and_never_verifies_or_opens_a_key(self):
        document = json.loads(self.issue())
        document['signature'] = base64.b64encode(b'\0' * 64).decode()
        raw = proof.canonical(document)
        self.assertEqual(self.api().parse_delivery(raw), document['payload'])
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.verify(raw)

    def test_refuses_wrong_independent_evidence_or_image_pins(self):
        raw = self.issue()
        other_evidence = copy.deepcopy(self.evidence)
        other_evidence['mainCi']['jobsSha256'] = 'f' * 64
        for changes in ({'expected_evidence': other_evidence},
                        {'expected_images': {**self.images, 'linux/arm64': self.images['linux/arm64'][:-1] + '3'}},
                        {'audience': 'f' * 64}, {'run_id': 104}, {'public_key': self.other_public}):
            with self.subTest(changes=tuple(changes)):
                with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                    self.verify(raw, **changes)

    def test_refuses_lab_whole_release_foreign_and_omitted_payloads(self):
        for kind in ('liwan.web-qualification.lab.v1', 'liwan.release.v1', 'foreign'):
            with self.subTest(kind=kind):
                self.rejected_payload(lambda p: p.update(kind=kind))
        for field in ('kind', 'target', 'evidence', 'audience'):
            with self.subTest(field=field):
                self.rejected_payload(lambda p: p.pop(field))
        full = {'tag': 'release/19.0.1.0.30', 'commit': 'a' * 40,
                'releaseDocumentDigest': 'b' * 64, 'environment': 'staging', 'at': 'now'}
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.verify(self.signed(full))

    def test_refuses_target_environment_and_extra_payload_fields(self):
        for update in ({'target': 'all'}, {'environment': 'production'}, {'tenant': 'tenant_a'}):
            self.rejected_payload(lambda p: p.update(update))

    def test_refuses_noncanonical_duplicate_extra_and_ambiguous_json(self):
        raw = self.issue()
        document = json.loads(raw)
        invalid = [raw + b'\n', b' ' + raw, json.dumps(document).encode(),
                   raw.replace(b'"contract":1', b'"contract":1,"contract":1'),
                   raw.replace(b'"attempt":1', b'"attempt":1,"attempt":1', 1),
                   raw.replace(b'"runId":103', b'"runId":103.0'),
                   raw.replace(b'"runId":103', b'"runId":NaN'), b'\xff', b'[]', b'{}', b'']
        document['extra'] = 'credential-shaped text must not escape'
        invalid.append(proof.canonical(document))
        document.pop('extra')
        document['contract'] = True
        invalid.append(proof.canonical(document))
        invalid.append(b'[' * 1200 + b']' * 1200)
        invalid.append(b' ' * (32768 + 1))
        for candidate in invalid:
            with self.subTest(length=len(candidate)):
                with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                    self.api().parse_delivery(candidate)

    def test_refuses_malformed_signature_encoding_or_length(self):
        document = json.loads(self.issue())
        for signature in ('', '!' * 88, base64.b64encode(b'x' * 63).decode(),
                          base64.b64encode(b'x' * 65).decode(), document['signature'] + '\n'):
            document['signature'] = signature
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.api().parse_delivery(proof.canonical(document))

    def test_time_window_is_exact_and_exclusive_at_expiry(self):
        raw = self.issue()
        self.verify(raw, now=self.issued_at + 899)
        for now in (self.issued_at - 1, self.issued_at + 900, True, 0, 2 ** 53):
            with self.subTest(now=now):
                with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                    self.verify(raw, now=now)
        for delta in (0, 899, 901):
            self.rejected_payload(lambda p: p.update(expiresAt=p['issuedAt'] + delta))
        for issued in (True, 0, -1, 2 ** 53 - 900, 1.5):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(issued_at=issued)

    def test_refuses_invalid_or_replayed_publication_ids_and_audience(self):
        for run_id in (True, 0, -1, 101, 102, 2 ** 53, '103'):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(run_id=run_id)
        for audience in ('0' * 64, 'E' * 64, 'e' * 63, 'tenant_a', None):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(audience=audience)

    def test_refuses_partial_identical_wrong_repository_and_unrelated_images(self):
        invalid = [{key: value for key, value in self.images.items() if key != 'linux/arm64'},
                   {**self.images, 'linux/arm64': self.images['linux/amd64']},
                   {**self.images, 'extra': self.images['linux/arm64']},
                   {**self.images, 'linux/arm64': 'sha256:' + '2' * 64},
                   {**self.images, 'linux/arm64': self.images['linux/arm64'].replace('liwan-web', 'liwan-odoo')},
                   {**self.images, 'linux/arm64': self.images['linux/arm64'].upper()}]
        for images in invalid:
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(images=images)

    def test_refuses_unreviewed_source_even_when_both_callers_supply_it(self):
        for field, value in (('paths', ['apps/web/i18n/locales/ar/common.json']),
                             ('archiveSha256', 'a' * 64), ('baseCommit', 'c' * 40),
                             ('mainCommit', 'x' * 40), ('candidateTree', 'd' * 40)):
            evidence = copy.deepcopy(self.evidence)
            evidence['source'][field] = value
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                    self.issue(evidence=evidence)

    def test_refuses_incomplete_mixed_or_out_of_order_ci_evidence(self):
        mutations = [lambda e: e.pop('checkoutCommit'), lambda e: e.update(extra=True),
                     lambda e: e.update(checkoutCommit='x' * 40),
                     lambda e: e['mainCi'].update(extra=1),
                     lambda e: e['webCi'].update(runId=102),
                     lambda e: e['webCi'].update(runId=104),
                     lambda e: e['mainCi'].update(runId=103),
                     lambda e: e['mainCi'].update(attempt=True),
                     lambda e: e['mainCi'].update(attempt=0),
                     lambda e: e['mainCi'].update(attempt=2 ** 53),
                     lambda e: e['mainCi'].update(jobsSha256='a' * 63),
                     lambda e: e['mainCi'].update(jobsSha256=e['webCi']['jobsSha256'])]
        for mutate in mutations:
            evidence = copy.deepcopy(self.evidence)
            mutate(evidence)
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(evidence=evidence)

    def test_rejects_public_private_role_confusion_rsa_and_untrusted_keys(self):
        for private in (self.public, self.rsa, str(self.private), self.root / 'missing'):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(private_key=private)
        raw = self.issue()
        for public in (self.private, str(self.public), self.root / 'missing'):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.verify(raw, public_key=public)
        link = self.root / 'key-link'
        link.symlink_to(self.private)
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.issue(private_key=link)
        self.private.chmod(0o640)
        try:
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue()
        finally:
            self.private.chmod(0o600)
        self.root.chmod(0o770)
        try:
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.verify(raw)
        finally:
            self.root.chmod(0o700)

    def test_refuses_oversized_multiple_and_wrong_type_key_material(self):
        raw = self.issue()
        key = self.root / 'bad-key.pem'
        for content in (b'x' * 4097, self.public.read_bytes() * 2, b'do not disclose this value'):
            key.write_bytes(content)
            key.chmod(0o600)
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.verify(raw, public_key=key)
        rsa_public = self.root / 'rsa-public.pem'
        self.openssl('pkey', '-in', str(self.rsa), '-pubout', '-out', str(rsa_public))
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.verify(raw, public_key=rsa_public)

    def test_verifies_matching_retry_identity_but_refuses_mixed_attempt_pins(self):
        self.evidence['mainCi']['attempt'] = 2
        self.evidence['webCi']['attempt'] = 3
        raw = self.issue()
        self.assertEqual(self.verify(raw)['evidence'], self.evidence)
        independent = copy.deepcopy(self.evidence)
        independent['webCi']['attempt'] = 2
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.verify(raw, expected_evidence=independent)

    def test_inputs_and_outputs_are_detached_from_mutable_caller_pins(self):
        raw = self.issue()
        payload = self.api().parse_delivery(raw)
        self.evidence['mainCi']['attempt'] = 2
        payload['images']['linux/amd64'] = 'changed'
        parsed = self.api().parse_delivery(raw)
        self.assertEqual(parsed['evidence']['mainCi']['attempt'], 1)
        self.assertEqual(parsed['images']['linux/amd64'],
                         'ghcr.io/tariiq222/liwan-web@sha256:' + '1' * 64)
        with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
            self.verify(raw)

    def test_refuses_non_json_caller_values_and_unbounded_nested_values(self):
        for evidence in (None, [], {'source': object()}, {'source': float('nan')},
                         {'source': {'x': 'x' * 32769}}):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$'):
                self.issue(evidence=evidence)

    def test_failures_never_expose_input_path_key_or_subprocess_text(self):
        # A failed real process has no useful result; inject only its exceptional transport boundary.
        with patch('subprocess.run', side_effect=OSError('credential-data-never-show')):
            with self.assertRaisesRegex(ValueError, '^web_delivery_invalid$') as raised:
                self.issue()
        self.assertNotIn('credential-data', str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)


if __name__ == '__main__':
    unittest.main()
