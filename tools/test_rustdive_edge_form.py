"""Exercise Edge pilot host admission without launching a browser or sending input."""
from http.client import HTTPConnection
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest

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


if __name__ == '__main__':
    unittest.main()
