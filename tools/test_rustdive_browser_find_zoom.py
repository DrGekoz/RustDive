"""Offline zoom pilot regressions. No desktop, browser or MCP process is launched."""
from contextlib import redirect_stderr
from http.client import HTTPConnection
from io import StringIO
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

PILOT = runpy.run_path(str(Path(__file__).with_name('rustdive_browser_find_zoom.py')))
Binding, Refusal = PILOT['Binding'], PILOT['Refusal']
TOKEN = 'RD082-' + 'a' * 24
MARKER = TOKEN + '-PAGE1'
CAPTION = MARKER + ' - Microsoft Edge'
OWNED = {'hwnd': 291, 'pid': 42, 'title': CAPTION}
RECT = (10, 20, 1250, 800)
BASE = {'dpr': 1.25, 'layout_width': 1200, 'visual_scale': 1, 'probe_css_width': 256}
ZOOM = {**BASE, 'dpr': 1.375, 'layout_width': 1091}
SEMANTIC = {'semantic': {'window': {'id': '0x123', 'process_id': 42}, 'nodes': []}}
OK = {'isError': False, 'content': []}


class MeasurementTests(unittest.TestCase):
    def test_100_percent_requires_dpi_calibration_and_unpinched_reference(self):
        at_baseline = PILOT['at_baseline']
        self.assertTrue(at_baseline(BASE, 120))
        self.assertFalse(at_baseline(BASE, 96))
        self.assertFalse(at_baseline(ZOOM, 120))
        self.assertFalse(at_baseline({**BASE, 'visual_scale': 1.25}, 120))
        self.assertFalse(at_baseline({**BASE, 'probe_css_width': 288}, 120))

    def test_increase_requires_real_scale_and_viewport_change(self):
        increased = PILOT['increased']
        self.assertTrue(increased(ZOOM, BASE))
        for wrong in (BASE, {**BASE, 'layout_width': 1091}, {**BASE, 'dpr': 1.375},
                      {**ZOOM, 'layout_width': 1050}, {**ZOOM, 'visual_scale': 1.1},
                      {**ZOOM, 'probe_css_width': 300}, {**BASE, 'dpr': 1.125, 'layout_width': 1333}):
            with self.subTest(wrong=wrong):
                self.assertFalse(increased(wrong, BASE))

    def test_dpr_reset_without_matching_layout_is_not_restoration(self):
        same = PILOT['same_measurement']
        self.assertTrue(same({**BASE, 'layout_width': 1199}, BASE))
        self.assertFalse(same({**ZOOM, 'dpr': BASE['dpr']}, BASE))
        self.assertFalse(same({**BASE, 'visual_scale': 1.1}, BASE))

    def test_only_a_bounded_explicit_unprotected_zoom_label_counts(self):
        indicator = PILOT['zoom_indicator']
        node = {'name': 'Zoom: 110%', 'bounds': {'width': 10, 'height': 10}, 'protected': False}
        self.assertEqual(indicator({'nodes': [node]}, 110), {'status': 'observed', 'percent': 110})
        self.assertEqual(indicator({'nodes': [node]}, 100)['status'], 'conflicting')
        self.assertEqual(indicator({'nodes': [node, {**node, 'name': 'Zoom 100 percent'}]}, 110)['status'], 'conflicting')
        for wrong in ({**node, 'name': '110%'}, {**node, 'name': 'Zoom in'},
                      {**node, 'bounds': None}, {**node, 'protected': True}):
            self.assertEqual(indicator({'nodes': [wrong]}, 110)['status'], 'unavailable')

    def test_parser_refuses_stale_wrong_url_invisible_and_malformed_metrics(self):
        parse = PILOT['parse_metrics']
        data = {**BASE, 'epoch': 'fresh', 'url': 'http://127.0.0.1:789/page1.html', 'visible': True, 'focused': True}
        self.assertEqual(parse(data, 'fresh', data['url']), BASE)
        for changes in ({'epoch': 'old'}, {'url': 'http://127.0.0.1:789/other'}, {'visible': False},
                        {'focused': False}, {'dpr': True}, {'dpr': float('nan')}, {'dpr': float('inf')},
                        {'layout_width': 1200.1}, {'unknown': 1}):
            self.assertIsNone(parse({**data, **changes}, 'fresh', data['url']))


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.proc = SimpleNamespace(pid=42, poll=Mock(return_value=None))
        self.fixture = Mock(marker=MARKER)
        self.fixture.snapshot.return_value = (BASE, 1)
        self.ready = Mock(return_value=True)
        self.binding = Binding(self.proc, TOKEN, self.fixture, self.ready, {})
        self.binding.bound = (OWNED['hwnd'], CAPTION, 120, RECT)
        self.foreground = Mock(return_value=OWNED)
        self.addCleanup(patch.stopall)
        patch.dict(PILOT['SHARED'], {'foreground': self.foreground}).start()
        self.geometry = patch.dict(Binding.window.__globals__, {'window_geometry': Mock(return_value=(120, RECT))})
        self.geometry.start()
        self.client = Mock()
        self.client.tool.side_effect = [(SEMANTIC, OK), ({'status': 'applied_unverified'}, OK)]
        self.log = []
        self.expect = Mock(return_value=True)
        self.binding.wait = Mock(return_value=BASE)

    def act(self):
        self.binding.act(self.client, 'increase', self.expect, self.log)

    def test_native_input_is_bracketed_by_exact_foreground_and_semantics(self):
        self.act()
        self.assertEqual(self.client.tool.call_args_list, [
            call('desktop_observe', {'include_image': False}, allow_refusal=True),
            call('desktop_act', {'action': {'key': {'chord': ['Ctrl', '=']}}, 'return_observation': False},
                 allow_refusal=True)])
        self.binding.wait.assert_called_once_with(self.expect, 'fresh_expected_zoom_state_missing_before_input', timeout=4)
        self.assertTrue(self.log[0]['reply_accepted'])
        self.assertEqual(self.foreground.call_count, 8)
        self.assertEqual(self.ready.call_count, 4)

    def test_refuses_unowned_pid_hwnd_caption_or_profile_before_any_mcp(self):
        for changes, ready in (({'pid': 43}, True), ({'hwnd': 292}, True),
                               ({'title': CAPTION + ' (changed)'}, True), ({}, False)):
            with self.subTest(changes=changes, ready=ready):
                self.foreground.return_value = {**OWNED, **changes}
                self.ready.return_value = ready
                with self.assertRaises(Refusal):
                    self.act()
                self.client.tool.assert_not_called()
                self.assertEqual(self.log, [])

    def test_process_liveness_and_stable_window_geometry_are_required(self):
        self.proc.poll.return_value = 0
        with self.assertRaisesRegex(Refusal, 'owned_browser_exited'):
            self.act()
        self.proc.poll.return_value = None
        for dimensions in ((144, RECT), (120, (11, 20, 1250, 800))):
            with self.subTest(dimensions=dimensions):
                Binding.window.__globals__['window_geometry'].return_value = dimensions
                with self.assertRaisesRegex(Refusal, 'owned_hwnd_caption_dpi_or_rect_changed'):
                    self.act()
        self.client.tool.assert_not_called()

    def test_wrong_semantic_target_or_returned_image_never_dispatches(self):
        for hwnd, pid, packet in (('0x124', 42, OK), ('0x123', 43, OK), ('291', 42, OK),
                                  ('0x123', 42, {**OK, 'content': [{'type': 'image'}]}),
                                  ('0x123', 42, {**OK, 'isError': True})):
            with self.subTest(hwnd=hwnd, pid=pid, packet=packet):
                self.client.reset_mock()
                self.client.tool.side_effect = [({'semantic': {'window': {'id': hwnd, 'process_id': pid}}}, packet)]
                with self.assertRaises(Refusal):
                    self.act()
                self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
                self.assertEqual(self.log, [])

    def test_focus_loss_after_product_semantic_read_never_dispatches(self):
        self.foreground.side_effect = [OWNED, OWNED, {**OWNED, 'pid': 43}]
        with self.assertRaisesRegex(Refusal, 'exact_owned_foreground_or_profile_changed'):
            self.act()
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
        self.assertEqual(self.log, [])

    def test_stale_page_receipt_does_not_authorize_dispatch(self):
        self.binding.wait.side_effect = Refusal('fresh_expected_zoom_state_missing_before_input')
        with self.assertRaisesRegex(Refusal, 'fresh_expected_zoom_state_missing_before_input'):
            self.act()
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
        self.assertEqual(self.log, [])

    def test_planned_action_is_not_an_execution_receipt(self):
        self.client.tool.side_effect = [(SEMANTIC, OK), ({'status': 'planned'}, OK)]
        with self.assertRaisesRegex(Refusal, 'rustdive_zoom_action_refused_or_unconfirmed'):
            self.act()
        self.assertFalse(self.log[0]['reply_accepted'])
        self.assertEqual(self.client.tool.call_count, 2)


class ExerciseTests(unittest.TestCase):
    def setUp(self):
        self.exercise = PILOT['exercise']
        self.loader = Mock()
        self.loader.run_path.return_value = {'Mcp': Mock()}
        self.binding = Mock(proc=SimpleNamespace(pid=42), bound=(291, CAPTION, 120, RECT))
        self.binding.semantic.return_value = SEMANTIC['semantic']
        self.execution = {'actions': []}
        self.witness = {'status': 'incomplete', 'observations': []}

    def run_exercise(self, samples, witness_only=False):
        states = iter(samples)

        def wait(expected, missing, timeout=8):
            state = next(states)
            if not expected(state, 120):
                raise Refusal(missing)
            return state

        self.binding.wait.side_effect = wait
        args = SimpleNamespace(witness_only=witness_only, exe=Path('deskdive.exe'))
        with patch.dict(self.exercise.__globals__, {'runpy': self.loader}):
            self.exercise(args, self.binding, {}, Path('pilot.toml'), self.execution, self.witness)

    def test_missing_post_action_scale_never_dispatches_restore_or_passes(self):
        with self.assertRaisesRegex(Refusal, 'page_zoom_increase_or_viewport_witness_missing'):
            self.run_exercise([BASE, BASE, BASE])
        self.assertEqual([c.args[1] for c in self.binding.act.call_args_list], ['increase'])
        self.assertEqual(self.witness['status'], 'incomplete')
        self.assertEqual([r['stage'] for r in self.witness['observations']], ['baseline'])

    def test_restoration_requires_layout_and_dpr_baseline_after_both_dispatches(self):
        with self.assertRaisesRegex(Refusal, 'page_zoom_baseline_restore_witness_missing'):
            self.run_exercise([BASE, BASE, ZOOM, {**ZOOM, 'dpr': BASE['dpr']}])
        self.assertEqual([c.args[1] for c in self.binding.act.call_args_list], ['increase', 'restore'])
        self.assertEqual(self.witness['status'], 'incomplete')
        self.assertEqual([r['stage'] for r in self.witness['observations']], ['baseline', 'increased'])

    def test_stable_zoom_and_restore_have_separate_witness_rows(self):
        self.run_exercise([BASE, BASE, ZOOM, BASE])
        self.assertEqual(self.witness['status'], 'passed')
        self.assertEqual([r['stage'] for r in self.witness['observations']], ['baseline', 'increased', 'restored'])
        self.assertEqual([r['expected_percent'] for r in self.witness['observations']], [100, 110, 100])
        self.assertTrue(all(r['browser_indicator']['status'] == 'unavailable' for r in self.witness['observations']))

    def test_witness_only_never_starts_rustdive_or_dispatches_input(self):
        self.run_exercise([BASE], witness_only=True)
        self.loader.run_path.assert_not_called()
        self.binding.act.assert_not_called()
        self.binding.semantic.assert_not_called()
        self.assertEqual(self.witness['status'], 'witness_passed')
        self.assertEqual([r['stage'] for r in self.witness['observations']], ['baseline'])


class LoopbackTests(unittest.TestCase):
    def test_only_exact_single_local_document_and_fresh_receipt_are_accepted(self):
        with PILOT['LoopbackZoom'](TOKEN) as fixture:
            def request(method, path, data=None, headers=None):
                connection = HTTPConnection('127.0.0.1', fixture.server.server_port, timeout=2)
                try:
                    connection.request(method, path, data, headers or {})
                    with connection.getresponse() as response:
                        return response.status, response.read(), response.getheader('Content-Security-Policy')
                finally:
                    connection.close()

            path = fixture.prefix + '/page1.html'
            self.assertEqual(request('GET', path + '?reload=1')[0], 404)
            self.assertEqual(request('GET', path, headers={'Host': 'wrong.invalid'})[0], 404)
            self.assertEqual(fixture.snapshot(), (None, 0))
            status, page, csp = request('GET', path)
            self.assertEqual(status, 200)
            self.assertIn(MARKER.encode('ascii'), page)
            self.assertIn("connect-src 'self'", csp)
            self.assertNotIn(b'addEventListener', page)
            fixture.arm()
            epoch = request('GET', fixture.prefix + '/challenge')[1].decode('ascii')
            self.assertRegex(epoch, '^[0-9a-f]{24}$')
            report = {**BASE, 'epoch': epoch, 'url': fixture.url, 'visible': True, 'focused': True}
            receipt = fixture.prefix + '/receipt'
            headers = {'Origin': fixture.origin, 'Sec-Fetch-Site': 'same-origin'}
            self.assertEqual(request('POST', receipt, json.dumps(report))[0], 404)
            self.assertEqual(request('POST', receipt, json.dumps(report), {**headers, 'Origin': 'https://wrong.invalid'})[0], 404)
            self.assertEqual(request('POST', receipt, json.dumps({**report, 'epoch': 'stale'}), headers)[0], 409)
            self.assertEqual(request('POST', receipt, json.dumps(report), headers)[0], 204)
            self.assertEqual(fixture.snapshot(), (BASE, 1))
            self.assertEqual(request('POST', receipt, json.dumps(report), headers)[0], 409)
            fixture.arm()
            self.assertEqual(fixture.snapshot(), (None, 1))
            self.assertEqual(request('POST', receipt, json.dumps(report), headers)[0], 409)
            self.assertEqual(request('GET', path)[0], 409)
            self.assertEqual(fixture.snapshot(), (None, 2))
            self.assertEqual(request('GET', fixture.prefix + '/challenge')[1], b'')

    def test_find_scenario_has_no_input_path_and_zoom_is_explicit(self):
        parse = PILOT['parse_args']
        for args in (['--scratch', 'scratch'], ['--scratch', 'scratch', '--scenario', 'find']):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure:
                parse(args)
            self.assertEqual(failure.exception.code, 2)
        args = parse(['--scratch', 'scratch', '--scenario', 'zoom', '--browser', 'opera-gx', '--witness-only'])
        self.assertEqual((args.browser, args.scenario, args.runner, args.witness_only), ('opera-gx', 'zoom', 'windows-2022', True))
        self.assertIsNone(args.exe)


if __name__ == '__main__':
    unittest.main()
