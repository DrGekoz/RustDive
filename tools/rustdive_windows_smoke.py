"""Real Win32 smoke gates, not a 100-task benchmark or a Jev quality test.

No arbitrary app receives input. Requires Windows and an interactive desktop.
The real CUA Driver sees and clicks only two owned fixture buttons. The
SystemOne responder is a deterministic local protocol fixture, not a model.
"""
import argparse
from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class Child:
    def __init__(self, stack, argv, env):
        self.out, self.err = queue.Queue(), []
        self.proc = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        stack.callback(self.close)
        threading.Thread(target=self.read_out, daemon=True).start()
        threading.Thread(target=self.read_err, daemon=True).start()

    def read_out(self):
        for line in self.proc.stdout:
            self.out.put(line)
        self.out.put(None)

    def read_err(self):
        for line in self.proc.stderr:
            if len(self.err) < 160:
                self.err.append(line.decode('utf-8', 'replace').rstrip())

    def receive(self, timeout):
        line = self.out.get(timeout=timeout)
        require(line is not None, 'Child closed stdout: ' + '; '.join(self.err[-3:]))
        return json.loads(line)

    def close(self):
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        self.proc.stdout.close()
        self.proc.stderr.close()


class Mcp(Child):
    def __init__(self, stack, argv, env):
        super().__init__(stack, argv, env)
        self.seq = 0
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'RustDive fixture', 'version': '1'}})
        self.send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj).encode() + b'\n')
        self.proc.stdin.flush()

    def rpc(self, method, params):
        self.seq += 1
        self.send({'jsonrpc': '2.0', 'id': self.seq, 'method': method, 'params': params})
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            packet = self.receive(max(0.01, deadline - time.monotonic()))
            if packet.get('id') != self.seq:
                continue
            require('error' not in packet, f'{method} RPC error: {packet.get("error")}')
            return packet['result']
        raise RuntimeError('MCP reply timed out')

    def tool(self, name, args, *, allow_refusal=False):
        packet = self.rpc('tools/call', {'name': name, 'arguments': args})
        meta = packet.get('structuredContent')
        if not isinstance(meta, dict):
            for part in packet.get('content', []):
                if part.get('type') != 'text':
                    continue
                try:
                    value = json.loads(part['text'])
                except ValueError:
                    value = {'message': part['text']}
                if isinstance(value, dict):
                    meta = value
                    break
        require(isinstance(meta, dict), f'{name} lacks structured evidence')
        if not allow_refusal:
            require(not packet.get('isError'), f'{name} refused: {meta.get("message", meta.get("code", meta.get("error", "unknown")))}')
        return meta, packet


@contextmanager
def fixture_http():
    receipts = queue.Queue()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                size = int(self.headers.get('Content-Length', '0'))
                require(0 < size <= 65000, 'unexpected payload size')
                require(not self.headers.get('Authorization'), 'test must not use credentials')
                body = json.loads(self.rfile.read(size))
                if self.path == '/v1/systemone':
                    state = body['state']
                    require(state['schema'] == 'cua.jev_choice_request_v2', 'wrong contract')
                    require(not state['regions'] and not state['history'], 'unexpected context')
                    require(all(set(e) == {'label', 'role'} for e in state['elements']),
                            'unexpected desktop data')
                    allowed = {'ax:button:zoom-in', 'ax:button:zoom-out', 'abstain', 'reobserve'}
                    ids = {x['id'] for x in state['candidates']}
                    require(ids == allowed, 'unexpected candidate set')
                    choice = {'zoom in': 'ax:button:zoom-in', 'zoom out': 'ax:button:zoom-out'}[state['goal']]
                    answer = {'answers': {'candidate': {'type': 'choice', 'choice': choice,
                              'probabilities': {i: float(i == choice) for i in ids}}}}
                    receipts.put(('bounded_choice', state['goal']))
                elif self.path == '/v1/chat/completions':
                    require(all(isinstance(msg['content'], str) for msg in body['messages']), 'unexpected multimodal context')
                    require('tools' not in body and not body.get('stream', False), 'draft must have no tools')
                    text = '\n'.join(msg['content'] for msg in body['messages'])
                    require('Build finished: the parser needs tests.' in text and
                            'Ask for a focused regression test.' in text, 'draft inputs did not reach provider')
                    answer = {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': DRAFT}}]}
                    receipts.put(('text_only', None))
                else:
                    raise RuntimeError('unexpected endpoint')
                payload = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (KeyError, ValueError, RuntimeError) as error:
                receipts.put(('fixture_error', str(error)))
                self.send_error(400, 'Test input rejected')

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', receipts
        finally:
            server.shutdown()
            thread.join(timeout=3)


DRAFT = 'Add a focused parser regression test, run it, and report the actual result.'


def owned_target(ready, wait_s=0):
    u = C.WinDLL('user32', use_last_error=True)
    u.GetForegroundWindow.restype = W.HWND
    u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    u.GetWindowThreadProcessId.restype = W.DWORD
    u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    deadline = time.monotonic() + wait_s
    while True:
        pid = W.DWORD()
        hwnd = u.GetForegroundWindow()
        u.GetWindowThreadProcessId(hwnd, C.byref(pid))
        title = C.create_unicode_buffer(160)
        u.GetWindowTextW(hwnd, title, len(title))
        if (hwnd, pid.value, title.value) == (ready['hwnd'], ready['pid'], ready['title']):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('Windows did not grant the fixture foreground; no input sent')
        time.sleep(.04)


def draft(args, root, env, url, http_events):
    context = root / 'terminal-output.txt'
    context.write_text('Build finished: the parser needs tests.', encoding='utf-8')
    t = time.perf_counter_ns()
    result = subprocess.run([str(args.exe), 'draft', '--provider', 'loopback', '--endpoint', url + '/v1',
                             '--model', 'fixture', '--context-file', str(context), '--instruction',
                             'Ask for a focused regression test.', '--json'], env=env, capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, text=True, timeout=15)
    require(result.returncode == 0, 'Draft CLI failed: ' + result.stderr.strip())
    result = json.loads(result.stdout)
    require(result.get('draft') == DRAFT and result.get('submitted') is False and
            http_events.get(timeout=1) == ('text_only', None),
            'Draft output or text-only boundary mismatch')
    return {'case': 'cli-text-only-preview', 'ms': (time.perf_counter_ns() - t) / 1e6}


def direct_native_miss(args, root, env, url, http_events, *, goal='zoom in', measure=True):
    expected = {'zoom in': 1001, 'zoom out': 1002}.get(goal)
    require(expected is not None, 'must target a known owned fixture control')
    config = root / 'test.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    env = env | {'RUSTDIVE_CUA_DRIVER': str(args.cua), 'RUSTDIVE_JEV_ENDPOINT': url,
                 'RUSTDIVE_JEV_MODEL': 'fixture'}
    with ExitStack() as children:
        token = secrets.token_hex(12)
        fixture = Child(children, [sys.executable, str(Path(__file__).with_name('rustdive_pc_fixture.py')),
                                   '--token', token], env)
        ready = fixture.receive(8)
        require(ready['event'] == 'ready' and ready['token'] == token and
                ready['pid'] == fixture.proc.pid, 'fixture readiness identity mismatch')
        owned_target(ready, wait_s=2)
        client = Mcp(children, [str(args.exe), 'mcp', '--headless', '--standalone',
                               '--config', str(config), '--log', 'warn,control=info'], env)
        meta, _ = client.tool('desktop_observe', {'max_size': [640, 360]})
        observed = meta.get('active_window') or {}
        require(re.fullmatch(r'0x[0-9a-fA-F]+', observed.get('id', '')) and
                int(observed['id'], 16) == ready['hwnd'] and observed['title'] == ready['title'],
                'production observer did not see the owned HWND; no action attempted')
        owned_target(ready)
        t = time.perf_counter_ns() if measure else None
        result, packet = client.tool('desktop_act', {'action': {'click': {
            'target': {'query': goal.capitalize()}, 'button': 'left', 'count': 1}}}, allow_refusal=True)
        elapsed = (time.perf_counter_ns() - t) / 1e6 if t is not None else None
        require(not packet.get('isError'), 'Fallback action refused: ' + str(result))
        click = fixture.receive(2)
        require(click['event'] == 'marker_clicked' and click['token'] == token and
                click['pid'] == ready['pid'] and click['hwnd'] == ready['hwnd'] and
                click['button_id'] == expected and click['button_hwnd'] == ready['buttons'][str(expected)] and
                click['count'] == 1, 'Independent Win32 click receipt mismatch')
        require(http_events.get(timeout=1) == ('bounded_choice', goal), 'no matching bounded chooser request')
        require(sum('one background fallback click admitted after native miss' in line for line in client.err) == 1,
                'expected one production fallback receipt')
        owned_target(ready)
        try:
            fixture.receive(0.35)
        except queue.Empty:
            pass
        else:
            raise RuntimeError('unplanned fixture event or repeated input')
        require(http_events.empty(), 'unplanned extra chooser request')
        evidence = {'case': 'native-miss-to-cua-driver-invoke', 'goal': goal, 'control_id': expected,
                    'effect': 'one WM_COMMAND from exact fixture control', 'chooser': 'loopback protocol fixture'}
        if t is not None:
            effect_ms = (click['monotonic_ns'] - t) / 1e6
            require(0 < effect_ms <= elapsed, 'independent event outside measured action interval')
            evidence.update(ms=elapsed, independent_effect_ms=effect_ms)
        return evidence


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--exe', required=True, type=Path)
    ap.add_argument('--cua', type=Path, help='Explicit vetted cua-driver executable')
    ap.add_argument('--scratch', required=True, type=Path, help='Directory for disposable local fixture files')
    ap.add_argument('--draft-only', action='store_true')
    ap.add_argument('--draft-samples', type=int, default=1,
                    help='Measure repeated CLI preview overhead, not distinct PC tasks')
    args = ap.parse_args()
    require(os.name == 'nt' and args.exe.is_absolute() and args.exe.is_file(), 'Windows executable required')
    require(args.scratch.is_absolute() and args.scratch.is_dir(), 'Existing absolute scratch directory required')
    require(1 <= args.draft_samples <= 100, 'Specify between 1 and 100 preview samples')
    if not args.draft_only:
        require(args.cua is not None and args.cua.is_absolute() and args.cua.is_file(), 'Pinned driver required')
    # Never import any credential or prospect data into the test process.
    keep = {'SYSTEMROOT', 'WINDIR', 'PATH', 'USERPROFILE', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA'}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    with tempfile.TemporaryDirectory(prefix='rustdive-smoke-', dir=args.scratch) as folder, fixture_http() as (url, events):
        root = Path(folder)
        for child_dir in ('appdata', 'localappdata', 'temp'):
            (root / child_dir).mkdir()
        env = env | {'HOME': str(root), 'USERPROFILE': str(root), 'APPDATA': str(root / 'appdata'),
                     'LOCALAPPDATA': str(root / 'localappdata'), 'TEMP': str(root / 'temp'),
                     'TMP': str(root / 'temp')}
        previews = [draft(args, root, env, url, events)['ms'] for _ in range(args.draft_samples)]
        previews.sort()
        p95 = previews[(len(previews) * 95 + 99) // 100 - 1]
        print(json.dumps({'case': 'cli-text-only-preview', 'passed': len(previews),
                          'ms': previews, 'p50_ms': statistics.median(previews),
                          'p95_ms': p95, 'responder': 'loopback protocol fixture'}), flush=True)
        if not args.draft_only:
            print(json.dumps(direct_native_miss(args, root, env, url, events)), flush=True)


if __name__ == '__main__':
    main()
