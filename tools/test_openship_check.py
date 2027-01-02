"""Run the workflow's inline dispatcher against controlled, network-free boundaries."""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import socket
import tempfile
import textwrap
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/openship-check.yml'


class OpenshipCheckTest(unittest.TestCase):
    def setUp(self):
        self.workflow = WORKFLOW.read_text()
        block = self.workflow.split('        run: |\n', 1)[1]
        command = textwrap.dedent(block)
        self.assertTrue(command.startswith("python3 -I - <<'PY'\n"))
        self.assertTrue(command.endswith('\nPY\n'))
        self.source = command.split('\n', 1)[1].rsplit('\nPY\n', 1)[0]
        self.hook_id = 'iwh_' + 'h' * 16
        self.token = 't' * 32
        self.url = 'https://openship.liwanos.com/api/proxy/api/webhooks/incoming/' + self.hook_id
        self.job_ref = 'jrun_' + 'r' * 16
        self.environment = {
            'LIWAN_OPENSHIP_CHECK_URL': self.url,
            'LIWAN_OPENSHIP_CHECK_TOKEN': self.token,
            'GITHUB_REPOSITORY': 'tariiq222/liwan',
            'GITHUB_REF': 'refs/heads/main',
            'GITHUB_EVENT_NAME': 'workflow_dispatch',
            'GITHUB_RUN_ID': '12345',
            'GITHUB_RUN_ATTEMPT': '2',
            'GITHUB_SHA': 'a' * 40,
        }

    def dispatch(self, *, env=None, status=200, body=None, failure=None, failure_stage='request'):
        requests = []
        connections = []
        response_body = body if body is not None else json.dumps({
            'data': {'action': 'job', 'ref': self.job_ref},
        }).encode()
        class Response(io.BytesIO):
            def read(self, size=-1):
                if failure is not None and failure_stage == 'read':
                    raise failure
                return super().read(size)

        response = Response(response_body)
        response.status = status

        class Connection:
            def __init__(self, host, *, timeout):
                connections.append((host, timeout))

            def request(self, method, path, body=None, headers=None):
                requests.append((method, path, body, headers))
                if failure is not None and failure_stage == 'request':
                    raise failure

            def getresponse(self):
                if failure is not None and failure_stage == 'getresponse':
                    raise failure
                return response

            def close(self):
                pass

        output = io.StringIO()
        errors = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / 'summary.md'
            environment = {**self.environment, 'GITHUB_STEP_SUMMARY': str(summary), **(env or {})}
            with patch.dict(os.environ, environment, clear=True), \
                    patch.object(http.client, 'HTTPSConnection', Connection), \
                    patch.object(socket, 'create_connection', side_effect=AssertionError('Network forbidden')), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                try:
                    exec(compile(self.source, '<workflow-dispatch>', 'exec'), {'__name__': '__main__'})
                    code = 0
                except SystemExit as exc:
                    code = exc.code
            summary_text = summary.read_text() if summary.exists() else ''
        text = output.getvalue() + errors.getvalue() + summary_text
        for private in (self.token, self.url, self.hook_id, 'private-response-marker'):
            self.assertNotIn(private, text)
        return code, text, requests, connections

    def test_only_one_correlated_dispatch_receipt(self):
        code, text, requests, connections = self.dispatch()
        self.assertEqual(code, 0, text)
        self.assertEqual(connections, [('openship.liwanos.com', 15)])
        self.assertEqual(len(requests), 1)
        method, path, body, headers = requests[0]
        self.assertEqual(method, 'POST')
        self.assertEqual(path, '/api/proxy/api/webhooks/incoming/' + self.hook_id)
        self.assertEqual(body, b'')
        self.assertEqual(headers['Authorization'], 'Bearer ' + self.token)
        self.assertEqual(headers['User-Agent'], 'liwan-check/12345/2/' + 'a' * 40)
        receipt = json.loads(text)
        self.assertEqual(receipt, {
            'event': 'openship_check_dispatched', 'run_id': '12345',
            'run_attempt': '2', 'sha': 'a' * 40, 'job_run_ref': self.job_ref,
        })

    def test_url_is_exact_and_has_no_redirect_or_alternate_destination(self):
        urls = ('', self.url + '?q=1', self.url + '#fragment', self.url + '/',
                self.url.replace('https:', 'http:'), self.url.replace('.com/', '.com:443/'),
                self.url.replace('openship.', 'evil.'), self.url.replace('https://', 'https://user@'),
                self.url + '\n', self.url[:-1], self.url.replace('iwh_', 'other_'))
        for url in urls:
            with self.subTest(url=url):
                code, _, requests, connections = self.dispatch(env={'LIWAN_OPENSHIP_CHECK_URL': url})
                self.assertNotEqual(code, 0)
                self.assertEqual((requests, connections), ([], []))

    def test_missing_or_malformed_credentials_fail_before_connection(self):
        for token in ('', 'x' * 31, 'x' * 33, 'x' * 31 + '\n', 'x' * 31 + '+'):
            with self.subTest(length=len(token)):
                code, _, requests, connections = self.dispatch(env={'LIWAN_OPENSHIP_CHECK_TOKEN': token})
                self.assertNotEqual(code, 0)
                self.assertEqual((requests, connections), ([], []))

    def test_runtime_context_cannot_bypass_main_only_dispatch(self):
        bad = {'GITHUB_REPOSITORY': ('someone/liwan', ''),
               'GITHUB_REF': ('refs/heads/other', 'refs/pull/1/merge', ''),
               'GITHUB_EVENT_NAME': ('push', 'pull_request', ''),
               'GITHUB_RUN_ID': ('', '0', '123\n'),
               'GITHUB_RUN_ATTEMPT': ('', '-1', '2\n'),
               'GITHUB_SHA': ('', 'a' * 39, 'A' * 40, 'a' * 40 + '\n')}
        for name, values in bad.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    code, _, requests, connections = self.dispatch(env={name: value})
                    self.assertNotEqual(code, 0)
                    self.assertEqual((requests, connections), ([], []))

    def test_redirects_and_every_other_status_fail_without_retry(self):
        for status in (201, 202, 204, 301, 302, 307, 308, 400, 404, 500, 503):
            with self.subTest(status=status):
                code, _, requests, _ = self.dispatch(status=status, body=b'private-response-marker')
                self.assertNotEqual(code, 0)
                self.assertEqual(len(requests), 1)

    def test_only_job_envelope_with_validated_ref_is_a_receipt(self):
        bodies = (b'', b'private-response-marker', b'[]', b'null', b'{}',
                  b'{"data":null}', b'{"data":[]}', b'{"data":{"action":"deploy"}}',
                  json.dumps({'data': {'action': 'deploy', 'ref': self.job_ref}}).encode(),
                  b'{"data":{"action":"job"}}',
                  json.dumps({'data': {'action': 'job', 'ref': self.job_ref + '\n'}}).encode(),
                  json.dumps({'data': {'action': 'job', 'ref': 'other_' + 'r' * 16}}).encode(),
                  b'{"data":{"action":"job","ref":123}}', b'\xff',
                  json.dumps({'data': {'action': 'job', 'ref': self.job_ref}}).encode() + b' ' * 4096)
        for body in bodies:
            with self.subTest(body_length=len(body)):
                code, _, requests, _ = self.dispatch(body=body)
                self.assertNotEqual(code, 0)
                self.assertEqual(len(requests), 1)

    def test_transport_failures_are_sanitized_without_retry(self):
        for stage in ('request', 'getresponse', 'read'):
            for failure in (TimeoutError(self.url + self.token), OSError('private-response-marker')):
                with self.subTest(stage=stage, kind=type(failure).__name__):
                    code, _, requests, _ = self.dispatch(failure=failure, failure_stage=stage)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(len(requests), 1)

    def test_workflow_has_only_manual_main_context_and_minimal_authority(self):
        text = self.workflow
        self.assertIn('on:\n  workflow_dispatch:\n', text)
        trigger = text.split('on:\n', 1)[1].split('\npermissions:', 1)[0]
        self.assertEqual(trigger.strip(), 'workflow_dispatch:')
        self.assertIn('permissions: {}', text)
        self.assertIn('cancel-in-progress: false', text)
        self.assertIn('timeout-minutes: 2', text)
        self.assertIn("github.repository == 'tariiq222/liwan'", text)
        self.assertIn("github.ref == 'refs/heads/main'", text)
        self.assertIn("github.event_name == 'workflow_dispatch'", text)
        import re
        self.assertEqual(set(re.findall(r'secrets\.([A-Z_]+)', text)),
                         {'LIWAN_OPENSHIP_CHECK_URL', 'LIWAN_OPENSHIP_CHECK_TOKEN'})
        self.assertNotIn('uses:', text)
        self.assertNotIn('checkout', text)
        self.assertEqual(text.count('        run: |\n'), 1)


if __name__ == '__main__':
    unittest.main()
