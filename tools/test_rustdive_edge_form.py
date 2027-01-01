"""Exercise form-pilot guards without launching a browser or sending input."""
from contextlib import ExitStack
from http.client import HTTPConnection
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

PILOT = runpy.run_path(str(Path(__file__).with_name('rustdive_edge_form.py')))
RUNNER = {'GITHUB_ACTIONS': 'true', 'CI': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'Windows'}
SERVER = {**RUNNER, 'RUNNER_ARCH': 'X64', 'ImageOS': 'win22'}
CLIENT = {**RUNNER, 'RUNNER_ARCH': 'ARM64', 'ImageOS': 'win11-vs2026-arm64'}


class EdgeFormHostTests(unittest.TestCase):
    def test_admit_only_explicit_matching_runner_and_actual_system(self):
        qualify = PILOT['qualify_runner']
        client = SimpleNamespace(build=26200, product_type=1)
        server = SimpleNamespace(build=20348, product_type=3)
        self.assertEqual(qualify('windows-11-arm', CLIENT, client, 'ARM64'),
                         {'runner_label': 'windows-11-arm', 'image': 'win11-vs2026-arm64',
                          'architecture': 'ARM64', 'product_type': 1, 'windows_build': 26200})
        self.assertEqual(qualify('windows-2022', SERVER, server, 'AMD64')['product_type'], 3)
        for request, env, version, machine in (
            ('windows-11-arm', SERVER, client, 'ARM64'), ('windows-2022', CLIENT, server, 'AMD64'),
            ('windows-11-arm', CLIENT, server, 'ARM64'), ('windows-11-arm', CLIENT, client, 'AMD64'),
            ('windows-11-arm', {**CLIENT, 'RUNNER_ENVIRONMENT': 'self-hosted'}, client, 'ARM64'),
            ('windows-11-arm', {**CLIENT, 'GITHUB_ACTIONS': 'false'}, client, 'ARM64'),
            ('windows-11-arm', {**CLIENT, 'ImageOS': 'unreviewed-image'}, client, 'ARM64'),
        ):
            with self.subTest(request=request, env=env, version=version, machine=machine):
                with self.assertRaises(PILOT['Refusal']):
                    qualify(request, env, version, machine)


class GxFormFixtureTests(unittest.TestCase):
    def test_title_requires_a_nonce_anchored_form_receipt(self):
        token = 'RD089-' + 'b' * 24
        exact = token + '-DI01-S0R0C0N0'
        parse = PILOT['decode_title']
        for suffix in ('', ' - Microsoft Edge', ' — \u200eOpera GX'):
            self.assertEqual(parse(exact + suffix, token)[0], suffix)
        self.assertEqual(parse(exact, token)[1], {
            'value': 'default', 'focus': 'field', 'all_selected': False, 'visible': True,
            'submissions': 0, 'resets': 0, 'csp_violations': 0, 'resource_requests': 0,
        })
        self.assertIsNone(parse('wrong ' + exact, token))
        self.assertIsNone(parse(exact + ' -- ' + token, token))

    def test_loopback_serves_only_the_nonce_page_with_no_script_network_channel(self):
        token = 'RD089-' + 'a' * 24
        with PILOT['LoopbackForm'](token) as fixture:
            connection = HTTPConnection('127.0.0.1', fixture.server.server_port, timeout=3)
            self.addCleanup(connection.close)
            connection.request('GET', fixture.paths[1])
            with connection.getresponse() as reply:
                self.assertEqual(reply.status, 200)
                self.assertIn("connect-src 'none'", reply.headers['Content-Security-Policy'])
                self.assertIn(fixture.url(1).encode('ascii'), reply.read())
            for method, path in (('GET', '/page2.html'), ('GET', '/challenge'), ('POST', '/receipt')):
                connection.request(method, fixture.prefix + path, headers={'Origin': fixture.origin})
                with connection.getresponse() as reply:
                    self.assertEqual(reply.status, 404)
                    reply.read()
            self.assertEqual(fixture.snapshot(), (None, [1]))


class DraftFormTests(unittest.TestCase):
    token = 'RDDRAFT-' + 'a' * 24

    def test_draft_gx_document_has_fixed_independent_expected_text_and_no_receipt_endpoint(self):
        with PILOT['LoopbackForm'](self.token, draft_pilot=True) as fixture:
            connection = HTTPConnection('127.0.0.1', fixture.server.server_port, timeout=3)
            self.addCleanup(connection.close)
            connection.request('GET', fixture.paths[1])
            with connection.getresponse() as reply:
                self.assertEqual(reply.status, 200)
                self.assertIn("connect-src 'none'", reply.headers['Content-Security-Policy'])
                html = reply.read().decode('ascii')
            for marker in (fixture.url(1), "form-action 'none'", 'K${enters}P${documentId}',
                           'field.value === "Preserve JSONDecodeError in the report and fix the JSON syntax."'):
                self.assertIn(marker, html)
            connection.request('POST', fixture.prefix + '/receipt', headers={'Origin': fixture.origin})
            with connection.getresponse() as reply:
                self.assertEqual(reply.status, 404)
                reply.read()
            self.assertEqual(fixture.snapshot(), (None, [1]))

    def test_unsupported_binary_refuses_before_desktop_preflight_or_browser_launch(self):
        run = PILOT['run']
        exe = Path(__file__).resolve()  # Existence check only; all process entry points are mocked.
        options = PILOT['parse_args'](['--draft-pilot', '--browser', 'opera-gx', '--exe', str(exe),
                                       '--scratch', str(exe.parent)])
        old_help = b'Usage: deskdive draft [OPTIONS]\r\n      --context-stdin\r\n      --for-staging-other\r\n'
        execution, observations = {'actions': []}, []
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as servers, \
                patch.dict(run.__globals__['SHARED'], {'safe_env': Mock(return_value={})}), \
                patch.object(subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=old_help)) as probe, \
                patch.object(subprocess, 'Popen') as launch, patch.object(runpy, 'run_path') as preflight:
            with self.assertRaisesRegex(PILOT['Refusal'], '^draft_for_staging_unsupported$'):
                run(options, Path(tmp), execution, observations, servers)
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(probe.call_args.args[0], [str(exe), 'draft', '--help'])
            self.assertEqual(probe.call_args.kwargs['stdin'], subprocess.DEVNULL)
            launch.assert_not_called()
            preflight.assert_not_called()
            self.assertEqual(execution['actions'], [])
            self.assertEqual(observations, [])
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_capability_probe_accepts_the_exact_help_option(self):
        help_text = b'Usage: deskdive draft [OPTIONS]\r\n      --for-staging  Require a single line\r\n'
        with patch.object(subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=help_text)):
            PILOT['require_draft_support'](Path('deskdive.exe'), Path('.'), {})

    def test_draft_receipt_is_mode_bound_and_rejects_adverse_events_or_reloaded_document(self):
        clean = self.token + '-EI01-S0R0C0N0K0P0123456789abcdef'
        decode = PILOT['decode_title']
        self.assertEqual(decode(clean + ' — \u200eOpera GX', self.token)[1]['value'], 'edited')
        self.assertIsNone(decode(clean.split('K0')[0], self.token))
        self.assertIsNone(decode(clean + ' — ' + self.token, self.token))
        self.assertIsNone(decode(clean.replace('P0123456789abcdef', ''), self.token))
        binding = PILOT['Binding'](SimpleNamespace(pid=41, poll=lambda: None), self.token, {}, 'opera-gx', lambda: True)
        foreground = {'hwnd': 17, 'pid': 41, 'title': clean}
        with patch.dict(PILOT['Binding'].sample.__globals__['SHARED'], {'foreground': lambda: foreground}):
            self.assertEqual(binding.wait('edited', 'field', 0, False)[1]['enter_keydowns'], 0)
            for original, changed, reason in (
                ('S0', 'S1', 'form_submission_or_page_resource_detected'),
                ('R0', 'R1', 'unexpected_native_reset_event'),
                ('C0', 'C1', 'form_submission_or_page_resource_detected'),
                ('N0', 'N1', 'form_submission_or_page_resource_detected'),
                ('K0', 'K1', 'unexpected_enter_keydown'),
                ('0123456789abcdef', '123456789abcdef0', 'owned_draft_document_changed'),
            ):
                with self.subTest(reason=reason, changed=changed):
                    foreground['title'] = clean.replace(original, changed)
                    with self.assertRaisesRegex(PILOT['Refusal'], '^' + reason + '$'):
                        binding.assert_exact(clean)

    def test_draft_action_receipt_requires_structured_native_success_without_replay_or_images(self):
        accepts = PILOT['draft_action_accepted']
        good = {'status': 'verified', 'verdict': {'confirmed': {'reason': 'changed'}}}
        self.assertTrue(accepts(good, {'structuredContent': good, 'isError': False, 'content': []}))
        for result, extra in (
            (good, {'isError': True}), (good, {'isError': None}), (good, {'structuredContent': None}),
            (good, {'content': [{'type': 'image'}]}), ({**good, 'status': 'planned'}, {}),
            ({**good, 'fallback': True}, {}), ({**good, 'replayed': True}, {}),
            ({**good, 'verdict': {'contradicted': {'reason': 'wrong'}}}, {}),
        ):
            with self.subTest(result=result, extra=extra):
                self.assertFalse(accepts(result, {'structuredContent': result, 'isError': False,
                                                 'content': [], **extra}))

    def test_ambiguous_draft_dispatch_cannot_be_replayed_or_continued(self):
        clean = self.token + '-DI01-S0R0C0N0K0P0123456789abcdef'
        binding = PILOT['Binding'](SimpleNamespace(pid=41, poll=lambda: None), self.token, {}, 'edge', lambda: True)
        foreground = {'hwnd': 17, 'pid': 41, 'title': clean}
        semantic = {'semantic': {'window': {'id': '0x11', 'process_id': 41}}}
        mcp = Mock()
        mcp.tool.side_effect = [(semantic, {'isError': False, 'structuredContent': semantic, 'content': []}),
                               RuntimeError('ambiguous dispatch')]
        log = []
        selection = {'key': {'chord': ['Ctrl', 'a']}}
        with patch.dict(PILOT['Binding'].sample.__globals__['SHARED'], {'foreground': lambda: foreground}):
            binding.wait('default', 'field', 0, False)
            with self.assertRaisesRegex(PILOT['Refusal'], '^unexpected_draft_action$'):
                binding.act(mcp, clean, {'key': {'chord': ['Enter']}}, 'select_input_text', log)
            with self.assertRaisesRegex(RuntimeError, '^ambiguous dispatch$'):
                binding.act(mcp, clean, selection, 'select_input_text', log)
            with self.assertRaisesRegex(PILOT['Refusal'], '^unexpected_draft_action$'):
                binding.act(mcp, clean, selection, 'select_input_text', log)
            with self.assertRaisesRegex(PILOT['Refusal'], '^unexpected_draft_action$'):
                binding.act(mcp, clean, {'text': PILOT['DRAFT_LITERAL']}, 'replace_with_literal', log)
        self.assertEqual(log, [{'action': 'select_input_text', 'owned_observer': True, 'reply_accepted': False}])
        self.assertEqual(mcp.tool.call_args_list, [
            call('desktop_observe', {'include_image': False}),
            call('desktop_act', {'action': selection, 'return_observation': False}, allow_refusal=True),
        ])

    def test_draft_has_separate_non_corpus_receipt_in_both_browsers(self):
        fields = PILOT['form_case_fields']
        self.assertEqual(fields(PILOT['parse_args'](['--scratch', '.'])), {'case': 'RD-089'})
        self.assertEqual(fields(PILOT['parse_args'](['--scratch', '.', '--browser', 'opera-gx']))['case'], 'GX-089')
        for browser in ('edge', 'opera-gx'):
            case = fields(PILOT['parse_args'](['--scratch', '.', '--draft-pilot', '--browser', browser]))
            self.assertEqual(case['case'], 'draft-staging-preview')
            self.assertEqual(case['browser'], browser)
            self.assertIs(case['canonical_case'], False)


if __name__ == '__main__':
    unittest.main()
