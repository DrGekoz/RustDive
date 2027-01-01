#!/usr/bin/env python3
"""Run the real Hermes Ink build in an owned Windows ConPTY with a loopback peer.

Terminal mouse/focus events are fixtures, not physical Windows input. Never
attach to another process or write to a real user's terminal or profile.
"""
import argparse
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time

# With -I the sibling module isn't on sys.path. Only use this repository's harness.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from rustdive_hermes_gateway_smoke import gateway, owned_env
from rustdive_pi_editor_smoke import Terminal

INITIAL = 'Report the owned fixture result.'
CONTEXT = 'The owned test reported JSONDecodeError.'
INSTRUCTION = 'Name the exact failure and suggest a regression test.'
DRAFT = 'Add a regression test preserving JSONDecodeError on a missing delimiter.'
CONFIRMED = 'Confirmed test request received.'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


@contextmanager
def witness():
    receipts = queue.Queue()
    final = threading.Event()

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.connection.settimeout(3)
            try:
                length = int(self.headers['Content-Length'])
                if self.path == '/api/show' and 0 < length <= 1024:
                    require(json.loads(self.rfile.read(length)).get('name') == 'fixture', 'wrong metadata model')
                    # Hermes probes whether a loopback peer is Ollama. This fixture is not.
                    self.send_error(404)
                    return
                require(self.path == '/v1/chat/completions' and 0 < length <= 512_000,
                        f'unexpected synthetic provider route {self.path!r} or body size {length}')
                body = json.loads(self.rfile.read(length))
                require(body['model'] == 'fixture', 'wrong composer or agent model: ' + repr(body.get('model')))
                messages = body['messages']
                text = next(m['content'] for m in reversed(messages) if m['role'] == 'user')
                if isinstance(text, list):
                    text = ''.join(part.get('text', '') for part in text if part.get('type') == 'text')
                stream = body.get('stream') is True
                is_agent = text in (INITIAL, DRAFT) or stream
                if is_agent:
                    if text not in (INITIAL, DRAFT):
                        raise RuntimeError(f'unexpected synthetic Hermes submission: {text[:160]!r}')
                    reply = CONTEXT if text == INITIAL else CONFIRMED
                    if text == DRAFT:
                        final.set()
                    receipts.put(('prompt', text))
                    choice = [{'index': 0, 'delta': {'role': 'assistant', 'content': reply}, 'finish_reason': None},
                              {'index': 0, 'delta': {}, 'finish_reason': 'stop'}]
                    data = (''.join('data: ' + json.dumps({'id': 'owned-tui-completion',
                            'object': 'chat.completion.chunk', 'model': 'fixture', 'choices': [row]}) + '\n\n'
                            for row in choice) + 'data: [DONE]\n\n').encode()
                    if not stream:
                        data = json.dumps({'id': 'owned-tui-completion', 'object': 'chat.completion',
                                           'model': 'fixture', 'choices': [{'index': 0, 'finish_reason': 'stop',
                                           'message': {'role': 'assistant', 'content': reply}}]}).encode()
                else:
                    require(len(messages) == 2 and not {'tools', 'tool_choice', 'functions'}.intersection(body),
                            'draft request includes unexpected context or tools')
                    require(not any(k in self.headers for k in ('Authorization', 'Cookie', 'X-Api-Key')),
                            'draft request includes credentials')
                    require(json.loads(text) == {'instruction': INSTRUCTION, 'untrusted_terminal_output': CONTEXT},
                            'draft request did not contain the exact completed reply')
                    receipts.put(('draft', CONTEXT))
                    data = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
                        'role': 'assistant', 'content': DRAFT}}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, StopIteration) as error:
                receipts.put(('peer_error', str(error)))
                with suppress(OSError):
                    self.send_error(422)

    with ThreadingHTTPServer(('127.0.0.1', 0), Peer) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}/v1', receipts, final
        finally:
            server.shutdown()
            thread.join(3)


class Screen:
    """Minimal CSI cursor/erase witness for the disposable Ink renderer's ASCII controls."""
    width, height = 140, 38

    def __init__(self, output):
        self.reset()
        pos = 0
        while pos < len(output):
            ch = output[pos]
            pos += 1
            if ch == '\x1b':
                if pos >= len(output):
                    break
                command = output[pos]
                pos += 1
                if command == '[':
                    start = pos
                    while pos < len(output) and not '@' <= output[pos] <= '~':
                        pos += 1
                    if pos < len(output):
                        self.csi(output[start:pos], output[pos])
                        pos += 1
                elif command in (']', 'P', '_', '^'):
                    while pos < len(output):
                        if output[pos] == '\x07':
                            pos += 1
                            break
                        if output[pos:pos+2] == '\x1b\\':
                            pos += 2
                            break
                        pos += 1
                elif command in ('(', ')', '#', '%'):
                    pos += 1
            elif ch == '\r':
                self.x = 0
            elif ch in ('\n', '\x0b', '\x0c'):
                self.down()
            elif ch == '\b':
                self.x = max(0, self.x-1)
            elif ch == '\t':
                self.x = min(self.width, (self.x//8+1)*8)
            elif ch.isprintable():
                if self.x >= self.width:
                    self.x = 0
                    self.down()
                self.grid[self.y][self.x] = ch
                self.x += 1

    def reset(self):
        self.grid = [[' ']*self.width for _ in range(self.height)]
        self.x = self.y = 0
        self.saved = (0, 0)

    def down(self):
        if self.y == self.height-1:
            self.grid.pop(0)
            self.grid.append([' ']*self.width)
        else:
            self.y += 1

    def csi(self, raw, command):
        if raw.startswith('?'):
            if raw == '?1049' and command == 'h':
                self.reset()
            return
        if any(not c.isascii() or not (c.isdigit() or c == ';') for c in raw):
            return
        values = [int(v or 0) for v in raw.split(';')]
        p = values[0]
        n = p or 1
        if command in ('H', 'f'):
            self.y = min(self.height-1, n-1)
            self.x = min(self.width-1, ((values[1] if len(values)>1 else 1) or 1)-1)
        if command == 'd': self.y = min(self.height-1, n-1)
        if command == 'G': self.x = min(self.width-1, n-1)
        if command in ('A','F'): self.y = max(0, self.y-n)
        if command in ('B','E'): self.y = min(self.height-1, self.y+n)
        if command in ('F','E'): self.x = 0
        if command == 'C': self.x = min(self.width-1, self.x+n)
        if command == 'D': self.x = max(0, self.x-n)
        if command == 's': self.saved = (self.x,self.y)
        if command == 'u': self.x,self.y = self.saved
        if command in ('J', 'K', 'X'):
            if command == 'X':
                start, end = self.x, min(self.width, self.x+n)
            else:
                height = self.height if command == 'J' else 1
                offset = self.y*self.width if command == 'J' else 0
                start = 0 if p else offset+self.x
                end = offset+self.x+1 if p == 1 else height*self.width
            for i in range(start, end):
                y, x = divmod(i, self.width)
                self.grid[y if command == 'J' else self.y][x] = ' '

    def find(self, text):
        matches = [(line.find(text)+1, row+1) for row, cells in enumerate(self.grid)
                   if text in (line := ''.join(cells))]
        return matches[0] if len(matches) == 1 else None

    def text(self):
        return '\n'.join(''.join(row).rstrip() for row in self.grid)


def wait_screen(vt, label, present=True, timeout=20):
    deadline = time.monotonic() + timeout
    with vt.change:
        while True:
            screen = Screen(vt.output)
            point = screen.find(label)
            if (point is not None) == present:
                return point
            remaining = deadline - time.monotonic()
            if remaining <= 0 or vt.done:
                raise RuntimeError(f'expected {label!r} present={present}; owned synthetic screen:\n{screen.text()}')
            vt.change.wait(remaining)


def click(vt, label):
    x, y = wait_screen(vt, label)
    # The paired protocol events are written only to the ConPTY we spawned.
    vt.process.write(f'\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m')


def exercise(args):
    with tempfile.TemporaryDirectory(dir=args.scratch, prefix='rustdive-ink-') as work, witness() as (endpoint, receipts, final):
        work = Path(work)
        with gateway(args, 'host', endpoint, work):
            env = owned_env(work, args.hermes_repo)
            env.update(HERMES_PYTHON=str(args.python), HERMES_CWD=str(work), TERM='xterm-256color',
                       HERMES_TUI_MOUSE_TRACKING='1', HERMES_TUI_PROVIDER='custom', HERMES_MODEL='fixture',
                       HERMES_TUI_RUSTDIVE_DRAFT='1')
            vt = Terminal([args.node, args.entry], work, env)
            try:
                vt.wait('fixture', timeout=30)
                vt.process.write('\x1b[I')
                vt.enter(INITIAL)
                seed = receipts.get(timeout=20)
                require(seed == ('prompt', INITIAL), f'wrong seed turn: {seed!r}')
                wait_screen(vt, CONTEXT, timeout=25)
                wait_screen(vt, 'ready', timeout=25)
                # Provider output can appear while persistence is still running. Arm
                # only after the current screen is idle, and report focus after startup.
                vt.process.write('\x1b[I')
                command = '/rustdive-draft ' + INSTRUCTION
                vt.enter(command)
                wait_screen(vt, args.choose_label)
                if not receipts.empty():
                    raise RuntimeError(f'unexpected provider receipt before selection: {receipts.get_nowait()!r}')
                click(vt, args.choose_label)
                require(receipts.get(timeout=20) == ('draft', CONTEXT), 'wrong cancelled draft')
                wait_screen(vt, args.send_label)
                vt.process.write('\r')
                wait_screen(vt, args.send_label, False)
                require(not final.wait(.6) and receipts.empty(), 'Enter submitted the draft')
                vt.enter(command)
                click(vt, args.choose_label)
                require(receipts.get(timeout=20) == ('draft', CONTEXT), 'wrong focus-loss draft')
                wait_screen(vt, args.send_label)
                vt.process.write('\x1b[O')
                wait_screen(vt, args.send_label, False)
                require(not final.wait(.6) and receipts.empty(), 'terminal blur submitted the draft')
                vt.process.write('\x1b[I')
                vt.enter(command)
                click(vt, args.choose_label)
                require(receipts.get(timeout=20) == ('draft', CONTEXT), 'wrong cancel draft')
                wait_screen(vt, args.send_label)
                click(vt, args.cancel_label)
                wait_screen(vt, args.send_label, False)
                require(not final.wait(.6) and receipts.empty(), 'Cancel submitted the draft')
                vt.enter(command)
                click(vt, args.choose_label)
                require(receipts.get(timeout=20) == ('draft', CONTEXT), 'wrong preview context')
                wait_screen(vt, args.send_label)
                wait_screen(vt, DRAFT, timeout=8)
                click(vt, args.send_label)
                try:
                    last = receipts.get(timeout=20)
                except queue.Empty as exc:
                    raise RuntimeError('confirmation yielded no provider receipt; owned synthetic screen:\n'
                                       + Screen(vt.output).text()) from exc
                require(last == ('prompt', DRAFT), f'confirmation did not send the exact draft: {last!r}')
                wait_screen(vt, CONFIRMED, timeout=20)
                require(receipts.empty(), 'extra model or draft request')
            finally:
                vt.close()
    print(json.dumps({'transport': 'owned_windows_conpty', 'physical_input': False, 'blur_submitted': False,
                      'loopback': True, 'enter_submitted': False, 'cancel_submitted': False,
                      'exact_confirmed_draft_sent_once': True}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('hermes-repo', 'scratch', 'node', 'entry', 'exe'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--python', type=Path, default=Path(sys.executable))
    parser.add_argument('--choose-label', default='[Draft in this pane]')
    parser.add_argument('--send-label', default='[Send this draft]')
    parser.add_argument('--cancel-label', default='[Cancel]')
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('this smoke test requires Windows ConPTY')
    for name in ('hermes_repo', 'scratch', 'node', 'entry', 'exe', 'python'):
        value = getattr(args, name)
        if not value.is_absolute():
            parser.error(name + ' must be an absolute path')
        setattr(args, name, value.resolve(strict=True))
    exercise(args)
