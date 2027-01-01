"""Standalone plugin tests; --exe adds real RustDive with an owned HTTP fixture."""
import argparse
import importlib.util
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


source = Path(__file__).resolve().parents[1] / 'integrations/hermes/rustdive-draft/__init__.py'
spec = importlib.util.spec_from_file_location('rustdive_draft_plugin', source)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
SESSION = 'owned-hermes-fixture-1'
CONTEXT = 'The owned test reported JSONDecodeError.\nIts fixture removed one closing delimiter.'
INSTRUCTION = 'Name the exact exception and propose a regression test.'
DRAFT = 'Add a regression test for JSONDecodeError on a missing delimiter.'
CONFIG = {'enabled': True, 'binary': '/not-installed/RustDive',
          'draft_model': 'fixture', 'endpoint': 'http://127.0.0.1:40700/v1'}
EXE = None


def bound_handler(root, settings=None):
    handlers = {}
    settings = CONFIG.copy() if settings is None else settings
    plugin.register(SimpleNamespace(get_config=settings.get, state=SimpleNamespace(data_dir=root),
                                    register_rpc=handlers.__setitem__))
    assert set(handlers) == {'prepare'}
    return handlers['prepare']


def request(**extra):
    return {'session_id': SESSION, 'context': CONTEXT, 'instruction': INSTRUCTION, **extra}


class PluginTest(unittest.TestCase):
    def test_no_send_verb_no_unbound_or_cross_session_read(self):
        handle = bound_handler(None)
        for sid, payload, reason in (
            (None, request(), 'active_session_required'),
            (SESSION, request(session_id='other-session'), 'session_changed'),
            (SESSION, request(profile='other-profile'), 'invalid_request'),
            ('../escape', request(session_id='../escape'), 'active_session_required'),
        ):
            with self.subTest(reason=reason), patch.object(plugin, '_run') as run:
                self.assertEqual(handle(payload, session_id=sid), {'ok': False, 'reason': reason})
                run.assert_not_called()

    def test_no_invalid_or_oversized_context_leaves_the_plugin(self):
        handle = bound_handler(None)
        for context in ('', ' ', None, 'x\0y', '\x1b]52;clipboard', '\ud800', 'é' * 25_000):
            with self.subTest(length=len(context) if isinstance(context, str) else None), patch.object(plugin, '_run') as run:
                self.assertEqual(handle(request(context=context), session_id=SESSION)['reason'], 'completed_reply_required')
                run.assert_not_called()
        for instruction in ('', '\n', ' next', '\u202e text', 'x' * 513):
            self.assertEqual(handle(request(instruction=instruction), session_id=SESSION)['reason'], 'invalid_instruction')

    def test_default_off_and_local_endpoint_policy(self):
        self.assertEqual(bound_handler(None, {})(request(), session_id=SESSION)['reason'], 'disabled')
        for endpoint in ('http://localhost:80/v1', 'https://127.0.0.1:80/v1', 'http://127.0.0.1:65536/v1',
                         'http://127.0.0.1:80/v1?x', 'http://127.0.0.1:80/v1/' ,
                         'http://127.0.0.1:80@external.invalid/v1', 'http://external.invalid:80/v1'):
            with self.subTest(endpoint=endpoint), patch.object(plugin, '_run') as run:
                handle = bound_handler(None, {**CONFIG, 'endpoint': endpoint})
                self.assertEqual(handle(request(), session_id=SESSION)['reason'], 'invalid_local_configuration')
                run.assert_not_called()

    def test_draft_is_literal_and_not_a_command(self):
        self.assertTrue(plugin._eligible_draft(DRAFT))
        for text in ('', ' /foo', '/foo', '!echo', '@file', 'a\nb', 'a\t', 'a\x1b', 'café', 'a'*1025):
            with self.subTest(text=text[:16]):
                self.assertFalse(plugin._eligible_draft(text))

    def test_real_rustdive_preview_never_sends(self):
        if EXE is None:
            self.skipTest('pass --exe for the real-process probe')
        seen = queue.SimpleQueue()
        replies = iter((DRAFT, '!echo must not run', 'line one\nline two'))

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.connection.settimeout(3)
                length = int(self.headers['Content-Length'])
                if not 0 < length < 100_000:
                    self.send_error(400)
                    return
                obj = json.loads(self.rfile.read(length))
                seen.put((self.path, any(h in self.headers for h in ('Authorization', 'Cookie', 'X-Api-Key')), obj))
                body = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
                    'role': 'assistant', 'content': next(replies)}}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with tempfile.TemporaryDirectory() as root, HTTPServer(('127.0.0.1', 0), Provider) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                settings = {**CONFIG, 'binary': str(EXE), 'endpoint': f'http://127.0.0.1:{server.server_port}/v1'}
                handle = bound_handler(root, settings)
                with patch.dict(os.environ, {'OPENAI_API_KEY': 'not-a-real-key', 'HTTPS_PROXY': 'http://127.0.0.1:1'}):
                    good = handle(request(), session_id=SESSION)
                    self.assertEqual(good, {'ok': True, 'submitted': False, 'draft': DRAFT})
                    self.assertFalse(handle(request(), session_id=SESSION)['ok'])
                    self.assertFalse(handle(request(), session_id=SESSION)['ok'])
                for _ in range(3):
                    path, auth, body = seen.get(timeout=1)
                    self.assertEqual(path, '/v1/chat/completions')
                    self.assertFalse(auth)
                    self.assertEqual(body['model'], 'fixture')
                    self.assertIs(body['stream'], False)
                    self.assertTrue({'tools', 'tool_choice', 'functions'}.isdisjoint(body))
                    self.assertEqual([m['role'] for m in body['messages']], ['system', 'user'])
                    self.assertEqual(json.loads(body['messages'][1]['content']), {
                        'untrusted_terminal_output': CONTEXT, 'instruction': INSTRUCTION,
                    })
                self.assertTrue(seen.empty())
                self.assertFalse(list(Path(root).iterdir()))
            finally:
                server.shutdown()
                worker.join(timeout=3)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path)
    args, remainder = parser.parse_known_args()
    EXE = args.exe.resolve(strict=True) if args.exe else None
    unittest.main(argv=[__file__, *remainder], verbosity=2)
