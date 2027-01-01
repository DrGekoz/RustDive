"""Back-navigation pilot on a disposable GitHub-hosted Windows 2022 desktop only.

python -I -B tools/rustdive_edge_acceptance.py --exe ABSOLUTE_DESKDIVE_EXE --scratch ABSOLUTE_EXISTING_DIR

This is a single acceptance pilot, not a benchmark or timing run. Environment
flags are an opt-in and cannot cryptographically establish runner provenance.
No foreground API is used to acquire focus. A missing focus/identity check is a
refusal; no input is retried. The dedicated fixture pages report their own
top-level URL, visible heading and focus state over a private loopback server.
"""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys
import tempfile
import threading
import time


PILOT_BROWSER = runpy.run_path(str(Path(__file__).with_name('rustdive_pilot_browser.py')))
Refusal, require = PILOT_BROWSER['Refusal'], PILOT_BROWSER['require']
browser_reason = PILOT_BROWSER['browser_reason']


def write_record(path, record):
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def safe_env(root):
    # No inherited PATH, home, proxy, cloud, GitHub, model or account credentials.
    system = Path(os.environ['SystemRoot'])
    for name in ('home', 'appdata', 'localappdata', 'tmp'):
        (root / name).mkdir()
    return {'SystemRoot': str(system), 'WINDIR': str(system),
            'PATH': str(system / 'System32'), 'USERPROFILE': str(root / 'home'),
            'HOME': str(root / 'home'), 'APPDATA': str(root / 'appdata'),
            'LOCALAPPDATA': str(root / 'localappdata'), 'TEMP': str(root / 'tmp'),
            'TMP': str(root / 'tmp')}


def foreground():
    user = C.WinDLL('user32', use_last_error=True)
    user.GetForegroundWindow.restype = W.HWND
    user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    user.GetWindowThreadProcessId.restype = W.DWORD
    user.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    hwnd = user.GetForegroundWindow()
    pid = W.DWORD()
    user.GetWindowThreadProcessId(hwnd, C.byref(pid))
    title = C.create_unicode_buffer(512)
    user.GetWindowTextW(hwnd, title, len(title))
    return {'hwnd': int(hwnd or 0), 'pid': pid.value, 'title': title.value}


def caption_suffix(title, marker, token):
    """Require the full fixture marker without assuming a browser's title decoration."""
    if not title.startswith(marker):
        return None
    suffix = title[len(marker):]
    if suffix and (suffix[0].isalnum() or len(suffix) > 160 or token in suffix
                   or not all(c.isprintable() or c in '\u200b\u200e\u200f' for c in suffix)):
        return None
    return suffix


def matches_page_title(title, marker):
    return caption_suffix(title, marker, marker.rsplit('-', 1)[0]) is not None


def owned(pid, marker, hwnd=None, title=None):
    value = foreground()
    require(value['pid'] == pid and value['hwnd'] and matches_page_title(value['title'], marker),
            'foreground_not_owned_or_page_not_ready')
    if hwnd is not None:
        require(value['hwnd'] == hwnd, 'foreground_hwnd_changed')
    if title is not None:
        require(value['title'] == title, 'foreground_page_title_changed')
    return value


class BrowserWitness:
    """Serve run-specific pages and optionally accept receipts, never input or navigation."""

    def __init__(self, token, page_numbers=(1, 2), receipts=True):
        self.prefix = '/' + token
        self.paths = {page: f'{self.prefix}/page{page}.html' for page in page_numbers}
        self.titles = {page: f'{token}-PAGE{page}' for page in self.paths}
        self.headings = {page: f'RustDive local page {page}' for page in self.paths}
        self.lock = threading.Lock()
        self.epoch, self.expected, self.last = None, None, None
        self.served = set()
        witness = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def reply(self, status, data=b'', mime='text/plain'):
                self.send_response(status)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                connect = "'self'" if receipts else "'none'"
                self.send_header('Content-Security-Policy',
                                 f"default-src 'none'; script-src 'unsafe-inline'; connect-src {connect}; frame-ancestors 'none'")
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def correct_host(self):
                return self.headers.get('Host') == witness.origin.removeprefix('http://')

            def do_GET(self):
                if not self.correct_host():
                    return self.reply(404)
                if receipts and self.path == witness.prefix + '/challenge':
                    with witness.lock:
                        epoch = witness.epoch
                    return self.reply(200, (epoch or '').encode('ascii'))
                for page, path in witness.paths.items():
                    if self.path == path:
                        with witness.lock:
                            witness.served.add(page)
                        return self.reply(200, witness.html(page).encode('ascii'), 'text/html; charset=utf-8')
                self.reply(404)

            def do_POST(self):
                if (not receipts or not self.correct_host() or self.path != witness.prefix + '/receipt'
                        or self.headers.get('Origin') != witness.origin):
                    return self.reply(404)
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 2048:
                        return self.reply(400)
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        return self.reply(400)
                except (ValueError, OSError):
                    return self.reply(400)
                accepted = False
                with witness.lock:
                    page = witness.expected
                    if page and data.get('epoch') == witness.epoch and data.get('url') == witness.url(page):
                        witness.last = {'address_matches': True,
                                        'visible_heading': (data.get('heading') == witness.headings[page]
                                                            and data.get('visible') is True),
                                        'focused_anchor': data.get('anchorFocused') is True}
                        accepted = True
                self.reply(204 if accepted else 409)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def url(self, page):
        return self.origin + self.paths[page]

    def arm(self, page):
        with self.lock:
            self.epoch, self.expected, self.last = secrets.token_hex(12), page, None

    def snapshot(self):
        with self.lock:
            return self.last, sorted(self.served)

    def html(self, page):
        path = self.paths[3-page]
        # No script can navigate, set focus, send input, touch the clipboard or use a remote host.
        return f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>{self.titles[page]}</title></head><body><h1>{self.headings[page]}</h1>
<a id="link" href="{path}"{' autofocus' if page == 1 else ''}>Follow local link</a>
<script>
const base = {json.dumps(self.prefix)};
const heading = document.querySelector('h1');
const anchor = document.getElementById('link');
async function report() {{
  try {{
    const challenge = await fetch(base + '/challenge');
    const epoch = await challenge.text();
    if (!epoch) return;
    const rect = heading.getBoundingClientRect();
    const style = getComputedStyle(heading);
    const hit = document.elementFromPoint(rect.left + 3, rect.top + rect.height / 2);
    const visible = document.visibilityState === 'visible' && style.visibility === 'visible'
      && Number(style.opacity) > 0 && rect.width > 3 && rect.height > 0 && hit === heading;
    await fetch(base + '/receipt', {{method: 'POST', body: JSON.stringify({{
      epoch, url: location.href, heading: heading.innerText, visible,
      anchorFocused: document.hasFocus() && document.activeElement === anchor
    }})}});
  }} catch (_) {{ /* The next fresh sample is the only retry; never retry input. */ }}
  finally {{ setTimeout(report, 175); }}
}}
report();
</script></body></html>'''


def wait_page(proc, hwnd, browser, page, focus_required, diagnostics, browser_key, ready):
    deadline = time.monotonic() + 20
    marker = browser.titles[page]
    armed = None
    matched = False
    state = None
    while time.monotonic() < deadline:
        require(proc.poll() is None, browser_reason(browser_key, 'edge_main_process_exited_or_handoff',
                                                    'opera_gx_main_process_exited_or_handoff'))
        current = foreground()
        if current['pid'] == proc.pid and current['hwnd'] and matches_page_title(current['title'], marker):
            require(hwnd is None or hwnd == current['hwnd'], 'foreground_hwnd_changed')
            if ready():
                identity = current['hwnd'], current['title']
                if armed != identity:
                    browser.arm(page)
                    armed, matched = identity, True
                state, pages = browser.snapshot()
                if state and state['visible_heading'] and state['address_matches'] and (state['focused_anchor'] or not focus_required):
                    owned(proc.pid, marker, current['hwnd'], current['title'])
                    diagnostics.update({'page': page, 'owned_title_seen': True, 'pages_served': pages})
                    return current, state
        else:
            armed = None
        time.sleep(.1)
    _, pages = browser.snapshot()
    diagnostics.update({'page': page, 'owned_title_seen': matched, 'pages_served': pages, 'last_receipt': state})
    if not matched:
        raise Refusal(browser_reason(browser_key, 'owned_edge_page_never_reached_foreground',
                                     'owned_opera_gx_page_or_profile_not_ready'))
    if not state:
        raise Refusal('browser_witness_never_replied')
    if not state['visible_heading']:
        raise Refusal('browser_witness_heading_not_visible')
    raise Refusal(browser_reason(browser_key, 'edge_anchor_did_not_receive_focus', 'opera_gx_anchor_did_not_receive_focus'))


def guarded_action(client, proc, hwnd, marker, chord, log, browser_key, focus_check):
    native = owned(proc.pid, marker, hwnd)
    meta, packet = client.tool('desktop_observe', {'include_image': False})
    require(not any(item.get('type') == 'image' for item in packet.get('content', [])), 'unexpected_image')
    observed = (meta.get('semantic') or {}).get('window') or {}
    try:
        observed_hwnd = int(observed.get('id', ''), 16)
    except (TypeError, ValueError):
        raise Refusal('production_observer_missing_hwnd') from None
    require(observed_hwnd == hwnd and observed.get('process_id') == native['pid'],
            'production_observer_identity_mismatch')
    require(all(focus_check().values()), 'anchor_not_focused_or_initial_page_changed')
    require(proc.poll() is None, browser_reason(browser_key, 'owned_edge_exited_before_input',
                                               'owned_opera_gx_exited_before_input'))
    owned(proc.pid, marker, hwnd, native['title'])
    result, packet = client.tool('desktop_act', {'action': {'key': {'chord': chord}}}, allow_refusal=True)
    # Do not print raw responses: they can include unrelated desktop data.
    state = result.get('state')
    refused = isinstance(state, str) and state.lower() in ('refused', 'blocked', 'failed', 'error')
    log.append({'chord': chord, 'observer_owned_hwnd': True,
                'rpc_is_error': bool(packet.get('isError')), 'state_refused': refused})
    require(not packet.get('isError') and not refused and (browser_key == 'edge' or
            (packet.get('isError') is False and result.get('status') in ('executed', 'verified', 'applied_unverified'))),
            'rustdive_action_refused')


def run(args, execution, observations, root, children):
    require(sys.platform == 'win32' and os.name == 'nt', 'windows_required')
    require(os.environ.get('GITHUB_ACTIONS') == 'true' and os.environ.get('CI') == 'true'
            and os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and os.environ.get('RUNNER_OS') == 'Windows' and os.environ.get('ImageOS') == 'win22',
            'isolated_github_hosted_windows_2022_opt_in_required')
    if not args.witness_only:
        require(args.exe is not None and args.exe.is_absolute() and args.exe.is_file(), 'absolute_existing_exe_required')
    preflight = runpy.run_path(str(Path(__file__).with_name('rustdive_desktop_preflight.py')))['inspect_desktop']()
    require(preflight['process_session'] not in (None, 0) and
            preflight['process_session'] == preflight['console_session'] and
            preflight['input_desktop_readable'] and preflight['thread_matches_input_desktop_name'],
            'not_active_console_input_desktop')
    execution['preflight'] = preflight
    cases = json.loads(Path(__file__).with_name('rustdive_desktop_cases.json').read_text(encoding='utf-8'))['cases']
    matches = [c for c in cases if c.get('id') == 'RD-083']
    require(len(matches) == 1 and matches[0].get('task_key') == 'browser-local-back' and matches[0].get('route') == 'native'
            and matches[0].get('app') == 'Microsoft Edge',
            'corpus_case_mismatch')
    work = (root / 'work').resolve()
    work.mkdir()
    env = safe_env(work)
    executable, version = PILOT_BROWSER['resolve_browser'](args.browser, os.environ)
    if args.browser == 'opera-gx':
        execution['app_version'] = version
    system = Path(env['SystemRoot']) / 'System32'
    PILOT_BROWSER['ensure_no_existing_processes'](system, env, args.browser, browser_reason(
        args.browser, 'preexisting_edge_or_dive_process', 'preexisting_process_or_tasklist_result_unrecognized'))
    browser = children.enter_context(BrowserWitness('RD083-' + secrets.token_hex(12)))
    config = work / 'pilot.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    profile = work / (args.browser + '-profile')
    argv = PILOT_BROWSER['browser_command'](args.browser, executable, profile, browser.url(1))
    helpers = runpy.run_path(str(Path(__file__).with_name('rustdive_windows_smoke.py')))
    proc = subprocess.Popen(argv, executable=str(executable), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)

    def ready():
        return PILOT_BROWSER['owned_profile_ready'](proc, executable, profile, args.browser)

    cleanup_ok = False
    failure = None
    try:
        with ExitStack() as children:
            diagnostics = execution['page_diagnostics'] = {}
            window, state = wait_page(proc, None, browser, 1, True, diagnostics, args.browser, ready)
            hwnd = window['hwnd']
            execution['owned_hwnd'] = hwnd
            if args.browser == 'edge':
                execution.update({'edge_pid': proc.pid, 'normal_edge_window': True})
            else:
                execution['browser_pid'] = proc.pid
            observations.append({'stage': 'initial_page1', **state})
            if args.witness_only:
                return
            client = helpers['Mcp'](children, [str(args.exe), 'mcp', '--headless', '--standalone',
                                    '--config', str(config), '--log', 'warn'], env)
            def page_state(page, focus):
                return wait_page(proc, hwnd, browser, page, focus, diagnostics, args.browser, ready)[1]

            # Get a fresh independent browser receipt after the production semantic read.
            guarded_action(client, proc, hwnd, browser.titles[1], ['Enter'], execution['actions'],
                           args.browser, lambda: page_state(1, True))
            state = page_state(2, False)
            observations.append({'stage': 'arrived_page2', **state})
            guarded_action(client, proc, hwnd, browser.titles[2], ['Alt', 'Left'], execution['actions'],
                           args.browser, lambda: {k: v for k, v in page_state(2, False).items()
                                    if k != 'focused_anchor'})
            state = page_state(1, False)
            observations.append({'stage': 'returned_page1', **state})
    except BaseException as error:
        failure = error
        raise
    finally:
        if args.browser == 'opera-gx':
            PILOT_BROWSER['request_owned_close'](proc, execution.get('owned_hwnd'))
            if proc.poll() == 0:
                PILOT_BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'browser_child_did_not_close')
                cleanup_ok = True
        # taskkill /T targets only this still-live owned root and its descendants.
        if proc.poll() is None:
            kill = subprocess.run([str(system / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'],
                                  env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
            if kill.returncode == 0:
                proc.wait(timeout=20)
                cleanup_ok = True
        execution['owned_tree_cleanup_confirmed'] = cleanup_ok
        if cleanup_ok:
            try:
                PILOT_BROWSER['remove_owned_work'](root, execution.setdefault('cleanup', {}))
            except Refusal:
                if failure is None:
                    raise
        elif failure is None:
            raise Refusal('owned_process_tree_cleanup_unconfirmed_profile_retained')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--witness-only', action='store_true', help='prove initial page visibility and focus without RustDive input')
    PILOT_BROWSER['add_browser_argument'](parser)
    return parser.parse_args(argv)


def main():
    args = parse_args()
    scope = 'initial-page-only' if args.witness_only else 'navigation-pilot'
    case = PILOT_BROWSER['case_fields'](args.browser, 'RD-083')
    execution = {**case, 'kind': 'Execution', 'pilot': True, 'scope': scope, 'actions': [], 'status': 'failed'}
    observations = []
    witness_record = {**case, 'kind': 'Witness', 'pilot': True, 'scope': scope, 'observations': observations}
    root = None
    try:
        require(args.scratch.is_absolute() and args.scratch.is_dir(), 'absolute_existing_scratch_required')
        root = Path(tempfile.mkdtemp(prefix=f'rustdive-{args.browser}-rd083-', dir=args.scratch))
        with ExitStack() as children:
            run(args, execution, observations, root, children)
        execution['status'] = 'witness_passed' if args.witness_only else 'passed'
        witness_record['status'] = execution['status']
    except Exception as exc:
        # Exception messages from child processes and desktop APIs may contain sensitive data.
        reason = str(exc) if isinstance(exc, Refusal) else 'internal_' + type(exc).__name__
        execution['reason'] = reason
        witness_record['status'] = 'incomplete'
        witness_record['reason'] = reason
    if root:
        write_record(root / 'execution.json', execution)
        write_record(root / 'witness.json', witness_record)
    print(json.dumps({**case, 'status': execution['status'],
                      'reason': execution.get('reason'), 'evidence_directory': str(root) if root else None,
                      'scope': scope, 'page_diagnostics': execution.get('page_diagnostics'),
                      'actions': execution['actions'], 'observations': observations,
                      'owned_tree_cleanup_confirmed': execution.get('owned_tree_cleanup_confirmed')}), flush=True)
    return 0 if execution['status'] in ('witness_passed', 'passed') else 1


if __name__ == '__main__':
    sys.exit(main())
