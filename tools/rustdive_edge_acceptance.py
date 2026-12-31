"""RD-083 pilot on a disposable GitHub-hosted Windows 2022 desktop only.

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
import shutil
import subprocess
import sys
import tempfile
import threading
import time


class Refusal(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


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


def edge_binary():
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r'SOFTWARE\Microsoft\Windows\CurrentVersion') as key:
        dirs = []
        for name in ('ProgramFilesDir (x86)', 'ProgramFilesDir'):
            try:
                dirs.append(Path(winreg.QueryValueEx(key, name)[0]))
            except FileNotFoundError:
                pass
    for directory in dirs:
        candidate = directory / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
        if candidate.is_file():
            resolved = candidate.resolve(strict=True)
            require(resolved.is_relative_to(directory.resolve(strict=True)), 'edge_path_escapes_program_files')
            return resolved
    raise Refusal('trusted_program_files_edge_not_found')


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


def owned(pid, marker, hwnd=None):
    value = foreground()
    require(value['pid'] == pid and value['hwnd'] and marker in value['title'],
            'foreground_not_owned_or_page_not_ready')
    if hwnd is not None:
        require(value['hwnd'] == hwnd, 'foreground_hwnd_changed')
    return value


class BrowserWitness:
    """Only these two fixture pages can report; no action or navigation API."""

    def __init__(self, token):
        self.prefix = '/' + token
        self.paths = {page: f'{self.prefix}/page{page}.html' for page in (1, 2)}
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
                self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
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
                if self.path == witness.prefix + '/challenge':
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
                if (not self.correct_host() or self.path != witness.prefix + '/receipt'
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


def wait_page(proc, hwnd, browser, page, focus_required, diagnostics):
    deadline = time.monotonic() + 20
    marker = browser.titles[page]
    matched = False
    state = None
    while time.monotonic() < deadline:
        require(proc.poll() is None, 'edge_main_process_exited_or_handoff')
        current = foreground()
        if current['pid'] == proc.pid and current['hwnd'] and marker in current['title']:
            require(hwnd is None or hwnd == current['hwnd'], 'foreground_hwnd_changed')
            if not matched:
                browser.arm(page)
                matched = True
            state, pages = browser.snapshot()
            if state and state['visible_heading'] and state['address_matches'] and (state['focused_anchor'] or not focus_required):
                owned(proc.pid, marker, current['hwnd'])
                diagnostics.update({'page': page, 'owned_title_seen': True, 'pages_served': pages})
                return current, state
        time.sleep(.1)
    _, pages = browser.snapshot()
    diagnostics.update({'page': page, 'owned_title_seen': matched, 'pages_served': pages, 'last_receipt': state})
    if not matched:
        raise Refusal('owned_edge_page_never_reached_foreground')
    if not state:
        raise Refusal('browser_witness_never_replied')
    if not state['visible_heading']:
        raise Refusal('browser_witness_heading_not_visible')
    raise Refusal('edge_anchor_did_not_receive_focus')


def guarded_action(client, proc, hwnd, marker, chord, log, focus_check=None):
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
    if focus_check is not None:
        require(all(focus_check().values()), 'anchor_not_focused_or_initial_page_changed')
    require(proc.poll() is None, 'owned_edge_exited_before_input')
    owned(proc.pid, marker, hwnd)
    result, packet = client.tool('desktop_act', {'action': {'key': {'chord': chord}}}, allow_refusal=True)
    # Do not print raw responses: they can include unrelated desktop data.
    state = result.get('state')
    refused = isinstance(state, str) and state.lower() in ('refused', 'blocked', 'failed', 'error')
    log.append({'chord': chord, 'observer_owned_hwnd': True,
                'rpc_is_error': bool(packet.get('isError')), 'state_refused': refused})
    require(not packet.get('isError') and not refused, 'rustdive_action_refused')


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
    require(len(matches) == 1 and matches[0].get('task_key') == 'browser-local-back' and matches[0].get('route') == 'native',
            'corpus_case_mismatch')
    work = root / 'work'
    work.mkdir()
    env = safe_env(work)
    edge = edge_binary()
    system = Path(env['SystemRoot'])
    tasklist = system / 'System32' / 'tasklist.exe'
    for image in ('msedge.exe', 'deskdive.exe', 'rustdive.exe'):
        running = subprocess.check_output([str(tasklist), '/fo', 'csv', '/nh', '/fi', 'imagename eq ' + image],
                                          env=env, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
        require(not any(line.lower().startswith(('"' + image + '",').encode('ascii'))
                        for line in running.splitlines()), 'preexisting_edge_or_dive_process')
    browser = children.enter_context(BrowserWitness('RD083-' + secrets.token_hex(12)))
    config = work / 'pilot.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    argv = [str(edge), '--user-data-dir=' + str(work / 'edge-profile'), '--no-first-run',
            '--no-default-browser-check', '--disable-extensions', '--disable-sync', '--disable-background-mode',
            '--disable-features=msEdgeStartupBoost', '--disable-background-networking', '--mute-audio',
            '--proxy-server=http://127.0.0.1:9', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
            '--new-window', browser.url(1)]
    helpers = runpy.run_path(str(Path(__file__).with_name('rustdive_windows_smoke.py')))
    proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    cleanup_ok = False
    failure = None
    try:
        with ExitStack() as children:
            diagnostics = execution['page_diagnostics'] = {}
            ready, state = wait_page(proc, None, browser, 1, True, diagnostics)
            hwnd = ready['hwnd']
            execution.update({'edge_pid': proc.pid, 'owned_hwnd': hwnd, 'normal_edge_window': True})
            observations.append({'stage': 'initial_page1', **state})
            if args.witness_only:
                return
            client = helpers['Mcp'](children, [str(args.exe), 'mcp', '--headless', '--standalone',
                                    '--config', str(config), '--log', 'warn'], env)
            # Get a fresh independent browser receipt after the production semantic read.
            guarded_action(client, proc, hwnd, browser.titles[1], ['Enter'], execution['actions'],
                           lambda: wait_page(proc, hwnd, browser, 1, True, diagnostics)[1])
            _, state = wait_page(proc, hwnd, browser, 2, False, diagnostics)
            observations.append({'stage': 'arrived_page2', **state})
            guarded_action(client, proc, hwnd, browser.titles[2], ['Alt', 'Left'], execution['actions'],
                           lambda: {k: v for k, v in wait_page(proc, hwnd, browser, 2, False, diagnostics)[1].items()
                                    if k != 'focused_anchor'})
            _, state = wait_page(proc, hwnd, browser, 1, False, diagnostics)
            observations.append({'stage': 'returned_page1', **state})
    except BaseException as error:
        failure = error
        raise
    finally:
        # taskkill /T targets only this still-live owned root and its descendants.
        if proc.poll() is None:
            kill = subprocess.run([str(system / 'System32' / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'],
                                  env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
            if kill.returncode == 0:
                proc.wait(timeout=20)
                cleanup_ok = True
        execution['owned_tree_cleanup_confirmed'] = cleanup_ok
        if cleanup_ok:
            shutil.rmtree(work)
        elif failure is None:
            raise Refusal('owned_process_tree_cleanup_unconfirmed_profile_retained')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--witness-only', action='store_true', help='prove initial page visibility and focus without RustDive input')
    args = parser.parse_args()
    scope = 'initial-page-only' if args.witness_only else 'navigation-pilot'
    execution = {'case': 'RD-083', 'kind': 'Execution', 'pilot': True, 'scope': scope, 'actions': [], 'status': 'failed'}
    observations = []
    witness_record = {'case': 'RD-083', 'kind': 'Witness', 'pilot': True, 'scope': scope, 'observations': observations}
    root = None
    try:
        require(args.scratch.is_absolute() and args.scratch.is_dir(), 'absolute_existing_scratch_required')
        root = Path(tempfile.mkdtemp(prefix='rustdive-edge-rd083-', dir=args.scratch))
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
    print(json.dumps({'case': 'RD-083', 'status': execution['status'],
                      'reason': execution.get('reason'), 'evidence_directory': str(root) if root else None,
                      'scope': scope, 'page_diagnostics': execution.get('page_diagnostics'),
                      'actions': execution['actions'], 'observations': observations,
                      'owned_tree_cleanup_confirmed': execution.get('owned_tree_cleanup_confirmed')}), flush=True)
    return 0 if execution['status'] in ('witness_passed', 'passed') else 1


if __name__ == '__main__':
    sys.exit(main())
