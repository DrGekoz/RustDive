"""Fail-closed contract for the independent Windows Terminal pane witness."""
import unittest

from rustdive_terminal_pane import admit_observation, qualifies_runner, record_uia_stages


class TerminalPaneTests(unittest.TestCase):
    def test_partial_worker_output_exposes_only_known_stage_names(self):
        report = {}
        data = b'RD-STAGE:powershell-started\r\nRD-STAGE:private-string\r\nRD-STAGE:root-bound\n'
        self.assertEqual(record_uia_stages(report, data), [])
        self.assertEqual(report, {'uia_stages': ['powershell-started', 'root-bound']})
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

    def test_host_gate_does_not_allow_the_live_desktop_or_a_different_os(self):
        env = dict(GITHUB_ACTIONS='true', CI='true', RUNNER_ENVIRONMENT='github-hosted',
                   RUNNER_OS='Windows', RUNNER_ARCH='X64', ImageOS='win22')
        self.assertTrue(qualifies_runner(env, 20348, 3, 'win32'))
        for k in env:
            with self.subTest(k=k):
                self.assertFalse(qualifies_runner(dict(env, **{k:'unverified'}), 20348, 3, 'win32'))
        self.assertFalse(qualifies_runner(env, 22621, 1, 'win32'))
        self.assertFalse(qualifies_runner(env, 20348, 3, 'linux'))


if __name__ == '__main__':
    unittest.main()
