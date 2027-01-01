"""Offline trust and negative controls; no app, socket, native API, or input."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch


P = runpy.run_path(str(Path(__file__).with_name('rustdive_browser_page_source.py')))
Refusal = P['Refusal']
TOKEN = 'RD088-' + '1' * 24
NONCE = '2' * 32
URL = 'http://127.0.0.1:49153/' + TOKEN + '/source.html'
SOURCE = 'view-source:' + URL
PORT = 49154
ID = 'B' * 32
SOURCE_ID = 'C' * 32
PID = 42
HWND = 128
TITLE = TOKEN + '-PAGE'
PACKET = {'isError': False, 'content': [{'type': 'text'}]}
WINDOW = {'pid': PID, 'hwnd': HWND, 'title': TITLE}


def descriptor(url=URL, ident=ID):
    return {'url': url, 'id': ident, 'type': 'page',
            'webSocketDebuggerUrl': f'ws://127.0.0.1:{PORT}/devtools/page/{ident}'}


class FixtureTests(unittest.TestCase):
    def test_comment_occurs_only_in_a_comment_node(self):
        from html.parser import HTMLParser

        class Observer(HTMLParser):
            def __init__(self):
                super().__init__()
                self.comments = []
                self.text = []

            def handle_comment(self, value):
                self.comments.append(value.strip())

            def handle_data(self, value):
                self.text.append(value)

        raw = P['fixture_html'](TOKEN, NONCE)
        parser = Observer()
        parser.feed(raw)
        self.assertEqual(raw.count(NONCE), 1)
        self.assertEqual(parser.comments, ['RD088-SOURCE-' + NONCE])
        self.assertNotIn(NONCE, ''.join(parser.text))
        self.assertNotIn('<script', raw)
        self.assertIn(TITLE, parser.text)

    def test_fixture_rejects_markup_and_nonce_reuse(self):
        for nonce in ('--><script>', TOKEN.split('-')[1]):
            with self.subTest(nonce=nonce), self.assertRaises(Refusal):
                P['fixture_html'](TOKEN, nonce)


class EndpointTests(unittest.TestCase):
    def test_cli_demands_explicit_private_witness_opt_in_for_both_browsers(self):
        from contextlib import redirect_stderr
        from io import StringIO

        for browser in ('edge', 'opera-gx'):
            argv = ['--browser', browser, '--scratch', 'unused']
            with self.subTest(browser=browser):
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    P['parse_args'](argv)
                self.assertTrue(P['parse_args'](argv + ['--private-loopback-witness']).private_loopback_witness)

    def test_refused_ownership_never_constructs_a_network_peer(self):
        guard = Mock(side_effect=Refusal('ownership lost'))
        with patch.dict(P['read_inventory'].__globals__, {'HTTPConnection': Mock()}) as scope:
            with self.assertRaises(Refusal):
                P['read_inventory'](PORT, guard)
            scope['HTTPConnection'].assert_not_called()
        with patch('socket.create_connection') as connect:
            with self.assertRaises(Refusal):
                P['render_read'](PORT, ID, URL, False, guard)
            connect.assert_not_called()

    def test_active_port_exact_shape_and_separate_from_fixture(self):
        data = b'49154\r\n/devtools/browser/11223344-1122-3344-5566-778899001122\n'
        self.assertEqual(P['active_port'](data, 49153), PORT)
        for bad in (data + b'extra', data.replace(b'49154', b'49153'),
                    data.replace(b'/devtools/browser/', b'http://evil.example/'),
                    data.replace(b'49154', b'049154')):
            with self.subTest(bad=bad), self.assertRaises(Refusal):
                P['active_port'](bad, 49153)

    def test_listener_must_be_loopback_only_and_owned(self):
        validate = P['validate_listeners']
        good = [('127.0.0.1', PORT, PID), ('::1', PORT, PID), ('0.0.0.0', PORT + 1, 999)]
        validate(good, PORT, PID)
        for rows in ([('127.0.0.1', PORT, 999)], good + [('0.0.0.0', PORT, PID)],
                     good + [('::', PORT, PID)], [('::1', PORT, PID)],
                     good + [('127.0.0.1', PORT, 999)]):
            with self.subTest(rows=rows), self.assertRaises(Refusal):
                validate(rows, PORT, PID)

    def test_source_requires_a_new_exact_target_and_the_original_survives(self):
        choose = P['select_target']
        base, source = descriptor(), descriptor(SOURCE, SOURCE_ID)
        self.assertEqual(choose([base], URL, PORT), ID)
        self.assertIsNone(choose([base], URL, PORT, ID))
        self.assertEqual(choose([base, source], URL, PORT, ID), SOURCE_ID)
        for rows, original in (([source], ID), ([base, source], None), ([base, source, source], ID),
                               ([base, descriptor(SOURCE, ID)], ID),
                               ([base, descriptor(SOURCE + '#x', SOURCE_ID)], ID),
                               ([base, descriptor(URL, SOURCE_ID)], ID)):
            with self.subTest(rows=rows, original=original), self.assertRaises(Refusal):
                choose(rows, URL, PORT, original)

    def test_inventory_cannot_redirect_socket(self):
        for endpoint in (f'ws://localhost:{PORT}/devtools/page/{ID}',
                         f'ws://127.0.0.1:{PORT}/devtools/browser/{ID}',
                         f'ws://127.0.0.1:{PORT + 1}/devtools/page/{ID}',
                         f'ws://127.0.0.1:{PORT}/devtools/page/{SOURCE_ID}',
                         f'ws://127.0.0.1:{PORT}/devtools/page/{ID}?x'):
            info = dict(descriptor(), webSocketDebuggerUrl=endpoint)
            with self.subTest(endpoint=endpoint), self.assertRaises(Refusal):
                P['select_target']([info], URL, PORT)


class WitnessTests(unittest.TestCase):
    def test_probe_only_reads_the_exact_fixture_in_side_effect_checked_mode(self):
        for source in (False, True):
            request = P['read_request'](URL, source)
            self.assertEqual(request['method'], 'Runtime.evaluate')
            self.assertIs(request['params']['throwOnSideEffect'], True)
            self.assertIs(request['params']['allowUnsafeEvalBlockedByCSP'], False)
            self.assertIn(URL, request['params']['expression'])
            self.assertNotIn(NONCE, request['params']['expression'])
        with self.assertRaises(Refusal):
            P['read_request']('https://example.invalid/', True)

    def test_initial_witness_is_visible_and_comment_absent(self):
        validate = P['validate_sample']
        fixture = SimpleNamespace(url=URL, title=TITLE, comment='<!-- RD088-SOURCE-' + NONCE + ' -->')
        base = dict(href=URL, ready=True, visible=True, focused=True, in_viewport=True,
                    surface='normal', title=TITLE, text=P['HEADING'])
        self.assertTrue(validate(base, fixture, False))
        self.assertFalse(validate(dict(base, text=fixture.comment), fixture, False))
        self.assertFalse(validate(dict(base, focused=False), fixture, False))

    def test_source_requires_the_whole_visible_comment_not_caption_markup_or_ack(self):
        validate = P['validate_sample']
        fixture = SimpleNamespace(url=URL, title=TITLE, comment='<!-- RD088-SOURCE-' + NONCE + ' -->')
        source = dict(href=URL, ready=True, visible=True, focused=True, in_viewport=True,
                      surface='source', count=1, text=fixture.comment)
        self.assertTrue(validate(source, fixture, True))
        self.assertTrue(validate(dict(source, href=SOURCE), fixture, True))
        for delta in ({'href': URL + '?x'}, {'text': NONCE}, {'text': fixture.comment + 'x'},
                      {'text': None}, {'visible': False}, {'in_viewport': False}, {'focused': False},
                      {'count': True}, {'count': 2}, {'surface': 'normal'}, {'title': SOURCE}):
            with self.subTest(delta=delta):
                self.assertFalse(validate(dict(source, **delta), fixture, True))
        self.assertFalse(validate({'status': 'executed'}, fixture, True))


class DispatchTests(unittest.TestCase):
    def make_client(self, *, pid=PID, hwnd=HWND, status='executed', ok=None):
        client = Mock()
        sem = {'semantic': {'window': {'id': hex(hwnd), 'process_id': pid}}}
        client.tool.side_effect = [(sem, PACKET if ok is None else ok), ({'status': status}, PACKET)]
        return client

    def test_owned_foreground_predicate_checks_pid_hwnd_title_and_profile(self):
        require_window = P['require_window']
        require_window(WINDOW, PID, HWND, TITLE, True)
        for values in ((dict(WINDOW, pid=99), PID, HWND, TITLE, True),
                       (dict(WINDOW, hwnd=22), PID, HWND, TITLE, True),
                       (dict(WINDOW, title=TITLE + 'x'), PID, HWND, TITLE, True),
                       (WINDOW, PID, HWND, TITLE, False)):
            with self.subTest(values=values), self.assertRaises(Refusal):
                require_window(*values)

    def test_success_emits_exactly_one_documented_native_chord(self):
        client, precondition, audit = self.make_client(), Mock(), []
        P['dispatch'](client, WINDOW, precondition, audit)
        self.assertEqual(client.tool.call_args_list, [
            call('desktop_observe', {'include_image': False}, allow_refusal=True),
            call('desktop_act', {'action': {'key': {'chord': ['Ctrl', 'u']}},
                                 'return_observation': False}, allow_refusal=True)])
        self.assertEqual(precondition.call_count, 2)
        self.assertTrue(audit[0]['reply_accepted'])

    def test_no_dispatch_if_semantic_identity_or_fresh_precondition_fails(self):
        for client, guard in ((self.make_client(pid=99), Mock()),
                              (self.make_client(hwnd=99), Mock()),
                              (self.make_client(ok={'isError': False, 'content': [{'type': 'image'}]}), Mock()),
                              (self.make_client(), Mock(side_effect=[None, Refusal('focus lost')]))):
            audit = []
            with self.assertRaises(Refusal):
                P['dispatch'](client, WINDOW, guard, audit)
            self.assertEqual([c.args[0] for c in client.tool.call_args_list], ['desktop_observe'])
            self.assertEqual(audit, [])

    def test_native_refusal_is_not_retried(self):
        client, audit = self.make_client(status='blocked'), []
        with self.assertRaises(Refusal):
            P['dispatch'](client, WINDOW, Mock(), audit)
        self.assertEqual(client.tool.call_count, 2)
        self.assertFalse(audit[0]['reply_accepted'])

    def test_source_witness_unavailable_cannot_be_a_pilot_pass(self):
        self.assertEqual(P['outcome'](True, True, False, True), 'refused')
        self.assertEqual(P['outcome'](False, True, True, True), 'refused')
        self.assertEqual(P['outcome'](True, True, True, False), 'refused')
        self.assertEqual(P['outcome'](True, True, True, True), 'passed')


if __name__ == '__main__':
    unittest.main()
