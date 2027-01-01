"""One untimed RD-088/GX-088 pilot on a disposable GitHub Windows 2022 desktop.

python -I -B tools/rustdive_browser_page_source.py --browser edge --scratch RUNNER_TEMP --exe ABSOLUTE_RUSTDIVE_EXE --private-loopback-witness

Use --browser opera-gx for the same scenario. The private DevTools endpoint
is explicit opt-in, exclusively to observe the current fresh owned instance.
It never navigates, activates, injects input, or reads served source bytes.
Host qualification and foreground samples are not an atomic OS input lock.
These supplemental receipts are not corpus results or timing evidence.
"""
import argparse
import base64
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import re
import runpy
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time


HERE = Path(__file__).resolve().parent
SHARED = runpy.run_path(str(HERE / 'rustdive_edge_acceptance.py'))
FORM = runpy.run_path(str(HERE / 'rustdive_edge_form.py'))
BROWSER = SHARED['PILOT_BROWSER']
Refusal, require = SHARED['Refusal'], SHARED['require']
CORPUS = {
    'id': 'RD-088', 'task_key': 'browser-local-page-source', 'app': 'Microsoft Edge',
    'version': 'Chromium-based Edge', 'start': 'Offline HTML page containing a known source comment',
    'action': 'Open page source', 'route': 'native',
    'discriminator': 'Source view displays the known comment absent from rendered page',
    'cleanup': 'Close disposable profile and delete files',
}
# Published Windows shortcuts: support.microsoft.com/en-us/edge/keyboard-shortcuts-in-microsoft-edge
# and help.opera.com/en/latest/shortcuts/. No alternate shortcut or opener.
CHORD = ('Ctrl', 'u')
HEADING = 'RustDive local page source fixture'
TOKEN = r'RD088-[0-9a-f]{24}'
TARGET_ID = r'[0-9A-Fa-f]{32}'
FIXTURE_URL = r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/' + TOKEN + r'/source\.html'
CSP = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
WS_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
MAX_FRAME = 8192
MAX_INVENTORY = 65536


def stamp():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def comment_text(nonce):
    return '<!-- RD088-SOURCE-' + nonce + ' -->'


def fixture_html(token, nonce):
    require(re.fullmatch(TOKEN, token) and re.fullmatch(r'[0-9a-f]{32}', nonce), 'invalid_fixture_nonces')
    # The source nonce is independent of the URL/caption nonce. It occurs once,
    # before the head so its source row can fit in the visible viewport.
    return ('<!doctype html>\n' + comment_text(nonce) + '\n<html lang="en"><head><meta charset="utf-8">'
            f'<title>{token}-PAGE</title></head><body><h1>{HEADING}</h1></body></html>\n')


class Fixture:
    def __init__(self, token, nonce):
        self.title, self.comment = token + '-PAGE', comment_text(nonce)
        self.path = '/' + token + '/source.html'
        self.html = fixture_html(token, nonce).encode('ascii')
        self.requests = 0
        self.lock = threading.Lock()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def log_message(self, *_args):
                pass

            def do_GET(self):
                # At most one normal GET plus an optional source-mode refetch of
                # identical bytes. Neither number proves what the tab displayed.
                good = (self.path == fixture.path and
                        self.headers.get_all('Host') == [fixture.host] and
                        not self.headers.get_all('Transfer-Encoding') and
                        not self.headers.get_all('Content-Length'))
                status = 404
                if good:
                    with fixture.lock:
                        fixture.requests += 1
                        status = 200 if fixture.requests <= 2 else 409
                payload = fixture.html if status == 200 else b''
                self.send_response(status)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Security-Policy', CSP)
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                if payload:
                    try:
                        self.wfile.write(payload)
                    except OSError:
                        pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.server.server_port
        self.host = f'127.0.0.1:{self.port}'
        self.url = 'http://' + self.host + self.path
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def count(self):
        with self.lock:
            return self.requests


def active_port(data, fixture_port):
    uuid = rb'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
    match = re.fullmatch(rb'([1-9][0-9]{0,4})\r?\n/devtools/browser/' + uuid + rb'(?:\r?\n)?', data)
    require(match and 1024 <= int(match[1]) <= 65535 and int(match[1]) != fixture_port,
            'not_exact_private_devtools_active_port')
    return int(match[1])


def listeners():
    """Get numeric listening endpoints and PIDs from Windows, including IPv6."""
    D = W.DWORD
    A4, A6 = C.c_ubyte * 4, C.c_ubyte * 16

    class Row4(C.Structure):
        _fields_ = [('state', D), ('address', A4), ('port', D), ('remote', A4), ('remote_port', D), ('pid', D)]

    class Row6(C.Structure):
        _fields_ = [('address', A6), ('scope', D), ('port', D), ('remote', A6), ('remote_scope', D),
                    ('remote_port', D), ('state', D), ('pid', D)]

    query = C.WinDLL('iphlpapi', use_last_error=True).GetExtendedTcpTable
    query.argtypes = (W.LPVOID, C.POINTER(D), W.BOOL, D, D, D)
    query.restype = D
    for family, layout in ((socket.AF_INET, Row4), (socket.AF_INET6, Row6)):
        needed = D()
        # TCP_TABLE_OWNER_PID_LISTENER = 3. The table begins with a DWORD count.
        require(query(None, C.byref(needed), False, family, 3, 0) == 122 and 4 <= needed.value <= 4 * 1024 * 1024,
                'tcp_listener_table_unavailable')
        buffer = C.create_string_buffer(needed.value)
        require(query(buffer, C.byref(needed), False, family, 3, 0) == 0, 'tcp_listener_table_read_failed')
        count = D.from_buffer(buffer).value
        width = C.sizeof(layout)
        require(4 + count * width <= len(buffer), 'tcp_listener_table_bad_size')
        for i in range(count):
            row = layout.from_buffer(buffer, 4 + i * width)
            yield socket.inet_ntop(family, bytes(row.address)), socket.ntohs(row.port & 0xffff), row.pid


def validate_listeners(rows, port, pid):
    selected = [(addr, owner) for addr, bound, owner in rows if bound == port]
    require(selected.count(('127.0.0.1', pid)) == 1 and len(selected) == len(set(selected)) and
            all(owner == pid and addr in ('127.0.0.1', '::1') for addr, owner in selected),
            'private_devtools_listener_not_exclusive_loopback_owned_pid')


def profile_file(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and
            path.resolve(strict=True) == path, 'disposable_profile_file_not_regular_owned_path')
    return info


def strict_json(raw):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), 'duplicate_private_witness_json_key')
        return result

    def invalid(_value):
        raise Refusal('invalid_private_witness_json_number')

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, RecursionError):
        raise Refusal('invalid_private_witness_json') from None


def select_target(rows, url, port, baseline=None):
    require(isinstance(rows, list) and len(rows) <= 64 and all(isinstance(row, dict) for row in rows),
            'devtools_inventory_invalid')
    pages = {}
    for row in rows:
        if row.get('type') != 'page':
            continue
        actual, ident = row.get('url'), row.get('id')
        # Do not attach to, log, or reclassify any unrelated target.
        require(actual in (url, 'view-source:' + url), 'unexpected_page_in_disposable_instance')
        require(actual not in pages and isinstance(ident, str) and re.fullmatch(TARGET_ID, ident) and
                ident not in pages.values() and
                row.get('webSocketDebuggerUrl') == f'ws://127.0.0.1:{port}/devtools/page/{ident}',
                'ambiguous_or_untrusted_devtools_page_target')
        pages[actual] = ident
    source = pages.get('view-source:' + url)
    if baseline is None:
        require(source is None, 'source_target_already_existed_before_input')
        return pages.get(url)
    require(pages.get(url) == baseline, 'original_page_target_changed_after_input')
    return source


def read_request(url, source):
    match = re.fullmatch(FIXTURE_URL, url)
    require(match and int(match[1]) <= 65535, 'private_witness_url_not_exact_fixture')
    # Chromium HTMLViewSourceDocument emits td.line-content span.html-comment
    # text, not HTML comment nodes. The native virtual URL is separately tested
    # in the target inventory: the renderer can expose the underlying URL here.
    # No expected comment is passed to the renderer. All operations are reads
    # (the engine is also asked to reject side effects); nothing scrolls/focuses.
    expression = '''(() => {
  const href = location.href, expected = __URL__, source = __SOURCE__;
  if (href !== expected && !(source && href === 'view-source:' + expected)) return null;
  const ready = document.readyState === 'complete';
  const visible = document.visibilityState === 'visible';
  const focused = document.hasFocus();
  if (!ready || !visible || !focused || window !== top || !document.body) return null;
  const selector = 'td.line-content > span.html-comment';
  const comments = document.querySelectorAll(selector);
  const element = source ? (comments.length === 1 ? comments[0] : null) : document.querySelector('body > h1');
  if (!element || (!source && comments.length !== 0)) return null;
  const rect = element.getBoundingClientRect();
  // Chromium 142 does not mark checkVisibility() side-effect-free. These
  // CSSOM getters are marked read-only even there. Both documents are fixed
  // layouts, with no page-supplied styles, iframes, or overlays.
  let painted = true;
  let ancestor = element;
  for (let depth = 0; ancestor && depth < 16; depth++, ancestor = ancestor.parentElement) {
    const style = getComputedStyle(ancestor);
    if (style.visibility !== 'visible' || style.opacity !== '1' ||
        style.display === 'none' || style['content-visibility'] === 'hidden') painted = false;
  }
  const in_viewport = painted && !ancestor && rect.width > 0 && rect.height > 0 &&
      rect.left >= 0 && rect.top >= 0 && rect.right <= innerWidth && rect.bottom <= innerHeight;
  // textContent of an element has textual descendants, not comment-node bytes.
  const text = (source ? element : document.body).textContent;
  if (typeof text !== 'string' || text.length > 128) return null;
  return source ? {href, ready, visible, focused, in_viewport, surface:'source', count:comments.length, text} :
      {href, ready, visible, focused, in_viewport, surface:'normal', title:document.title, text:text.trim()};
})()'''.replace('__URL__', json.dumps(url)).replace('__SOURCE__', 'true' if source else 'false')
    return {'id': 1, 'method': 'Runtime.evaluate', 'params': {
        'expression': expression, 'returnByValue': True, 'silent': True, 'throwOnSideEffect': True,
        'allowUnsafeEvalBlockedByCSP': False, 'timeout': 1000,
    }}


def validate_sample(sample, fixture, source):
    base = {'href', 'ready', 'visible', 'focused', 'in_viewport', 'surface', 'text'}
    if (not isinstance(sample, dict) or set(sample) != base | ({'count'} if source else {'title'}) or
            not all(sample[k] is True for k in ('ready', 'visible', 'focused', 'in_viewport'))):
        return False
    if source:
        return (sample['surface'] == 'source' and sample['href'] in (fixture.url, 'view-source:' + fixture.url) and
                type(sample['count']) is int and sample['count'] == 1 and sample['text'] == fixture.comment)
    return (sample['surface'] == 'normal' and sample['href'] == fixture.url and sample['title'] == fixture.title and
            sample['text'] == HEADING and fixture.comment not in sample['text'])


def render_read(port, ident, url, source, guard):
    """One bounded WebSocket exchange. No generic command or endpoint parameter."""
    require(re.fullmatch(TARGET_ID, ident), 'invalid_private_witness_target_id')
    payload = json.dumps(read_request(url, source), separators=(',', ':')).encode('ascii')
    require(126 <= len(payload) <= MAX_FRAME, 'private_witness_request_size')
    key = base64.b64encode(secrets.token_bytes(16))
    accept = base64.b64encode(hashlib.sha1(key + WS_GUID, usedforsecurity=False).digest())
    deadline = time.monotonic() + 3
    guard()
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=2) as peer:
            incoming = bytearray()

            def receive():
                budget = deadline - time.monotonic()
                require(budget > 0, 'private_devtools_socket_timeout')
                peer.settimeout(budget)
                chunk = peer.recv(4096)
                require(chunk, 'private_devtools_socket_closed')
                incoming.extend(chunk)

            def take(n):
                while len(incoming) < n:
                    receive()
                data = bytes(incoming[:n])
                del incoming[:n]
                return data

            peer.sendall(f'GET /devtools/page/{ident} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'.encode('ascii') +
                         b'Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n'
                         b'Sec-WebSocket-Key: ' + key + b'\r\n\r\n')
            while (boundary := incoming.find(b'\r\n\r\n')) < 0 and len(incoming) < MAX_FRAME:
                receive()
            require(0 < boundary < MAX_FRAME, 'private_websocket_handshake_size')
            lines = take(boundary + 4)[:-4].split(b'\r\n')
            require(lines[0].startswith(b'HTTP/1.1 101 '), 'private_websocket_upgrade_refused')
            headers = {}
            for line in lines[1:]:
                field, delim, value = line.partition(b':')
                require(delim and field.lower() not in headers, 'invalid_private_websocket_header')
                headers[field.lower()] = value.strip()
            require(headers.get(b'upgrade', b'').lower() == b'websocket' and
                    b'upgrade' in [v.strip().lower() for v in headers.get(b'connection', b'').split(b',')] and
                    headers.get(b'sec-websocket-accept') == accept and b'sec-websocket-extensions' not in headers and
                    b'sec-websocket-protocol' not in headers, 'private_websocket_identity_mismatch')
            guard()
            require(time.monotonic() < deadline, 'private_devtools_socket_timeout')
            mask = secrets.token_bytes(4)
            peer.settimeout(deadline - time.monotonic())
            peer.sendall(b'\x81\xfe' + len(payload).to_bytes(2, 'big') + mask +
                         bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload)))
            first, size = take(2)
            require(first == 0x81 and size <= 126, 'private_websocket_not_one_unmasked_text_reply')
            if size == 126:
                size = int.from_bytes(take(2), 'big')
                require(size >= 126, 'noncanonical_private_websocket_size')
            require(0 < size <= MAX_FRAME, 'private_websocket_reply_size')
            response = strict_json(take(size))
    except OSError:
        raise Refusal('private_devtools_renderer_transport_unavailable') from None
    guard()
    require(isinstance(response, dict) and type(response.get('id')) is int and response['id'] == 1 and
            'error' not in response and 'sessionId' not in response, 'private_renderer_read_refused')
    result = response.get('result')
    require(isinstance(result, dict) and 'exceptionDetails' not in result and isinstance(result.get('result'), dict),
            'side_effect_checked_renderer_read_unavailable')
    value = result['result']
    require(value.get('type') == 'object' and 'value' in value and 'objectId' not in value,
            'private_renderer_by_value_result_missing')
    return value['value']


def read_inventory(port, guard):
    guard()
    connection = HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        connection.request('GET', '/json/list', headers={'Connection': 'close'})
        with connection.getresponse() as response:
            require(response.status == 200, 'private_devtools_inventory_unavailable')
            raw = response.read(MAX_INVENTORY + 1)
    except (HTTPException, OSError):
        raise Refusal('private_devtools_inventory_transport_unavailable') from None
    finally:
        connection.close()
    guard()
    require(0 < len(raw) <= MAX_INVENTORY, 'private_devtools_inventory_size')
    return strict_json(raw)


def require_window(win, pid, hwnd, title, profile_ready):
    require(hwnd and win['hwnd'] == hwnd and win['pid'] == pid and win['title'] == title and profile_ready,
            'exact_owned_foreground_image_profile_or_caption_changed')


def window_displayed(hwnd):
    user = C.WinDLL('user32', use_last_error=True)
    for name in ('IsWindowVisible', 'IsIconic'):
        api = getattr(user, name)
        api.argtypes, api.restype = (W.HWND,), W.BOOL
    return bool(user.IsWindowVisible(hwnd) and not user.IsIconic(hwnd))


class Owned:
    def __init__(self, proc, image, profile, fixture, token):
        self.proc, self.image, self.profile = proc, image, profile
        self.fixture, self.token = fixture, token
        self.window = self.profile_id = self.endpoint = self.baseline = self.source_id = None

    def ready(self):
        require(self.proc.poll() is None and BROWSER['process_image'](self.proc.pid) == self.image and
                self.proc.poll() is None, 'owned_browser_process_or_full_pe_image_changed')
        if not self.profile.exists() or not (self.profile / 'Local State').exists():
            return False
        info = self.profile.lstat()
        require(stat.S_ISDIR(info.st_mode) and not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) and
                self.profile.resolve(strict=True) == self.profile, 'disposable_profile_escaped_work')
        profile_file(self.profile / 'Local State')
        identity = (info.st_dev, info.st_ino)
        require(self.profile_id in (None, identity), 'disposable_profile_identity_changed')
        self.profile_id = identity
        return True

    def port(self, startup=False):
        marker = self.profile / 'DevToolsActivePort'
        if startup and not marker.exists() and self.endpoint is None:
            return None
        require(profile_file(marker).st_size <= 128, 'private_devtools_active_port_size')
        with marker.open('rb') as handle:
            raw = handle.read(129)
        port = active_port(raw, self.fixture.port)
        require(self.endpoint in (None, (port, raw)), 'private_devtools_endpoint_changed')
        validate_listeners(listeners(), port, self.proc.pid)
        self.endpoint = (port, raw)
        return port

    def read(self, *, start=False, source=False):
        win = SHARED['foreground']()
        ready = self.ready()
        if start and self.window is None:
            if (not ready or win['pid'] != self.proc.pid or not win['hwnd'] or not window_displayed(win['hwnd']) or
                    SHARED['caption_suffix'](win['title'], self.fixture.title, self.token) is None):
                return None
        else:
            require_window(win, self.proc.pid, self.window['hwnd'], win['title'] if source else self.window['title'], ready)
            require(window_displayed(win['hwnd']), 'owned_browser_window_not_visible')

        def foreground_guard():
            require_window(SHARED['foreground'](), self.proc.pid, win['hwnd'], win['title'], self.ready())
            require(window_displayed(win['hwnd']), 'owned_browser_window_not_visible')

        foreground_guard()
        port = self.port(startup=start)
        if port is None:
            return None

        def guard():
            foreground_guard()
            require(self.port() == port, 'private_devtools_port_changed')
            foreground_guard()

        expected_baseline = self.baseline if source else None
        ident = select_target(read_inventory(port, guard), self.fixture.url, port, expected_baseline)
        if ident is None:
            return None
        require(source or self.baseline in (None, ident), 'initial_fixture_target_changed_before_input')
        sample = render_read(port, ident, self.fixture.url, source, guard)
        require(select_target(read_inventory(port, guard), self.fixture.url, port, expected_baseline) == ident,
                'devtools_target_changed_during_renderer_read')
        if not validate_sample(sample, self.fixture, source):
            return None
        require(1 <= self.fixture.count() <= (2 if source else 1), 'fixture_request_count_outside_pinned_scenario')
        foreground_guard()
        if source:
            self.source_id = ident
        else:
            self.window, self.baseline = win, ident
        return sample

    def wait(self, *, source=False):
        deadline = time.monotonic() + (10 if source else 20)
        while time.monotonic() < deadline:
            sample = self.read(source=source, start=not source)
            if sample is not None:
                return sample
            time.sleep(.1)  # Read-only readiness sampling, never another key.
        raise Refusal('visible_exact_source_comment_unavailable' if source else 'visible_initial_document_witness_unavailable')

    def before_action(self):
        require(self.window is not None and self.baseline is not None and self.read() is not None,
                'fresh_visible_initial_document_witness_missing_before_input')


def safe_packet(packet):
    return (isinstance(packet, dict) and packet.get('isError') is False and isinstance(packet.get('content'), list) and
            bool(packet['content']) and
            all(isinstance(part, dict) and part.get('type') == 'text' for part in packet['content']))


def dispatch(client, owned, before_action, audit):
    before_action()
    meta, packet = client.tool('desktop_observe', {'include_image': False}, allow_refusal=True)
    semantic = meta.get('semantic') if isinstance(meta, dict) else None
    window = semantic.get('window') if isinstance(semantic, dict) else None
    ident = window.get('id') if isinstance(window, dict) else None
    require(safe_packet(packet) and isinstance(ident, str) and re.fullmatch(r'0x[0-9a-fA-F]{1,16}', ident) and
            int(ident, 16) == owned['hwnd'] and type(window.get('process_id')) is int and
            window['process_id'] == owned['pid'], 'native_semantic_observation_not_bound_to_owned_hwnd_pid')
    before_action()
    entry = {'chord': list(CHORD), 'semantic_hwnd': owned['hwnd'], 'semantic_pid': owned['pid'], 'reply_accepted': False}
    audit.append(entry)
    result, packet = client.tool('desktop_act', {'action': {'key': {'chord': list(CHORD)}},
                                                'return_observation': False}, allow_refusal=True)
    status = result.get('status') if isinstance(result, dict) else None
    entry['reply_accepted'] = safe_packet(packet) and status in ('executed', 'verified', 'applied_unverified')
    entry['product_status'] = status if entry['reply_accepted'] else 'unconfirmed_or_refused'
    require(entry['reply_accepted'], 'rustdive_source_chord_refused_or_unconfirmed')


def outcome(initial, dispatched, rendered, cleaned):
    return 'passed' if all(value is True for value in (initial, dispatched, rendered, cleaned)) else 'refused'


def exercise(args, owned, env, config, execution, witness):
    initial = owned.wait()
    execution.update(browser_pid=owned.proc.pid, owned_hwnd=owned.window['hwnd'])
    witness.update(initial=initial, initial_target_id=owned.baseline,
                   expected_source_url='view-source:' + owned.fixture.url, expected_comment=owned.fixture.comment)
    if args.witness_only:
        witness['status'] = 'initial_only'
        return
    mcp = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))['Mcp']
    with ExitStack() as stack:
        client = mcp(stack, [str(args.exe), 'mcp', '--headless', '--standalone', '--config', str(config), '--log', 'warn'], env)
        dispatch(client, owned.window, owned.before_action, execution['actions'])
        witness['source'] = owned.wait(source=True)
        witness['observed_source_target_url'] = 'view-source:' + owned.fixture.url
        witness['source_target_id'] = owned.source_id
        witness['status'] = 'passed'


def cleanup(args, root, env, system, owned, execution):
    if owned is not None:
        proc = owned.proc
        if proc.poll() is None:
            require(BROWSER['process_image'](proc.pid) == owned.image and proc.poll() is None,
                    'cleanup_owned_image_changed_profile_retained')
            result = subprocess.run([str(system / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
            require(result.returncode == 0, 'owned_process_tree_cleanup_unconfirmed_profile_retained')
            proc.wait(timeout=10)
        BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'browser_or_dive_remained_profile_retained')
    BROWSER['remove_owned_work'](root, execution.setdefault('cleanup', {}))
    execution['disposable_work_removed'] = True


def run(args, root, token, execution, witness):
    gate = runpy.run_path(str(HERE / 'rustdive_desktop_gate.py'))
    corpus = gate['load_corpus'](HERE / 'rustdive_desktop_cases.json')
    require([row for row in corpus['cases'] if row['id'] == CORPUS['id']] == [CORPUS], 'unexpected_rd088_corpus_definition')
    execution['reference_corpus_sha256'] = witness['reference_corpus_sha256'] = gate['digest'](corpus)
    if not args.witness_only:
        exe = args.exe
        require(exe is not None and exe.is_absolute() and exe.is_file() and exe.resolve(strict=True) == exe and
                exe.name.lower() in ('rustdive.exe', 'deskdive.exe'), 'absolute_exact_rustdive_exe_required')
        with exe.open('rb') as handle:
            execution['rustdive_sha256'] = hashlib.file_digest(handle, 'sha256').hexdigest()
    preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
    execution['preflight'] = preflight
    require(preflight['windows_build'] == execution['host']['windows_build'] and preflight['process_session'] not in (None, 0) and
            preflight['process_session'] == preflight['console_session'] and preflight['input_desktop_readable'] and
            preflight['thread_matches_input_desktop_name'], 'not_expected_console_input_desktop')
    work = root / 'work'
    work.mkdir()
    owned, env, system = None, None, None
    try:
        env = SHARED['safe_env'](work)
        system = Path(env['SystemRoot']) / 'System32'
        config, profile = work / 'pilot.toml', work / (args.browser + '-profile')
        config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
        executable, version = BROWSER['resolve_browser'](args.browser, os.environ)
        execution['app_version'] = FORM['edge_file_version'](executable) if args.browser == 'edge' else version
        execution['browser_full_pe_image'] = str(executable)
        with Fixture(token, secrets.token_hex(16)) as fixture:
            argv = BROWSER['browser_command'](args.browser, executable, profile, fixture.url, tab=True, inventory=True)
            BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'preexisting_browser_or_dive_process')
            proc = subprocess.Popen(argv, executable=str(executable), env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            owned = Owned(proc, executable, profile, fixture, token)
            try:
                exercise(args, owned, env, config, execution, witness)
            finally:
                witness['fixture_document_requests'] = fixture.count()
    finally:
        primary = sys.exc_info()[1]
        try:
            cleanup(args, root, env, system, owned, execution)
        except Exception as exc:
            execution['cleanup_error'] = str(exc) if isinstance(exc, Refusal) else type(exc).__name__
            if primary is None:
                raise


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runner', choices=('windows-2022',), default='windows-2022')
    parser.add_argument('--scratch', type=Path, required=True)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--witness-only', action='store_true', help='Observe the normal initial page only; never start MCP.')
    parser.add_argument('--private-loopback-witness', action='store_true', required=True,
                        help='Explicitly allow the bounded localhost read on a fresh runner-owned browser only.')
    BROWSER['add_browser_argument'](parser)
    return parser.parse_args(argv)


def main():
    args = parse_args()
    token = 'RD088-' + secrets.token_hex(12)
    common = {'case': 'RD-088' if args.browser == 'edge' else 'GX-088', 'corpus_reference': CORPUS['id'],
              'scenario': CORPUS['task_key'], 'browser': args.browser, 'app': CORPUS['app'] if args.browser == 'edge' else BROWSER['GX_PRODUCT'],
              'pilot': True, 'canonical_case': False, 'route': 'native', 'nonce': token}
    execution = {**common, 'kind': 'Execution', 'status': 'refused', 'actions': [], 'started_at': stamp()}
    witness = {**common, 'kind': 'Witness', 'status': 'incomplete', 'method': 'owned_private_loopback_renderer_read'}
    root = None
    try:
        require(sys.platform == 'win32' and os.name == 'nt', 'windows_required')
        execution['host'] = FORM['qualify_runner'](args.runner, os.environ, sys.getwindowsversion(), platform.machine())
        head = os.environ.get('GITHUB_SHA', '')
        require(re.fullmatch(r'[0-9a-f]{40}', head), 'exact_source_head_required')
        execution['head'] = witness['head'] = head
        temp = os.environ.get('RUNNER_TEMP', '')
        require(temp and Path(temp).is_absolute() and args.scratch.is_absolute() and args.scratch.is_dir() and
                args.scratch.resolve(strict=True) == Path(temp).resolve(strict=True), 'exact_existing_runner_temp_required')
        root = Path(tempfile.mkdtemp(prefix=f'rustdive-{args.browser}-rd088-', dir=args.scratch.resolve(strict=True)))
        run(args, root, token, execution, witness)
        if args.witness_only:
            require(witness['status'] == 'initial_only' and not execution['actions'] and execution['disposable_work_removed'],
                    'initial_only_witness_incomplete')
            execution['status'] = 'initial_only'
        else:
            execution['status'] = outcome('initial' in witness, len(execution['actions']) == 1 and
                                          execution['actions'][0]['reply_accepted'], witness['status'] == 'passed',
                                          execution.get('disposable_work_removed'))
            require(execution['status'] == 'passed', 'required_pilot_evidence_incomplete')
    except (Refusal, FORM['Refusal']) as exc:
        execution['reason'] = str(exc)
    except Exception as exc:
        execution['reason'] = 'pilot_exception:' + type(exc).__name__
    execution['finished_at'] = stamp()
    if witness['status'] == 'incomplete':
        witness['reason'] = execution.get('reason', 'required_witness_not_measured')
    if root is not None:
        SHARED['write_record'](root / 'execution.json', execution)
        SHARED['write_record'](root / 'witness.json', witness)
    print(json.dumps({'execution': execution, 'witness': witness}, sort_keys=True), flush=True)
    return int(execution['status'] not in ('passed', 'initial_only'))


if __name__ == '__main__':
    sys.exit(main())
