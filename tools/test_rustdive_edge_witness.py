"""Verify fixture receipt rules without opening a browser or sending input."""
from http.client import HTTPConnection
import json
from pathlib import Path
import runpy
import unittest

BrowserWitness = runpy.run_path(str(Path(__file__).with_name('rustdive_edge_acceptance.py')))['BrowserWitness']


class BrowserWitnessTests(unittest.TestCase):
    def request(self, browser, method, suffix, body=None, headers=None):
        conn = HTTPConnection('127.0.0.1', browser.server.server_port, timeout=3)
        try:
            conn.request(method, browser.prefix + suffix, body, headers or {})
            reply = conn.getresponse()
            return reply.status, reply.read()
        finally:
            conn.close()

    def test_stale_page_and_wrong_origin_cannot_supply_a_receipt(self):
        with BrowserWitness('RD083-validator-test') as browser:
            self.assertEqual(self.request(browser, 'GET', '/challenge'), (200, b''))
            status, body = self.request(browser, 'GET', '/page1.html')
            self.assertEqual(status, 200)
            self.assertIn(b'autofocus', body)
            self.assertIn(browser.paths[2].encode('ascii'), body)
            self.assertEqual(browser.snapshot(), (None, [1]))
            browser.arm(1)
            status, challenge = self.request(browser, 'GET', '/challenge')
            self.assertEqual(status, 200)
            data = {'epoch': challenge.decode('ascii'), 'url': browser.url(1),
                    'heading': browser.headings[1], 'visible': True, 'anchorFocused': True}
            expected = {'address_matches': True, 'visible_heading': True, 'focused_anchor': True}
            post = lambda data, origin: self.request(browser, 'POST', '/receipt', json.dumps(data), {'Origin': origin})
            self.assertEqual(post(data, 'http://example.invalid')[0], 404)
            self.assertEqual(post(dict(data, url=browser.url(2)), browser.origin)[0], 409)
            self.assertIsNone(browser.snapshot()[0])
            self.assertEqual(post(data, browser.origin)[0], 204)
            self.assertEqual(browser.snapshot()[0], expected)
            browser.arm(1)
            self.assertEqual(post(data, browser.origin)[0], 409)
            self.assertIsNone(browser.snapshot()[0])
            self.assertNotEqual(self.request(browser, 'GET', '/challenge')[1], challenge)

    def test_invisible_or_wrong_heading_remains_negative(self):
        with BrowserWitness('RD083-validator-test') as browser:
            browser.arm(2)
            _, challenge = self.request(browser, 'GET', '/challenge')
            data = {'epoch': challenge.decode('ascii'), 'url': browser.url(2),
                    'heading': browser.headings[2], 'visible': False, 'anchorFocused': False}
            self.assertEqual(self.request(browser, 'POST', '/receipt', json.dumps(data), {'Origin': browser.origin})[0], 204)
            self.assertFalse(browser.snapshot()[0]['visible_heading'])
            wrong = dict(data, visible=True, heading=browser.headings[1])
            self.assertEqual(self.request(browser, 'POST', '/receipt', json.dumps(wrong), {'Origin': browser.origin})[0], 204)
            self.assertFalse(browser.snapshot()[0]['visible_heading'])


if __name__ == '__main__':
    unittest.main()
