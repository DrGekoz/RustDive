"""Exercise Edge pilot host admission without launching a browser or sending input."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest

PILOT = runpy.run_path(str(Path(__file__).with_name('rustdive_edge_form.py')))
RUNNER = {'GITHUB_ACTIONS': 'true', 'CI': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'Windows'}
SERVER = {**RUNNER, 'RUNNER_ARCH': 'X64', 'ImageOS': 'win22'}
CLIENT = {**RUNNER, 'RUNNER_ARCH': 'ARM64', 'ImageOS': 'win11-vs2026-arm64'}


class EdgeFormHostTests(unittest.TestCase):
    def test_draft_witness_requires_enter_counter_in_nonce_title(self):
        token = 'RDDRAFT-0123456789abcdef01234567'
        observation = PILOT['decode_title']
        prefix = token + '-EI01-S0R0C0N0'
        self.assertIsNone(observation(prefix, token))
        self.assertIsNone(observation('unowned ' + prefix + 'K0', token))
        self.assertIsNone(observation(prefix + 'K0 - ' + token, token))
        self.assertEqual(observation(prefix + 'K1 - Microsoft Edge', token)[1]['enter_keydowns'], 1)
        suffix, state = observation(prefix + 'K0 - Microsoft Edge', token)
        self.assertEqual(suffix, ' - Microsoft Edge')
        self.assertEqual((state['value'], state['focus'], state['enter_keydowns'], state['submissions']),
                         ('edited', 'field', 0, 0))
        self.assertTrue(state['visible'])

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


if __name__ == '__main__':
    unittest.main()
