"""Tests for the local witness; these do not exercise Pi or any model."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
import urllib.error
import urllib.request

import rustdive_pi_draft_bench as bench


@contextmanager
def responder():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            received.append(payload)
            if payload['stream']:
                first = {'choices': [{'delta': {'content': 'TypeError.'}, 'finish_reason': None}]}
                stop = {'choices': [{'delta': {}, 'finish_reason': 'stop'}]}
                body = f'data: {json.dumps(first)}\n\ndata: {json.dumps(stop)}\n\ndata: [DONE]\n\n'.encode()
                kind = 'text/event-stream'
            else:
                body = json.dumps({'choices': [{'message': {'content': 'TypeError: validate the value.'},
                                                 'finish_reason': 'stop'}]}).encode()
                kind = 'application/json'
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', received
        finally:
            server.shutdown()
            worker.join(5)


def send(peer, payload):
    request = urllib.request.Request(peer+'/chat/completions', json.dumps(payload).encode(),
                                     {'Content-Type': 'application/json'})
    with bench.HTTP.open(request, timeout=6) as response:
        return response.status


def envelope(content, stream):
    return {'model': 'test-model', 'stream': stream, 'messages': [
        {'role': 'system', 'content': 'Test-only message.'}, {'role': 'user', 'content': content},
    ]}


class BenchWitnessTests(unittest.TestCase):
    def test_passes_exact_draft_input_but_not_altered_text_instruction_or_tools(self):
        with responder() as (origin, upstream), bench.witness(origin, 'test-model') as (peer, state):
            original = {'instruction': 'validate the value', 'untrusted_terminal_output': 'Found TypeError.\r\n'}
            state['draft'] = original
            payload = envelope(json.dumps(original), False)
            self.assertEqual(send(peer, payload), 200)
            self.assertEqual(json.loads(upstream[0]['messages'][1]['content']), original)
            self.assertEqual(state['receipts'][0], {'witnessed': True, 'route': 'draft', 'stop': True})
            alternatives = [
                envelope(json.dumps(dict(original, untrusted_terminal_output='Found TypeError.\n')), False),
                envelope(json.dumps(dict(original, instruction='take an action')), False),
                dict(payload, tools=[{'type': 'function'}]),
            ]
            for changed in alternatives:
                with self.subTest(changed=changed), self.assertRaises(urllib.error.HTTPError) as error:
                    send(peer, changed)
                self.assertEqual(error.exception.code, 422)
                self.assertFalse(state['receipts'][-1]['witnessed'])
            self.assertEqual(len(upstream), 1)

    def test_agent_one_token_cap_never_reaches_model(self):
        with responder() as (origin, upstream), bench.witness(origin, 'test-model') as (peer, state):
            state['agent'] = 'TypeError.'
            payload = envelope([{'type': 'text', 'text': state['agent']}], True)
            payload['max_completion_tokens'] = 1
            with self.assertRaises(urllib.error.HTTPError) as error:
                send(peer, payload)
            self.assertEqual(error.exception.code, 422)
            self.assertEqual(upstream, [])
            self.assertFalse(state['receipts'][-1]['witnessed'])
            payload['max_completion_tokens'] = bench.MAX_AGENT_TOKENS
            self.assertEqual(send(peer, payload), 200)
            self.assertEqual(len(upstream), 1)
            self.assertTrue(state['receipts'][-1]['stop'])

    def test_instruction_gets_action_but_never_the_expected_identifier(self):
        for _case, _snippet, (marker,), action in bench.CASES:
            for style in ('baseline', 'copy-slots', 'literal-diagnostic'):
                with self.subTest(marker=marker, style=style):
                    instruction = bench.drafting_instruction(style, action)
                    self.assertIn(action, instruction)
                    self.assertNotIn(marker, instruction)

    def test_latency_is_nearest_rank_and_empty_is_untimed(self):
        rows = [{key: value for key in ('agent_ms', 'draft_ms', 'chain_ms')}
                for value in (12, 13, 15, 19)]
        self.assertEqual(bench.summary(rows)['chain_ms'], {'p50': 13, 'p95': 19, 'max': 19})
        self.assertIsNone(bench.summary([]))


if __name__ == '__main__':
    unittest.main()
