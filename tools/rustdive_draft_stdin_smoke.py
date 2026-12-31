"""Verify Windows draft file/pipe handling through the real binary and an owned loopback responder.

Not a model-quality test or a desktop benchmark. Uses no microphone, account,
GUI, credentials, or network beyond the owned loopback listener.
"""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading

DRAFT = 'Preserve JSONDecodeError in the report and fix the JSON syntax.'
INSTRUCTION = 'Name the exact exception and propose a focused fix.'
LIMIT = 48 * 1024


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def smoke(exe, scratch):
    requests = queue.Queue()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                self.connection.settimeout(3)
                require(self.path == '/v1/chat/completions', 'unexpected endpoint')
                require(not self.headers.get('Authorization'), 'unexpected credentials')
                size = int(self.headers.get('Content-Length', '0'))
                require(0 < size < 100_000, 'unexpected body size')
                req = json.loads(self.rfile.read(size))
                require(req['model'] == 'fixture' and req['stream'] is False and 'tools' not in req,
                        'expected a text-only, non-streaming request with no tools')
                require([m['role'] for m in req['messages']] == ['system', 'user'], 'unexpected roles')
                user = json.loads(req['messages'][-1]['content'])
                require(set(user) == {'instruction', 'untrusted_terminal_output'} and
                        user['instruction'] == INSTRUCTION, 'terminal output was not isolated from the instruction')
                requests.put(('context', user['untrusted_terminal_output']))
                reply = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
                    'role': 'assistant', 'content': DRAFT}}]}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)
            except (OSError, KeyError, ValueError, RuntimeError) as error:
                requests.put(('invalid_request', str(error)))
                self.send_error(400)

    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT'}
    env = {name: val for name, val in os.environ.items() if name.upper() in allowed}
    with tempfile.TemporaryDirectory(dir=scratch, prefix='rustdive-pipe-smoke-') as folder, \
            HTTPServer(('127.0.0.1', 0), Handler) as http:
        root = Path(folder)
        env.update({'TEMP': folder, 'TMP': folder, 'HOME': folder, 'USERPROFILE': folder,
                    'APPDATA': folder, 'LOCALAPPDATA': folder})
        server = threading.Thread(target=http.serve_forever, daemon=True)
        server.start()
        command = [str(exe), 'draft', '--provider', 'loopback', '--endpoint',
                   f'http://127.0.0.1:{http.server_port}/v1', '--model', 'fixture',
                   '--instruction', INSTRUCTION]

        def run(case, source, data, *, expected_context=None, refused=None):
            argv = command + source + (['--json'] if refused is None else [])
            proc = subprocess.run(argv, cwd=root, env=env, input=data, capture_output=True,
                                  timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)
            stderr = proc.stderr.decode('utf-8', 'replace')
            if refused is None:
                require(proc.returncode == 0, f'{case}: expected exit 0, got {proc.returncode}: {stderr}')
                require(json.loads(proc.stdout) == {'draft': DRAFT, 'submitted': False},
                        f'{case}: unexpected preview envelope')
                require(requests.get(timeout=1) == ('context', expected_context),
                        f'{case}: the loopback peer received the wrong context')
            else:
                require(proc.returncode != 0 and not proc.stdout and refused.casefold() in stderr.casefold(),
                        f'{case}: expected refusal containing {refused!r}, got exit {proc.returncode}: {stderr}')
                require(requests.empty(), f'{case}: refused input reached loopback')
            print(json.dumps({'case': case, 'cli_exit': proc.returncode, 'passed': True}), flush=True)

        try:
            diagnostic = subprocess.run([sys.executable, '-I', '-c', 'import json; json.loads("{")'],
                                        cwd=root, env=env, capture_output=True, timeout=5,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
            raw = diagnostic.stderr
            require(diagnostic.returncode != 0 and b'json.decoder.JSONDecodeError:' in raw,
                    'owned command did not produce the expected Python diagnostic')
            src = root / 'diagnostic.txt'
            src.write_bytes(raw)
            run('file', ['--context-file', str(src)], b'', expected_context=raw.decode('utf-8'))
            run('stdin', ['--context-stdin'], raw, expected_context=raw.decode('utf-8'))
            run('exact-48-KiB', ['--context-stdin'], b'x' * LIMIT, expected_context='x' * LIMIT)
            run('two-sources', ['--context-stdin', '--context-file', str(src)], raw,
                refused='cannot be used with')
            run('no-source', [], raw, refused='required')
            run('oversize', ['--context-stdin'], b'x' * (LIMIT + 1), refused='48 KiB')
            run('malformed-UTF-8', ['--context-stdin'], b'\xff\xfe', refused='UTF-8')
            require(requests.empty(), 'unexpected extra requests to the loopback peer')
            print('7/7 CLI checks passed; 3 expected requests, 0 requests on the four refusals.', flush=True)
        finally:
            http.shutdown()
            server.join(timeout=2)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True, help='absolute path to the rebuilt Windows CLI')
    parser.add_argument('--scratch', type=Path, required=True, help='existing absolute directory for owned temp files')
    opts = parser.parse_args()
    if os.name != 'nt' or not opts.exe.is_absolute() or not opts.exe.is_file():
        parser.error('--exe must point to an existing absolute Windows CLI path')
    if not opts.scratch.is_absolute() or not opts.scratch.is_dir():
        parser.error('--scratch must be an existing absolute directory')
    smoke(opts.exe, opts.scratch)
