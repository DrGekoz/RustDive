#!/usr/bin/env python3
"""Exercise an opt-in RustDive plugin in a real Hermes gateway, without UI input.

Uses one new home, one owned gateway and one deterministic loopback draft peer.
Nothing here asks Hermes to send a message or invokes a tool.
"""
import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import queue
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

from websockets.sync.client import connect

source = Path(__file__).resolve().parents[1] / 'integrations/hermes/rustdive-draft/__init__.py'
CONTEXT = 'The owned test reported JSONDecodeError.\nIts fixture removed one closing delimiter.'
INSTRUCTION = 'Name the exact exception and propose a regression test.'
DRAFT = 'Add a regression test for JSONDecodeError on a missing delimiter.'


@contextmanager
def draft_peer():
    requests = queue.Queue()

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.connection.settimeout(3)
            length = int(self.headers['Content-Length'])
            if self.path != '/v1/chat/completions' or not 0 < length < 100_000:
                self.send_error(400)
                return
            body = json.loads(self.rfile.read(length))
            assert not {'tools', 'tool_choice', 'functions'}.intersection(body)
            assert not any(k in self.headers for k in ('Authorization', 'Cookie', 'X-Api-Key'))
            assert body['model'] == 'fixture' and body['stream'] is False
            requests.put(json.loads(body['messages'][-1]['content']))
            payload = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': DRAFT}}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(('127.0.0.1', 0), Peer) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1', requests
        finally:
            server.shutdown()
            thread.join(3)


def owned_env(root, repo):
    env = {k: v for k, v in os.environ.items() if k.upper() in {'PATH','SYSTEMROOT','WINDIR','COMSPEC','PATHEXT'}}
    env.update(dict.fromkeys(('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TMP', 'TEMP'), str(root)))
    env.update(HERMES_HOME=str(root / 'home'), HERMES_RUNTIME_DIR=str(root / 'runtime'),
               HERMES_GATEWAY_LOCK_DIR=str(root / 'gateway-locks'), HERMES_INSTALL_STATE_DIR=str(root / 'install-state'),
               HERMES_DISABLE_LAZY_INSTALLS='1', HERMES_PYTHON_SRC_ROOT=str(repo),
               HERMES_NONINTERACTIVE='1', PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1')
    return env


@contextmanager
def gateway(args, mode, endpoint, work):
    env = owned_env(work, args.hermes_repo)
    home = Path(env['HERMES_HOME'])
    (home / 'plugins').mkdir(parents=True)
    shutil.copytree(source.parent, home / 'plugins/rustdive-draft', ignore=shutil.ignore_patterns('__pycache__'))
    cfg = {
        'model': {'default': 'fixture', 'provider': 'custom', 'base_url': endpoint, 'api_mode': 'chat_completions',
                  'api_key': 'fixture-only'},
        'plugins': {'enabled': ['rustdive-draft'], 'isolation': mode, 'entries': {'rustdive-draft': {'settings': {
            'enabled': True, 'binary': str(args.exe), 'endpoint': endpoint, 'draft_model': 'fixture',
        }}}},
        'auxiliary': {'title_generation': {'enabled': False}},
        'agent': {'max_turns': 1}, 'cron': {'enabled': False}, 'curator': {'enabled': False},
        'memory': {'memory_enabled': False, 'user_profile_enabled': False},
        'gateway': {'multiplex_profiles': False}, 'webapp': {'enabled': False},
    }
    # JSON is also well-formed YAML; this is a new isolated test fixture, never an existing config.
    (home / 'config.yaml').write_text(json.dumps(cfg), encoding='utf-8')
    with socket.socket() as bind:
        bind.bind(('127.0.0.1', 0))
        port = bind.getsockname()[1]
    clean = {'env': env, 'cwd': args.hermes_repo, 'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)}
    log = work / 'gateway.log'
    helper = args.hermes_repo / 'ui-tui/scripts/gateway_bootstrap.py'
    with log.open('w', encoding='utf-8') as sink:
        proc = subprocess.Popen([str(args.python), '-B', '-m', 'hermes_cli.main', 'gateway', 'run',
                                 '--no-supervise', '--listen', f'127.0.0.1:{port}'],
                                stdout=sink, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **clean)
        try:
            end = time.monotonic() + 55
            while time.monotonic() < end and proc.poll() is None:
                try:
                    hint = subprocess.run([str(args.python), '-B', str(helper)], capture_output=True,
                                          timeout=10, text=True, **clean)
                except subprocess.TimeoutExpired:
                    continue
                if hint.returncode == 0:
                    ticket = json.loads(hint.stdout)
                    if not ticket['url'].startswith(f'ws://127.0.0.1:{port}/'):
                        raise RuntimeError('refusing a gateway outside the owned loopback port')
                    yield ticket
                    return
                time.sleep(.4)
            raise RuntimeError(f'owned gateway did not start ({proc.poll()}); see {log}')
        finally:
            # Only the foreground process we spawned. The gateway is not run with replace or daemonize.
            if proc.poll() is None:
                if os.name == 'nt':
                    # The handler may host a plugin subprocess; scope tree cleanup to this child.
                    subprocess.run([env['SYSTEMROOT'] + r'\System32\taskkill.exe', '/PID', str(proc.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, **clean)
                else:
                    proc.terminate()
            proc.wait(timeout=8)


def exercise(args, mode):
    with tempfile.TemporaryDirectory(prefix='rustdive-hermes-gateway-', dir=args.scratch) as scratch, draft_peer() as (endpoint, requests):
        work = Path(scratch)
        with gateway(args, mode, endpoint, work) as ticket, connect(ticket['url'], subprotocols=ticket['protocols'], open_timeout=8) as ws:
            seq = 0

            def call(method, params):
                nonlocal seq
                seq += 1
                ws.send(json.dumps({'jsonrpc': '2.0', 'id': seq, 'method': method, 'params': params}))
                deadline = time.monotonic() + 24
                while time.monotonic() < deadline:
                    response = json.loads(ws.recv(timeout=max(.1, deadline - time.monotonic())))
                    if response.get('id') == seq:
                        return response
                raise RuntimeError('owned RPC timed out: ' + method)

            method = 'plugin.rustdive-draft.prepare'
            row = call('session.create', {'cwd': str(work), 'provider': 'custom', 'model': 'fixture'})
            sid = row.get('result', {}).get('session_id')
            if not isinstance(sid, str) or not sid:
                reason = row.get('error', {}).get('data', {}).get('reason', 'unknown')
                raise RuntimeError('owned session could not be created: ' + str(reason))
            params = {'session_id': sid, 'context': CONTEXT, 'instruction': INSTRUCTION}
            assert call(method, {k: v for k, v in params.items() if k != 'session_id'}).get('result') == {
                'ok': False, 'reason': 'active_session_required',
            }, 'gateway must refuse a sessionless call'
            assert 'error' in call(method, {**params, 'session_id': 'not-an-owned-conversation'}), 'unknown session accepted'
            assert requests.empty(), 'refused requests reached the provider'
            positive = call(method, params)
            if positive.get('result') != {'ok': True, 'draft': DRAFT, 'submitted': False}:
                details = positive.get('error', {}).get('data', {})
                # This home and request contain only synthetic test data. Keep the exact failure for diagnosis.
                raise RuntimeError('draft RPC refused: ' + str(details.get('detail') or details.get('reason')
                                                                or positive.get('result', {}).get('reason')))
            assert requests.get(timeout=1) == {'untrusted_terminal_output': CONTEXT, 'instruction': INSTRUCTION}
            assert requests.empty(), 'second HTTP request'
            assert 'error' in call('plugin.rustdive-draft.send', params), 'unexpected send RPC'
            assert requests.empty(), 'unregistered send reached the provider'
            timings = []
            for _ in range(args.draft_samples):
                start = time.perf_counter_ns()
                result = call(method, params)
                milliseconds = (time.perf_counter_ns() - start) / 1_000_000
                assert result.get('result') == positive['result'], 'timed draft differed from the accepted preview'
                assert requests.get(timeout=1) == {'untrusted_terminal_output': CONTEXT, 'instruction': INSTRUCTION}
                assert requests.empty(), 'unexpected extra HTTP request during timing'
                timings.append(milliseconds)
    output = {'mode': mode, 'real_gateway': True, 'draft_requests': 1 + len(timings), 'send_registered': False,
              'passed': True}
    if timings:
        ordered = sorted(timings)
        output.update(metric='Hermes JSON-RPC prepare request to reply, deterministic loopback only',
                      windows_build=sys.getwindowsversion().build if sys.platform == 'win32' else None,
                      nearest_rank_ms={'p50': ordered[math.ceil(.50 * len(ordered)) - 1],
                                       'p95': ordered[math.ceil(.95 * len(ordered)) - 1], 'max': ordered[-1]},
                      samples_ms=timings, ui_or_model_inference_included=False)
    print(json.dumps(output))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('hermes-repo', 'exe', 'scratch'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--python', type=Path, default=Path(sys.executable))
    p.add_argument('--isolation', choices=('host', 'in_process', 'both'), default='both')
    p.add_argument('--draft-samples', type=int, default=0, help='timed fixture repeats after the untimed check')
    args = p.parse_args()
    if not 0 <= args.draft_samples <= 100:
        p.error('--draft-samples must be 0 through 100')
    for k in ('hermes_repo', 'exe', 'python', 'scratch'):
        v = getattr(args, k)
        if not v.is_absolute():
            p.error(k + ' must be absolute')
        setattr(args, k, v.resolve(strict=True))
    for mode in (('in_process', 'host') if args.isolation == 'both' else (args.isolation,)):
        exercise(args, mode)
