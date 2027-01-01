"""Check the tab pilot's request boundary without starting any desktop app."""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import runpy
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

PILOT = runpy.run_path(str(Path(__file__).with_name('rustdive_edge_tabs.py')))
TOKEN = 'RD086-' + 'a' * 24
TITLE = TOKEN + '-P1-U1V1H1F1N0-K0C0-Q3 - Microsoft Edge'
OWNED = {'hwnd': 291, 'pid': 42, 'title': TITLE}


class TabBindingTests(unittest.TestCase):
    def setUp(self):
        self.binding = PILOT['Binding'](SimpleNamespace(pid=42, poll=lambda: None), TOKEN, {}, 'edge', lambda: True)
        self.binding.hwnd = 291
        self.binding.suffix = ' - Microsoft Edge'
        self.sample = Mock(return_value=(OWNED, self.binding.suffix, PILOT['decode_title'](TITLE, TOKEN)[1]))
        self.binding.sample = self.sample
        self.client = Mock()
        self.actions = []

    def configure(self, hwnd='0x123', pid=42, receipt='executed', content=()):
        # A valid RustDive semantic window may not have a title-bearing root.
        self.client.tool.side_effect = [
            ({'semantic': {'window': {'id': hwnd, 'process_id': pid}, 'truncated': True, 'nodes': []}},
             {'content': list(content)}),
            ({'status': receipt}, {'isError': False}),
        ]

    def act(self):
        self.binding.act(self.client, TITLE, ['Enter'], 'open_second_tab', self.actions)

    def test_tab_switch_uses_gx_direct_navigation_without_changing_edge(self):
        self.assertEqual(PILOT['tab_chord']('opera-gx', 'left'), ['Ctrl', 'PageUp'])
        self.assertEqual(PILOT['tab_chord']('opera-gx', 'right'), ['Ctrl', 'PageDown'])
        self.assertEqual(PILOT['tab_chord']('edge', 'left'), ['Ctrl', 'Shift', 'Tab'])
        self.assertEqual(PILOT['tab_chord']('edge', 'right'), ['Ctrl', 'Tab'])
        with self.assertRaisesRegex(PILOT['Refusal'], 'unsupported_tab_direction'):
            PILOT['tab_chord']('opera-gx', 'up')

    def test_requires_exact_title_twice_and_uses_the_window_not_the_uia_name(self):
        self.configure()
        self.act()
        self.assertEqual(self.sample.call_count, 2)
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe', 'desktop_act'])
        self.assertTrue(self.actions[0]['reply_accepted'])

    def test_wrong_window_wrong_pid_or_image_never_dispatches(self):
        for kwargs, reason in (({'hwnd': '0x124'}, 'product_observer_not_bound_to_edge'),
                               ({'pid': 43}, 'product_observer_not_bound_to_edge'),
                               ({'content': ({'type': 'image'},)}, 'unexpected_image')):
            with self.subTest(kwargs=kwargs):
                self.client.reset_mock()
                self.configure(**kwargs)
                with self.assertRaisesRegex(PILOT['Refusal'], reason):
                    self.act()
                self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
                self.assertEqual(self.actions, [])

    def test_focus_change_after_semantic_read_never_dispatches(self):
        self.configure()
        self.sample.side_effect = [self.sample.return_value, None]
        with self.assertRaisesRegex(PILOT['Refusal'], 'exact_foreground_page_changed_before_input'):
            self.act()
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
        self.assertEqual(self.actions, [])

    def test_anchor_losing_focus_in_same_tab_never_dispatches_enter(self):
        self.configure()
        window, suffix, page = self.sample.return_value
        self.sample.side_effect = [self.sample.return_value, (window, suffix, {**page, 'focused_anchor': False})]
        with self.assertRaisesRegex(PILOT['Refusal'], 'exact_foreground_page_changed_before_input'):
            self.act()
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
        self.assertEqual(self.actions, [])

    def test_gx_never_observes_or_dispatches_to_a_foreign_window_with_the_same_caption(self):
        proc = SimpleNamespace(pid=42, poll=lambda: None)
        ready = Mock(return_value=True)
        binding = PILOT['LoopbackBinding'](proc, TOKEN, {}, 'opera-gx', ready, Mock())
        binding.hwnd = 291
        title = TOKEN + '-PAGE1 - Opera GX'
        for win, reason in (({'pid': 43, 'hwnd': 291, 'title': title}, 'exact_foreground_page_changed_before_input'),
                            ({'pid': 42, 'hwnd': 292, 'title': title}, 'owned_foreground_hwnd_changed')):
            with self.subTest(win=win), patch.dict(PILOT['SHARED'], {'foreground': lambda: win}):
                with self.assertRaisesRegex(PILOT['Refusal'], reason):
                    binding.act(self.client, title, ['Enter'], 'open_second_tab', self.actions)
        self.client.tool.assert_not_called()
        ready.assert_not_called()
        self.assertEqual(self.actions, [])

    def test_success_envelope_without_execution_status_is_not_applied(self):
        self.configure(receipt='planned')
        with self.assertRaisesRegex(PILOT['Refusal'], 'rustdive_action_refused'):
            self.act()
        self.assertFalse(self.actions[0]['reply_accepted'])


class TabPageTests(unittest.TestCase):
    def test_window_caption_does_not_assume_ascii_browser_separator(self):
        marker = TOKEN + '-PAGE2'
        parse = PILOT['caption_suffix']
        self.assertEqual(parse(marker + '\u200e - Microsoft\u200b Edge', marker, TOKEN), '\u200e - Microsoft\u200b Edge')
        self.assertEqual(parse(marker + ' | Edge', marker, TOKEN), ' | Edge')
        self.assertIsNone(parse(marker + '0 - Edge', marker, TOKEN))
        self.assertIsNone(parse('Another title ' + marker, marker, TOKEN))
        self.assertIsNone(parse(marker + ' - Edge\nExtra', marker, TOKEN))
        self.assertIsNone(parse(marker + ' - ' + TOKEN, marker, TOKEN))

    def test_unknown_caption_is_reported_only_as_a_fixed_category(self):
        classify = PILOT['redacted_caption_kind']
        titles = {1: TOKEN + '-PAGE1', 2: TOKEN + '-PAGE2'}
        urls = {1: 'http://127.0.0.1:1234/p1', 2: 'http://127.0.0.1:1234/p2'}
        self.assertEqual(classify(titles[2] + ' - Edge', titles, urls), 'own_page_2_marker_at_start')
        self.assertEqual(classify('Read only: ' + titles[2], titles, urls), 'own_page_2_marker_embedded')
        self.assertEqual(classify(urls[2] + ' - Microsoft Edge', titles, urls), 'own_page_2_url')
        self.assertEqual(classify('New Tab - Microsoft Edge', titles, urls), 'new_tab_or_blank')
        self.assertEqual(classify('An arbitrary display name', titles, urls), 'other')

    def test_loopback_replies_only_to_exact_host_and_run_paths(self):
        http = build_opener(ProxyHandler({}))
        with PILOT['LocalTabs'](TOKEN) as pages:
            self.assertTrue(pages.origin.startswith('http://127.0.0.1:'))
            self.assertEqual(pages.snapshot()[1], [])
            for req in (pages.origin + '/not-this-run.html', Request(pages.url(2), headers={'Host': 'other.invalid'})):
                with self.assertRaises(HTTPError) as failure:
                    http.open(req, timeout=2).close()
                self.assertEqual(failure.exception.code, 404)
                failure.exception.close()
            self.assertEqual(pages.snapshot()[1], [])
            with http.open(pages.url(1), timeout=2) as response:
                html = response.read().decode('ascii')
                self.assertIn('target="_blank" rel="noopener"', html)
                self.assertIn("connect-src 'self'", response.headers['Content-Security-Policy'])
                self.assertIn(pages.paths[2], html)
            self.assertEqual(pages.snapshot()[1], [1])
            with http.open(pages.url(2), timeout=2) as response:
                self.assertIn(b'RustDive local page 2', response.read())
            self.assertEqual(pages.snapshot()[1], [1, 2])


class TabInventoryTests(unittest.TestCase):
    def test_real_loopback_reader_reports_only_fixture_ids_and_never_follows_redirects(self):
        urls = {1: 'http://127.0.0.1:1234/run/page1.html', 2: 'http://127.0.0.1:1234/run/page2.html'}
        titles = {1: 'example-PAGE1', 2: 'example-PAGE2'}
        paths = []
        records = [
            {'type': 'page', 'id': 'A' * 32, 'url': urls[1], 'title': titles[1]},
            {'type': 'page', 'id': 'B' * 32, 'url': urls[2], 'title': ''},
            {'type': 'page', 'id': 'C' * 32, 'url': 'chrome-error://chromewebdata/', 'title': 'should not be logged'},
            {'type': 'iframe', 'id': 'D' * 32, 'url': urls[2], 'title': titles[2]},
        ]

        class Handler(BaseHTTPRequestHandler):
            redirect = False

            def log_message(self, *args):
                pass

            def do_GET(self):
                paths.append(self.path)
                if self.redirect:
                    self.send_response(302)
                    self.send_header('Location', '/not-allowed')
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(records).encode('utf-8'))

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                profile = Path(tmp)
                port_file = profile / 'DevToolsActivePort'
                self.assertIsNone(PILOT['tab_inventory'](profile, urls, titles))
                port_file.write_text(f'{server.server_port}\n/devtools/browser/12345678-abcd-1234-5678-123456789abc\n', encoding='ascii')
                result = PILOT['tab_inventory'](profile, urls, titles)
                self.assertEqual(result, {'targets': {'1': [{'id': 'A' * 32, 'expected_title': True}],
                                                      '2': [{'id': 'B' * 32, 'expected_title': False}]},
                                          'other_pages': {'browser_error': 1}})
                Handler.redirect = True
                self.assertIsNone(PILOT['tab_inventory'](profile, urls, titles))
                self.assertEqual(paths, ['/json/list', '/json/list'])
            finally:
                server.shutdown()
                worker.join(3)


if __name__ == '__main__':
    unittest.main()
