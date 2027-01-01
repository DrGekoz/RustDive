"""Supplemental, untimed Edge/GX page-zoom pilot on hosted Windows Server 2022.

Find is intentionally not routed: the current owned semantic observation has
no editable value or find-highlight range. No screenshot, CDP or alternate
input motor is used. Full-image identity means the OS process executable path,
not a desktop image. Foreground checks are not an atomic OS input guarantee.
"""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import re
import runpy
import secrets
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
CORPUS_ID = 'RD-082'
TASK_KEY = 'browser-local-zoom'
PROBE_CSS_WIDTH = 256
ZOOM_KEYS = {'increase': ('Ctrl', '='), 'restore': ('Ctrl', '0')}
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
       "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


def fixture_html(token):
    require(re.fullmatch(r'RD082-[0-9a-f]{24}', token) is not None, 'invalid_fixture_nonce')
    # The synthetic page never listens for input, manipulates its scale or
    # records executed chords. It only observes the layout and posts a receipt.
    return '''<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>__TOKEN__-PAGE1</title>
<style>html{overflow:hidden}body{margin:16px}#probe{width:__WIDTH__px;height:32px;background:#17565e}</style>
</head><body><h1>RustDive local scale fixture</h1><div id="probe"></div>
<script>
const base = '/__TOKEN__';
const probe = document.getElementById('probe');
let previous = '';
async function report() {
  const url = location.href;
  try {
    if (window !== top || url !== location.origin + base + '/page1.html') return;
    const challenge = await fetch(base + '/challenge');
    if (!challenge.ok) return;
    const epoch = await challenge.text();
    if (!epoch || epoch === previous) return;
    const r = probe.getBoundingClientRect(), vv = window.visualViewport;
    const visible = document.readyState === 'complete' && document.visibilityState === 'visible'
        && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight
        && r.height > 0 && document.elementFromPoint(r.left + r.width/2, r.top + r.height/2) === probe;
    if (!visible || !document.hasFocus() || !vv) return;
    const response = await fetch(base + '/receipt', {method:'POST', body:JSON.stringify({
      epoch, url, visible, focused:document.hasFocus(), dpr:devicePixelRatio,
      layout_width:document.documentElement.clientWidth, visual_scale:vv.scale, probe_css_width:r.width
    })});
    if (response.ok) previous = epoch;
  } catch (_) { /* The next observation may succeed. No input is ever retried. */ }
  finally { setTimeout(report, 100); }
}
report();
</script></body></html>'''.replace('__TOKEN__', token).replace('__WIDTH__', str(PROBE_CSS_WIDTH))


def parse_metrics(data, epoch, url):
    dimensions = {'dpr': (0.5, 8), 'layout_width': (300, 8192),
                  'visual_scale': (0.5, 8), 'probe_css_width': (1, 8192)}
    if (not isinstance(data, dict) or not epoch or
            set(data) != set(dimensions) | {'epoch', 'url', 'visible', 'focused'} or
            data['epoch'] != epoch or data['url'] != url or
            data['visible'] is not True or data['focused'] is not True):
        return None
    for key, (low, high) in dimensions.items():
        if type(data[key]) not in (int, float) or not low <= data[key] <= high:
            return None
    if type(data['layout_width']) is not int:
        return None
    return {key: data[key] for key in dimensions}


class LoopbackZoom:
    """One document, one redacted measurement per fresh nonce, bound to target URL."""
    def __init__(self, token):
        self.marker = token + '-PAGE1'
        self.prefix = '/' + token
        self.html = fixture_html(token).encode('ascii')
        self.lock = threading.Lock()
        self.epoch = self.last = None
        self.loads = 0
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(2)

            def log_message(self, *_args):
                pass

            def reply(self, status, payload=b'', mime='text/plain; charset=utf-8'):
                self.send_response(status)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Security-Policy', CSP)
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def owned_host(self):
                return self.headers.get_all('Host') == [fixture.origin.removeprefix('http://')]

            def do_GET(self):
                if self.owned_host() and self.path == fixture.prefix + '/page1.html':
                    with fixture.lock:
                        fixture.loads += 1
                        first = fixture.loads == 1
                    if first:
                        return self.reply(200, fixture.html, 'text/html; charset=utf-8')
                    return self.reply(409)
                if self.owned_host() and self.path == fixture.prefix + '/challenge':
                    with fixture.lock:
                        epoch = fixture.epoch if fixture.loads == 1 else None
                    return self.reply(200, (epoch or '').encode('ascii'))
                return self.reply(404)

            def do_POST(self):
                if (not self.owned_host() or self.path != fixture.prefix + '/receipt' or
                        self.headers.get_all('Origin') != [fixture.origin] or
                        self.headers.get('Sec-Fetch-Site') != 'same-origin'):
                    return self.reply(404)
                lengths = self.headers.get_all('Content-Length', [])
                if (len(lengths) != 1 or not re.fullmatch(r'[1-9][0-9]{0,3}', lengths[0]) or
                        not 1 <= int(lengths[0]) <= 1024 or self.headers.get('Transfer-Encoding')):
                    return self.reply(400)
                try:
                    data = json.loads(self.rfile.read(int(lengths[0])))
                except (ValueError, OSError):
                    return self.reply(400)
                accepted = False
                with fixture.lock:
                    if fixture.loads == 1 and fixture.last is None:
                        fixture.last = parse_metrics(data, fixture.epoch, fixture.url)
                        accepted = fixture.last is not None
                return self.reply(204 if accepted else 409)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.url = self.origin + self.prefix + '/page1.html'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def arm(self):
        with self.lock:
            self.epoch, self.last = secrets.token_hex(12), None

    def snapshot(self):
        with self.lock:
            return self.last, self.loads


def same_measurement(left, right):
    return (abs(left['dpr'] - right['dpr']) <= .002 and
            abs(left['layout_width'] - right['layout_width']) <= 1 and
            abs(left['visual_scale'] - right['visual_scale']) <= .002 and
            abs(left['probe_css_width'] - right['probe_css_width']) <= .02)


def unpinched(state):
    return abs(state['visual_scale'] - 1) <= .002 and abs(state['probe_css_width'] - PROBE_CSS_WIDTH) <= .02


def at_baseline(state, dpi):
    return unpinched(state) and abs(state['dpr'] / (dpi / 96) - 1) <= .005


def increased(state, baseline):
    # Page zoom raises DPR, shrinks the CSS layout viewport and preserves its
    # approximate device-pixel width. Window resize, OS DPI change, CSS-only
    # changes and pinch zoom must not pass these independent checks.
    ratio = state['dpr'] / baseline['dpr']
    return (unpinched(state) and 1.05 <= ratio <= 1.35 and state['layout_width'] < baseline['layout_width'] and
            abs(state['layout_width'] * ratio - baseline['layout_width']) <= 4)


def window_geometry(hwnd):
    user = C.WinDLL('user32', use_last_error=True)
    dpi_for = user.GetDpiForWindow
    dpi_for.argtypes, dpi_for.restype = (W.HWND,), W.UINT
    rect_for = user.GetWindowRect
    rect_for.argtypes, rect_for.restype = (W.HWND, C.POINTER(W.RECT)), W.BOOL
    rect = W.RECT()
    dpi = dpi_for(hwnd)
    require(48 <= dpi <= 768 and rect_for(hwnd, C.byref(rect)) and
            rect.right > rect.left and rect.bottom > rect.top, 'owned_window_geometry_or_dpi_missing')
    return dpi, (rect.left, rect.top, rect.right, rect.bottom)


def profile_ready(proc, executable, profile, browser):
    if not BROWSER['owned_profile_ready'](proc, executable, profile, browser):
        return False
    # The shared helper checks GX's marker. Require the same positive disposable
    # profile evidence for Edge; never read profile data or follow a reparse.
    state = profile / 'Local State'
    if not state.is_file():
        return False
    require(state.resolve(strict=True) == state, 'browser_profile_escaped_disposable_work')
    return True


def zoom_indicator(semantic, expected_percent):
    # Optional only: accept an explicit bounded, unprotected Zoom+percentage
    # label. Do not open menus, infer from screenshots, or export arbitrary AX text.
    percents = set()
    for node in semantic.get('nodes', []):
        name, bounds = node.get('name'), node.get('bounds')
        if (node.get('protected') is not False or not isinstance(name, str) or not isinstance(bounds, dict) or
                any(type(bounds.get(key)) is not int or bounds[key] <= 0 for key in ('width', 'height'))):
            continue
        match = re.fullmatch(r'(?i:zoom(?: level)?)(?:\s*:\s*|\s+)\(?([1-9][0-9]{1,2})(?:\s*%|\s+percent)\)?', name)
        if match:
            percents.add(int(match[1]))
    if not percents:
        return {'status': 'unavailable', 'reason': 'no_explicit_zoom_percentage_in_owned_semantic_snapshot'}
    if percents != {expected_percent}:
        return {'status': 'conflicting', 'percentages': sorted(percents), 'expected_percent': expected_percent}
    return {'status': 'observed', 'percent': expected_percent}


class Binding:
    def __init__(self, proc, token, fixture, ready, diagnostics):
        self.proc, self.token, self.fixture, self.ready = proc, token, fixture, ready
        self.diagnostics = diagnostics
        self.bound = None

    def window(self):
        require(self.proc.poll() is None, 'owned_browser_exited_or_handed_off')
        foreground = SHARED['foreground']()
        hwnd = foreground['hwnd']
        owned = hwnd and foreground['pid'] == self.proc.pid
        self.diagnostics['owned_pid_in_foreground'] = bool(owned)
        marker_ok = owned and SHARED['caption_suffix'](foreground['title'], self.fixture.marker, self.token) is not None
        self.diagnostics['owned_caption_recognized'] = bool(marker_ok)
        if not marker_ok or not self.ready():
            require(self.bound is None, 'exact_owned_foreground_or_profile_changed')
            return None
        dpi, rect = window_geometry(hwnd)
        require(self.proc.poll() is None and SHARED['foreground']() == foreground, 'owned_foreground_changed_during_read')
        current = (hwnd, foreground['title'], dpi, rect)
        require(self.bound is None or current == self.bound, 'owned_hwnd_caption_dpi_or_rect_changed')
        return current

    def exact(self):
        require(self.bound is not None and self.window() == self.bound, 'exact_owned_foreground_required')
        require(self.fixture.snapshot()[1] == 1, 'fixture_document_reloaded_or_not_served')

    def wait(self, expected, missing, timeout=8):
        self.diagnostics.update(stage=missing, last_metrics=None)
        deadline, prior = time.monotonic() + timeout, None
        self.fixture.arm()
        while time.monotonic() < deadline:
            window = self.window()
            state, loads = self.fixture.snapshot()
            require(loads <= 1, 'fixture_document_reloaded_or_not_served')
            if window is None:
                prior = None
            if state is not None:
                self.diagnostics['last_metrics'] = state
                if window and expected(state, window[2]):
                    require(window == self.window(), 'owned_foreground_changed_during_witness')
                    if prior and prior[0] == window and same_measurement(prior[1], state):
                        self.bound = window
                        return state
                    prior = (window, state)
                else:
                    prior = None
                self.fixture.arm()
            time.sleep(.06)
        raise Refusal(missing)

    def semantic(self, client):
        self.exact()
        meta, packet = client.tool('desktop_observe', {'include_image': False}, allow_refusal=True)
        require(packet.get('isError') is False and isinstance(packet.get('content'), list) and
                not any(item.get('type') == 'image' for item in packet['content']), 'owned_semantic_read_failed_or_image_returned')
        semantic = meta.get('semantic') or {}
        window = semantic.get('window') or {}
        hwnd = window.get('id')
        require(isinstance(hwnd, str) and re.fullmatch(r'0x[0-9a-fA-F]+', hwnd) and
                int(hwnd, 16) == self.bound[0] and window.get('process_id') == self.proc.pid,
                'product_semantic_hwnd_or_pid_mismatch')
        self.exact()
        return semantic

    def act(self, client, step, expected, log):
        require(step in ZOOM_KEYS, 'unsupported_zoom_step')
        self.semantic(client)
        self.wait(expected, 'fresh_expected_zoom_state_missing_before_input', timeout=4)
        chord = list(ZOOM_KEYS[step])
        entry = {'action': step, 'chord': chord, 'owned_semantic_and_foreground': True, 'reply_accepted': False}
        self.exact()
        log.append(entry)
        result, packet = client.tool('desktop_act', {'action': {'key': {'chord': chord}},
                                                      'return_observation': False}, allow_refusal=True)
        status = result.get('status')
        accepted = (packet.get('isError') is False and status in ('executed', 'verified', 'applied_unverified') and
                    not any(item.get('type') == 'image' for item in packet.get('content', [])))
        entry.update(reply_accepted=accepted, product_status=status if accepted else 'unconfirmed')
        require(accepted, 'rustdive_zoom_action_refused_or_unconfirmed')
        self.exact()


def observe_stage(binding, client, stage, state, percent, witness):
    row = {'stage': stage, **state, 'window_dpi': binding.bound[2], 'window_rect': binding.bound[3],
           'probe_device_px_from_dpr': state['probe_css_width'] * state['dpr'], 'expected_percent': percent}
    witness['observations'].append(row)
    if client is None:
        row['browser_indicator'] = {'status': 'not_sampled', 'reason': 'witness_only_no_mcp'}
    else:
        row['browser_indicator'] = zoom_indicator(binding.semantic(client), percent)
        require(row['browser_indicator']['status'] != 'conflicting', 'browser_zoom_indicator_disagrees_with_page_scale')


def exercise(args, binding, env, config, execution, witness):
    baseline = binding.wait(at_baseline, 'owned_focused_100_percent_page_witness_missing', timeout=20)
    execution.update(browser_pid=binding.proc.pid, owned_hwnd=binding.bound[0])
    if args.witness_only:
        observe_stage(binding, None, 'baseline', baseline, 100, witness)
        witness['status'] = 'witness_passed'
        return
    mcp = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))['Mcp']
    with ExitStack() as children:
        client = mcp(children, [str(args.exe), 'mcp', '--headless', '--standalone', '--config', str(config), '--log', 'warn'], env)

        def baseline_matches(state, dpi):
            return at_baseline(state, dpi) and same_measurement(state, baseline)

        baseline = binding.wait(baseline_matches, 'owned_100_percent_page_changed_on_mcp_start')
        observe_stage(binding, client, 'baseline', baseline, 100, witness)
        binding.act(client, 'increase', baseline_matches, execution['actions'])
        zoomed = binding.wait(lambda state, _: increased(state, baseline), 'page_zoom_increase_or_viewport_witness_missing')
        percent = round(100 * zoomed['dpr'] / baseline['dpr'])
        observe_stage(binding, client, 'increased', zoomed, percent, witness)
        binding.act(client, 'restore', lambda state, _: same_measurement(state, zoomed), execution['actions'])
        restored = binding.wait(baseline_matches, 'page_zoom_baseline_restore_witness_missing')
        observe_stage(binding, client, 'restored', restored, 100, witness)
        witness['status'] = 'passed'


def cleanup_browser(args, root, env, system, binding, execution):
    proc = binding.proc
    execution['owned_tree_cleanup_confirmed'] = False
    if args.browser == 'opera-gx':
        BROWSER['request_owned_close'](proc, binding.bound[0] if binding.bound else None)
    if proc.poll() is None:
        kill = subprocess.run([str(system / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
        require(kill.returncode == 0, 'owned_process_tree_cleanup_unconfirmed_profile_retained')
        proc.wait(timeout=10)
    BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'browser_or_dive_child_remained_profile_retained')
    execution['owned_tree_cleanup_confirmed'] = True
    BROWSER['remove_owned_work'](root, execution.setdefault('cleanup', {}))
    execution['disposable_work_removed'] = True


def run(args, root, token, execution, witness):
    if not args.witness_only:
        require(args.exe is not None and args.exe.is_absolute() and args.exe.is_file(), 'absolute_existing_exe_required')
        require(args.exe.name.lower() in ('deskdive.exe', 'rustdive.exe') and args.exe.resolve(strict=True) == args.exe,
                'exact_rustdive_exe_path_required')
        with args.exe.open('rb') as binary:
            execution['rustdive_sha256'] = hashlib.file_digest(binary, 'sha256').hexdigest()
    preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
    execution['preflight'] = preflight
    require(preflight['windows_build'] == execution['host']['windows_build'] and preflight['process_session'] not in (None, 0)
            and preflight['process_session'] == preflight['console_session'] and preflight['input_desktop_readable']
            and preflight['thread_matches_input_desktop_name'], 'not_expected_console_input_desktop')
    cases = json.loads((HERE / 'rustdive_desktop_cases.json').read_text(encoding='utf-8'))['cases']
    require([(case['task_key'], case['route'], case['app']) for case in cases if case['id'] == CORPUS_ID] ==
            [(TASK_KEY, 'native', 'Microsoft Edge')], 'unexpected_corpus_case')
    work = root / 'work'
    work.mkdir()
    env = SHARED['safe_env'](work)
    system = Path(env['SystemRoot']) / 'System32'
    config, profile = work / 'pilot.toml', work / (args.browser + '-profile')
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    binding = None
    try:
        executable, version = BROWSER['resolve_browser'](args.browser, os.environ)
        execution['app_version'] = FORM['edge_file_version'](executable) if args.browser == 'edge' else version
        execution['browser_image'] = str(executable)
        with LoopbackZoom(token) as fixture:
            argv = BROWSER['browser_command'](args.browser, executable, profile, fixture.url, tab=True)
            BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'preexisting_browser_or_dive_process')
            proc = subprocess.Popen(argv, executable=str(executable), env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            binding = Binding(proc, token, fixture, lambda: profile_ready(proc, executable, profile, args.browser),
                              witness['page_diagnostics'])
            try:
                exercise(args, binding, env, config, execution, witness)
            finally:
                witness['fixture_document_requests'] = fixture.snapshot()[1]
    finally:
        failure = sys.exc_info()[1]
        try:
            if binding is not None:
                cleanup_browser(args, root, env, system, binding, execution)
            else:
                BROWSER['remove_owned_work'](root)
                execution['disposable_work_removed'] = True
        except Exception as cleanup_error:
            execution['cleanup_error'] = (str(cleanup_error) if isinstance(cleanup_error, Refusal)
                                          else type(cleanup_error).__name__)
            if failure is None:
                raise


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=('zoom',), required=True, help='Find is not implemented; no input path exists for it')
    parser.add_argument('--runner', choices=('windows-2022',), default='windows-2022')
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--witness-only', action='store_true')
    BROWSER['add_browser_argument'](parser)
    return parser.parse_args(argv)


def main():
    args = parse_args()
    token = 'RD082-' + secrets.token_hex(12)
    case = {'case': CORPUS_ID if args.browser == 'edge' else 'GX-082', 'corpus_reference': CORPUS_ID,
            'scope': 'initial-page-only' if args.witness_only else 'zoom-pilot', 'browser': args.browser,
            'app': 'Microsoft Edge' if args.browser == 'edge' else BROWSER['GX_PRODUCT'],
            'canonical_case': False, 'pilot': True, 'route': 'native', 'transport': 'loopback', 'nonce': token}
    execution = {**case, 'kind': 'Execution', 'status': 'failed', 'actions': [],
                 'started_at': datetime.now(timezone.utc).isoformat()}
    witness = {**case, 'kind': 'Witness', 'status': 'incomplete', 'observations': [], 'page_diagnostics': {}}
    root = None
    try:
        require(sys.platform == 'win32' and os.name == 'nt', 'windows_required')
        execution['host'] = FORM['qualify_runner'](args.runner, os.environ, sys.getwindowsversion(), platform.machine())
        head = os.environ.get('GITHUB_SHA', '')
        require(re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'exact_source_head_required')
        execution['head'] = witness['head'] = head
        runner_temp = os.environ.get('RUNNER_TEMP')
        require(runner_temp and args.scratch.is_absolute() and args.scratch.is_dir() and
                args.scratch.resolve(strict=True) == Path(runner_temp).resolve(strict=True), 'existing_absolute_runner_temp_required')
        root = Path(tempfile.mkdtemp(prefix=f'rustdive-{args.browser}-rd082-', dir=args.scratch.resolve(strict=True)))
        run(args, root, token, execution, witness)
        execution['status'] = witness['status']
    except (Refusal, FORM['Refusal']) as exc:
        execution['reason'] = str(exc)
    except Exception as exc:
        execution['reason'] = 'pilot_exception:' + type(exc).__name__
    execution['finished_at'] = datetime.now(timezone.utc).isoformat()
    if witness['status'] == 'incomplete':
        witness['reason'] = execution.get('reason', 'required_observations_missing')
    if root is not None:
        SHARED['write_record'](root / 'execution.json', execution)
        SHARED['write_record'](root / 'witness.json', witness)
    print(json.dumps({'execution': execution, 'witness': witness}, sort_keys=True), flush=True)
    return int(execution['status'] not in ('passed', 'witness_passed'))


if __name__ == '__main__':
    sys.exit(main())
