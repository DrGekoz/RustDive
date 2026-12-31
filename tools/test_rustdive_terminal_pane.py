"""Fail-closed contract for the independent Windows Terminal pane witness."""
import json
from pathlib import Path
import tempfile
import unittest

from rustdive_terminal_pane import (admit_observation, configure_software_renderer, parse_paint_receipt,
                                    qualifies_runner, record_uia_stages, split_observation)


class TerminalPaneTests(unittest.TestCase):
    def test_software_comparison_only_writes_a_fresh_portable_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            other = scratch / 'other'
            other.mkdir()
            other.joinpath('WindowsTerminal.exe').touch()
            other.joinpath('.portable').touch()
            with self.assertRaisesRegex(ValueError, 'fresh hosted portable'):
                configure_software_renderer(other / 'WindowsTerminal.exe', scratch)
            self.assertFalse(other.joinpath('settings').exists())

            owned = scratch / 'terminal-portable' / 'expanded'
            owned.mkdir(parents=True)
            exe = owned / 'WindowsTerminal.exe'
            exe.touch()
            with self.assertRaisesRegex(ValueError, 'fresh hosted portable'):
                configure_software_renderer(exe, scratch)
            owned.joinpath('.portable').touch()
            configure_software_renderer(exe, scratch)
            wrote = owned / 'settings' / 'settings.json'
            self.assertEqual(json.loads(wrote.read_bytes()), {'rendering.software': True})
            wrote.write_text('untouched', encoding='ascii')
            with self.assertRaises(FileExistsError):
                configure_software_renderer(exe, scratch)
            self.assertEqual(wrote.read_text(encoding='ascii'), 'untouched')

    def test_paint_is_diagnostic_only_and_never_contains_pixels_or_text(self):
        valid = b'{"bound_before":true,"print_window":true,"bound_after":true,"positive_color":true,"negative_color":false}'
        self.assertEqual(parse_paint_receipt(valid), json.loads(valid))
        captured = valid.replace(b'print_window', b'wgc_frame')
        self.assertTrue(parse_paint_receipt(captured, 'wgc_frame')['positive_color'])
        with self.assertRaisesRegex(ValueError, 'invalid paint'):
            parse_paint_receipt(captured)
        self.assertFalse(admit_observation(parse_paint_receipt(valid)))
        for malformed in (valid.replace(b'true', b'1', 1), valid[:-1]+b',"image":"raw"}',
                          valid+b'\n'+valid, valid.replace(b'"bound_after":true', b'"bound_after":false'),
                          valid.replace(b'"print_window":true', b'"print_window":false')):
            with self.subTest(malformed=malformed), self.assertRaisesRegex(ValueError, 'invalid paint'):
                parse_paint_receipt(malformed)

    def test_partial_worker_output_exposes_only_known_stage_names(self):
        report = {}
        data = b'RD-STAGE:witness-started\r\nRD-STAGE:private-string\r\nRD-STAGE:root-bound\n'
        self.assertEqual(record_uia_stages(report, data), [])
        self.assertEqual(report, {'uia_stages': ['witness-started', 'root-bound']})
        self.assertEqual(record_uia_stages(report, None), [])
        self.assertEqual(report, {'uia_stages': []})

    def test_only_the_matching_pane_can_supply_a_visible_diagnostic(self):
        seen = dict(owner_matches=True, matches=1, focused_matches=1, runtime_id_present=True,
                    exact_text_matches=True, exact_pane_input_surface=True, complete=True)
        self.assertTrue(admit_observation(seen))
        for key, bad in [('owner_matches', False), ('matches', 0), ('matches', 2),
                         ('focused_matches', 0), ('runtime_id_present', False),
                         ('exact_text_matches', False), ('exact_pane_input_surface', False), ('complete', False)]:
            with self.subTest(key=key, bad=bad):
                self.assertFalse(admit_observation(dict(seen, **{key: bad})))
        self.assertFalse(admit_observation(dict(seen, matches=True)))
        self.assertFalse(admit_observation(dict(seen, raw_context='not allowed')))

    def test_fragment_metrics_cannot_admit_a_pane_or_expose_text(self):
        diagnostic = dict(owner_matches=True, matches=0, focused_matches=0, runtime_id_present=True,
                          exact_text_matches=False, exact_pane_input_surface=False, complete=True,
                          marker_fragment_seen=True, diagnostic_fragment_seen=True, expected_substring_seen=True,
                          ranges_read=2, max_range_units=140, document_ranges_read=1,
                          document_excerpt_exact_line_seen=True, document_excerpt_limit_hit=False)
        receipt, ranges = split_observation(diagnostic)
        self.assertFalse(admit_observation(receipt))
        self.assertTrue(ranges['expected_substring_seen'])
        self.assertTrue(ranges['document_excerpt_exact_line_seen'])
        self.assertNotIn('document_excerpt_exact_line_seen', receipt)
        for mutation in (dict(text='private'), dict(ranges_read=True), dict(max_range_units=4097),
                         dict(diagnostic_fragment_seen='raw'), dict(document_ranges_read=5),
                         dict(document_ranges_read=0), dict(document_excerpt_limit_hit='raw')):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, 'invalid visible range'):
                split_observation(dict(diagnostic, **mutation))

    def test_host_gate_does_not_allow_the_live_desktop_or_a_different_os(self):
        env = dict(GITHUB_ACTIONS='true', CI='true', RUNNER_ENVIRONMENT='github-hosted',
                   RUNNER_OS='Windows', RUNNER_ARCH='X64', ImageOS='win22')
        def server(e=env, build=20348, kind=3, platform='win32', native=(0, 0x8664)):
            return qualifies_runner('windows-2022', e, build, kind, platform, native)

        self.assertTrue(server())
        for k in env:
            with self.subTest(k=k):
                self.assertFalse(server(dict(env, **{k:'unverified'})))
        self.assertFalse(server(build=22621, kind=1))
        self.assertFalse(server(platform='linux'))
        self.assertFalse(server(native=(0, 0xaa64)))

    def test_arm_client_requires_the_selected_native_host(self):
        env = dict(GITHUB_ACTIONS='true', CI='true', RUNNER_ENVIRONMENT='github-hosted',
                   RUNNER_OS='Windows', RUNNER_ARCH='ARM64', ImageOS='win11-vs2026-arm64')

        def client(label='windows-11-arm', e=env, build=26200, kind=1, host=(0, 0xaa64)):
            return qualifies_runner(label, e, build, kind, 'win32', host)

        self.assertTrue(client())
        self.assertFalse(client(label='windows-2022'))
        self.assertFalse(client(kind=3))
        self.assertFalse(client(build=20348))
        self.assertFalse(client(e=dict(env, RUNNER_ENVIRONMENT='self-hosted')))
        self.assertFalse(client(host=(0x8664, 0xaa64)))


if __name__ == '__main__':
    unittest.main()
