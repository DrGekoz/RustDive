#!/usr/bin/env python3
"""Observe a real, disposable Pi TUI over Windows ConPTY; no desktop input."""
import argparse
from contextlib import contextmanager, suppress
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

from winpty import PtyProcess

PROMPT = 'Name the fixture diagnostic without executing anything.'
OUTPUT = 'The current failure is ValueError from fixture.py.'
INSTRUCTION = 'Ask for a focused regression test.'
DRAFT = 'Investigate ValueError in fixture.py and add a focused regression test.'
DRAFT_BAD = 'Invalid\ndraft'
MODEL = 'rustdive-owned-pi-editor-fixture'
ESCAPE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\)')


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


@contextmanager
def witness():
    receipts = []
    lock = threading.Lock()
    draft_pending = threading.Event()
    allow_pending_reply = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.connection.settimeout(5)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                require(self.path == '/v1/chat/completions' and 0 < size <= 96 * 1024, 'request envelope')
                body = json.loads(self.rfile.read(size))
                require(body['model'] == MODEL and not body.get('tools') and not body.get('tool_choice'), 'model or tools')
                messages = body['messages']
                user = messages[-1]['content']
                if isinstance(user, list):
                    require(len(user) == 1 and user[0].get('type') == 'text', 'non-text input')
                    user = user[0]['text']
                is_agent = body.get('stream') is True
                with lock:
                    next_receipt = len(receipts)
                    if is_agent:
                        require(next_receipt == 0 and user == PROMPT, 'unexpected Pi submission')
                        receipts.append('pi_output')
                    else:
                        require(next_receipt in (1, 2, 3, 4) and len(messages) == 2 and json.loads(user) == {
                            'untrusted_terminal_output': OUTPUT, 'instruction': INSTRUCTION}, 'wrong RustDive context')
                        receipts.append({1: 'invalid_preview', 2: 'pending_preview'}.get(next_receipt, 'valid_preview'))
                if next_receipt == 2:
                    draft_pending.set()
                    require(allow_pending_reply.wait(8), 'pending preview was not released')
                reply = DRAFT_BAD if next_receipt == 1 else DRAFT
                if is_agent:
                    entries = [dict(index=0, delta=dict(role='assistant', content=OUTPUT), finish_reason=None),
                               dict(index=0, delta={}, finish_reason='stop')]
                    events = [dict(id='chatcmpl-local', object='chat.completion.chunk', model=MODEL, choices=[c]) for c in entries]
                    data = (''.join('data: ' + json.dumps(event) + '\n\n' for event in events) + 'data: [DONE]\n\n').encode()
                else:
                    data = json.dumps(dict(choices=[dict(index=0, message=dict(role='assistant', content=reply), finish_reason='stop')])).encode()
                try:
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream' if is_agent else 'application/json')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    # A cancelled composer can close its HTTP connection.
                    if next_receipt != 2:
                        raise
            except (OSError, TypeError, KeyError, ValueError, RuntimeError):
                with lock:
                    receipts.append('unexpected_or_invalid_request')
                with suppress(OSError):
                    self.send_error(422)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1', receipts, draft_pending, allow_pending_reply
        finally:
            allow_pending_reply.set()
            server.shutdown()
            worker.join(5)


class Terminal:
    def __init__(self, argv, cwd, env):
        self.process = PtyProcess.spawn([str(arg) for arg in argv], cwd=str(cwd), env=env, dimensions=(38, 140))
        self.output = ''
        self.change = threading.Condition()
        self.done = False
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()

    def read(self):
        try:
            while True:
                block = self.process.read(4096)
                if not block:  # pywinpty's internal heartbeat, not EOF
                    continue
                with self.change:
                    self.output = (self.output + block)[-262144:]
                    self.change.notify_all()
        except (EOFError, OSError):
            pass
        finally:
            with self.change:
                self.done = True
                self.change.notify_all()

    def wait(self, indicator, start=0, timeout=15):
        with self.change:
            end = time.monotonic() + timeout
            while True:
                if indicator in ESCAPE.sub('', self.output[start:]):
                    return len(self.output)
                remaining = end - time.monotonic()
                require(not self.done and remaining > 0, f'ConPTY did not render expected stage: {indicator}')
                self.change.wait(remaining)

    def enter(self, text=''):
        if text:
            self.process.write(text)
            time.sleep(.18)
        self.process.write('\r')

    def close(self):
        # Close precisely this pseudoconsole session; do not touch any real terminal.
        self.process.close(force=True)
        self.reader.join(3)


def exercise(args, report):
    with tempfile.TemporaryDirectory(dir=args.scratch, prefix='rustdive-pi-editor-') as work, witness() as (endpoint, requests, draft_pending, allow_pending_reply):
        work = Path(work)
        profile = work / 'agent'
        profile.mkdir()
        (profile / 'models.json').write_text(json.dumps({'providers': {'rd-owned': {
            'baseUrl': endpoint, 'api': 'openai-completions', 'apiKey': 'owned-fixture-placeholder',
            'compat': {'supportsDeveloperRole': False, 'supportsReasoningEffort': False},
            'models': [{'id': MODEL, 'name': MODEL, 'contextWindow': 8192, 'maxTokens': 100, 'reasoning': False}]}}}), encoding='utf-8')
        env = {key: value for key, value in os.environ.items() if key.upper() in {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT'}}
        env.update({key: str(work) for key in ('HOME', 'USERPROFILE', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA')})
        env.update({'PI_OFFLINE': '1', 'TERM': 'xterm-256color', 'RUSTDIVE_PI_EXE': str(args.exe),
                    'RUSTDIVE_PI_ENDPOINT': endpoint, 'RUSTDIVE_PI_MODEL': MODEL})
        options = [args.node, args.pi_cli, '--offline', '--no-approve', '--agent-dir', profile, '--no-session', '--no-skills',
                   '--no-extensions', '--no-mcp', '--no-prompt-templates', '--no-tools', '--no-context-files',
                   '--tui-mode', 'regular', '--provider', 'rd-owned', '--model', MODEL, '--thinking', 'off',
                   '-e', args.extension]
        with args.exe.open('rb') as executable:
            report['exe_sha256'] = hashlib.file_digest(executable, 'sha256').hexdigest()
        version = subprocess.run([str(args.node), str(args.pi_cli), '--offline', '--version'], cwd=work, env=env,
                                 timeout=10, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
        require(version.returncode == 0 and re.fullmatch(r'\d+\.\d+\.\d+', version.stdout.strip()), 'Pi version unverified')
        report['pi_version'] = version.stdout.strip()
        vt = Terminal(options, work, env)
        try:
            vt.wait(MODEL)
            vt.enter(PROMPT)
            start = vt.wait(OUTPUT)
            time.sleep(.35)  # leave the streaming state before the extension command
            command = f'/rustdive-draft {INSTRUCTION}'
            vt.enter(command)
            start = vt.wait('Local RustDive did not return a valid unsent draft.', start)
            require(requests == ['pi_output', 'invalid_preview'], 'invalid response was not witnessed')
            report['multiline_refused'] = True
            vt.enter(command)
            require(draft_pending.wait(8), 'pending composer request not witnessed')
            vt.process.write('WITNESS-KEPT')
            start = vt.wait('WITNESS-KEPT', start)
            allow_pending_reply.set()
            time.sleep(.65)
            with vt.change:
                require('Keep editor empty' not in ESCAPE.sub('', vt.output[start:]),
                        'preview survived terminal input while drafting')
            vt.process.write('\x15')  # Clear only this synthetic editor line before the next case.
            report['typing_cancelled_pending_preview'] = True
            time.sleep(.15)
            vt.enter(command)
            start = vt.wait('Keep editor empty', start)
            vt.enter()
            time.sleep(.25)
            vt.enter(command)
            start = vt.wait('Keep editor empty', start)
            # Confirm the second option solely inside this disposable PTY.
            vt.process.write('\x1b[B')
            time.sleep(.18)
            vt.enter()
            start = vt.wait('RustDive draft staged; not submitted.', start)
            vt.process.write(' WITNESS-SUFFIX')
            vt.wait(DRAFT + ' WITNESS-SUFFIX', start)
            time.sleep(.35)
            require(requests == ['pi_output', 'invalid_preview', 'pending_preview', 'valid_preview', 'valid_preview'],
                    'expected only one Pi model call; a draft was submitted or the preview path was wrong')
            report.update({'exact_live_pi_output': True, 'empty_on_default_confirmation': True,
                           'independent_edit_render': True, 'submitted': False, 'requests': list(requests)})
        finally:
            vt.close()
            report['owned_terminal_stopped'] = not vt.process.isalive()
            report['requests'] = list(requests)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('exe', 'node', 'pi-cli', 'extension', 'scratch', 'report'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    if (sys.platform != 'win32' or not args.scratch.is_absolute() or not args.scratch.is_dir() or
        not args.report.is_absolute() or args.report.exists() or args.report.resolve().parent != args.scratch.resolve() or
        not all(p.is_absolute() and p.is_file() for p in (args.exe, args.node, args.pi_cli, args.extension))):
        parser.error('use absolute executables and a new report in an existing private scratch directory')
    report = {'kind': 'rustdive-interactive-pi-editor-v1', 'release_corpus_credit': 0, 'window_input': False,
              'windows_build': sys.getwindowsversion().build}
    try:
        exercise(args, report)
        report['passed'] = report['owned_terminal_stopped'] is True
    except (OSError, ValueError, RuntimeError) as error:
        report.update(passed=False, reason=str(error) if type(error) is RuntimeError else type(error).__name__)
    rendered = json.dumps(report, indent=2)
    with args.report.open('x', encoding='utf-8') as output:
        output.write(rendered + '\n')
    print(rendered, flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
