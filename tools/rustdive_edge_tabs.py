"""Untimed browser tab pilot, restricted to disposable Windows 2022 runners.

No clipboard, alternate input motor, focus forcing or replay of input. File pages
use the title; loopback pages use browser challenges. An opt-in local DevTools
inventory only reads GET /json/list from the fresh runner-owned profile. It
never sends a DevTools command or substitutes for the visible page witness.
Flags and OS checks are safeguards, not proof of GitHub runner provenance. OS
foreground checks around a semantic query cannot make input dispatch atomic.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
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
import time

HERE = Path(__file__).resolve().parent
SHARED = runpy.run_path(str(HERE / 'rustdive_edge_acceptance.py'))
FORM = runpy.run_path(str(HERE / 'rustdive_edge_form.py'))
PILOT_BROWSER = SHARED['PILOT_BROWSER']
Refusal, require = SHARED['Refusal'], SHARED['require']
browser_reason = SHARED['browser_reason']
caption_suffix = SHARED['caption_suffix']


def tab_inventory(profile, urls, titles):
    """Read a bounded, redacted target list; no stored WebSocket URLs or commands."""
    try:
        with (profile / 'DevToolsActivePort').open('rb') as handle:
            endpoint = handle.read(160)
        match = re.fullmatch(rb'([1-9][0-9]{0,4})\r?\n/devtools/browser/[0-9a-fA-F-]{36}(?:\r?\n)?', endpoint)
        if not match or not 1024 <= int(match[1]) <= 65535:
            return None
        connection = HTTPConnection('127.0.0.1', int(match[1]), timeout=1.5)
        try:
            connection.request('GET', '/json/list', headers={'Connection': 'close'})
            with connection.getresponse() as response:
                if response.status != 200:
                    return None
                body = response.read(131073)
        finally:
            connection.close()
        if len(body) > 131072:
            return None
        records = json.loads(body)
    except (HTTPException, OSError, ValueError):
        return None
    if not isinstance(records, list) or len(records) > 64:
        return None
    result = {'targets': {str(page): [] for page in urls}, 'other_pages': {}}
    for record in records:
        if not isinstance(record, dict) or record.get('type') != 'page':
            continue
        uri, ident = record.get('url'), record.get('id')
        match = next((k for k, expected in urls.items() if uri == expected), None)
        if match is not None and isinstance(ident, str) and re.fullmatch('[0-9A-Fa-f]{32}', ident):
            result['targets'][str(match)].append({'id': ident, 'expected_title': record.get('title') == titles[match]})
        else:
            kind = ('browser_error' if isinstance(uri, str) and uri.startswith('chrome-error:') else
                    'blank_or_new_tab' if uri in ('', 'about:blank', 'edge://newtab/', 'chrome://newtab/') else
                    'other_or_unrecognized')
            result['other_pages'][kind] = result['other_pages'].get(kind, 0) + 1
    return result


def redacted_caption_kind(title, titles, urls, browser='edge'):
    """Classify only the owned app caption, never disclose its raw contents."""
    for page, marker in titles.items():
        if marker in title:
            return f'own_page_{page}_marker_' + ('at_start' if title.startswith(marker) else 'embedded')
        if urls[page] in title:
            return f'own_page_{page}_url'
    normalized = title.replace('\u200b', '').strip().lower()
    if not normalized:
        return 'empty'
    if normalized.startswith(('new tab', 'about:blank')):
        return 'new_tab_or_blank'
    if normalized.startswith(('this page', 'this site', 'hmmm', 'err_', 'your connection')):
        return 'known_browser_error_caption'
    if normalized == browser_reason(browser, 'microsoft edge', 'opera gx'):
        return 'browser_only'
    return 'other'


class LocalTabs(SHARED['BrowserWitness']):
    """Serve only run-specific local pages and witness whether page two was requested."""

    def html(self, page):
        base = super().html(page)
        if page == 2:
            return base
        anchor = '<a id="link" '
        require(base.count(anchor) == 1, 'unexpected_base_witness_markup')
        return base.replace(anchor, '<a id="link" target="_blank" rel="noopener" ', 1)


def page_html(token, page, url):
    require(re.fullmatch(r'RD086-[0-9a-f]{24}', token) is not None and page in (1, 2), 'invalid_fixture')
    heading = f'RustDive local page {page}'
    link = f'<a id="link" href="{token}-2.html" target="_blank" rel="noopener" autofocus>Open another local page</a>' if page == 1 else ''
    # href and token are generated here, never supplied by the environment.
    template = '''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; connect-src 'none'; form-action 'none'; base-uri 'none'; object-src 'none'">
<title>Offline test</title></head><body><h1 id="heading">__HEADING__</h1>__LINK__
<script>
const expectedUrl = __URL__, expectedHeading = __EXPECTED__, token = __TOKEN__, page = __PAGE__;
const heading = document.getElementById('heading'), link = document.getElementById('link');
let sequence = 0, enters = 0, activations = 0;
if (link) {
  link.addEventListener('keydown', event => { if (event.isTrusted && event.key === 'Enter') enters++; });
  link.addEventListener('click', event => { if (event.isTrusted) activations++; });
}
function onScreen(element) {
  if (!element) return false;
  const r = element.getBoundingClientRect(), s = getComputedStyle(element);
  const x = r.left + Math.min(3, r.width / 2), y = r.top + r.height / 2;
  return r.width > 3 && r.height > 0 && x >= 0 && y >= 0 && x < innerWidth && y < innerHeight &&
    s.visibility === 'visible' && s.display !== 'none' && Number(s.opacity) > 0 &&
    document.elementFromPoint(x, y) === element;
}
function observe() {
  const url = location.href === expectedUrl;
  const visible = document.visibilityState === 'visible' && onScreen(heading);
  const correct = heading.innerText === expectedHeading;
  const focus = !!link && document.hasFocus() && document.activeElement === link && onScreen(link);
  const resources = performance.getEntriesByType('resource').length;
  const receipt = `${token}-P${page}-U${+url}V${+visible}H${+correct}F${+focus}N${resources}-K${enters}C${activations}-Q${sequence}`;
  if (document.title !== receipt) document.title = receipt;
  sequence = (sequence + 1) % 10000;
}
observe(); setInterval(observe, 1000);
</script></body></html>'''
    return (template.replace('__HEADING__', heading).replace('__LINK__', link)
            .replace('__URL__', json.dumps(url)).replace('__EXPECTED__', json.dumps(heading))
            .replace('__TOKEN__', json.dumps(token)).replace('__PAGE__', str(page)))


def decode_title(title, token):
    m = re.fullmatch(re.escape(token) + r'-P([12])-U([01])V([01])H([01])F([01])N([0-9]{1,5})-K([0-9]{1,4})C([0-9]{1,4})-Q([0-9]{1,4})(.{0,160})', title)
    if not m:
        return None
    page, url, visible, heading, focus, resources, enters, clicks, seq, suffix = m.groups()
    if suffix and (not suffix.startswith(' - ') or token in suffix or not all(c.isprintable() or c == '\u200b' for c in suffix)):
        return None
    return suffix, {'page': int(page), 'url_matches': url == '1', 'visible_heading': visible == '1' and heading == '1',
                    'focused_anchor': focus == '1', 'resource_requests': int(resources), 'sequence': int(seq),
                    'trusted_enter_events': int(enters), 'trusted_anchor_activations': int(clicks)}


class Binding:
    def __init__(self, proc, token, diagnostics, browser, ready):
        self.proc, self.token, self.diagnostics = proc, token, diagnostics
        self.browser, self.ready = browser, ready
        self.hwnd = self.suffix = None

    def owned_window(self):
        require(self.proc.poll() is None, browser_reason(self.browser, 'edge_process_exited', 'opera_gx_process_exited_or_handoff'))
        win = SHARED['foreground']()
        owned = bool(win['hwnd'] and win['pid'] == self.proc.pid)
        self.diagnostics[browser_reason(self.browser, 'owned_edge_foreground', 'owned_opera_gx_foreground')] = owned
        if not owned:
            return None
        require(self.hwnd is None or win['hwnd'] == self.hwnd, 'owned_foreground_hwnd_changed')
        return win if self.ready() else None

    def sample(self):
        win = self.owned_window()
        if win is None:
            return None
        decoded = decode_title(win['title'], self.token)
        self.diagnostics['fixture_title_decoded'] = decoded is not None
        if not decoded:
            return None
        suffix, state = decoded
        require(self.suffix is None or suffix == self.suffix, 'owned_title_suffix_changed')
        require(state['resource_requests'] == 0, 'page_resource_detected')
        self.diagnostics['last_receipt'] = {k: v for k, v in state.items() if k != 'sequence'}
        return win, suffix, state

    def wait(self, page, focus=False, timeout=20):
        # Require two successive fresh title sequences after each transition, not
        # a stale title left behind while the old tab was last visible.
        deadline, previous = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            sample = self.sample()
            if sample:
                win, suffix, state = sample
                if (state['page'] == page and state['url_matches'] and state['visible_heading']
                        and (not focus or state['focused_anchor'])):
                    if previous is not None and state['sequence'] != previous:
                        self.hwnd, self.suffix = win['hwnd'], suffix
                        return win['title'], {k: v for k, v in state.items() if k != 'sequence'}
                    previous = state['sequence']
                else:
                    previous = None
            else:
                previous = None
            time.sleep(.06)
        raise Refusal('expected_fresh_visible_page_missing')

    def exact(self, title, focus=False):
        sample = self.sample()
        require(sample is not None and self.hwnd is not None and sample[0]['title'] == title
                and sample[2]['url_matches'] and sample[2]['visible_heading']
                and (not focus or sample[2]['focused_anchor']),
                'exact_foreground_page_changed_before_input')

    def before_dispatch(self, title, focus):
        self.exact(title, focus)

    def act(self, client, title, chord, label, log):
        focus = label == 'open_second_tab'
        self.exact(title, focus)
        meta, packet = client.tool('desktop_observe', {'include_image': False})
        require(not any(item.get('type') == 'image' for item in packet.get('content', [])), 'unexpected_image')
        semantic = meta.get('semantic') or {}
        window = semantic.get('window') or {}
        ident = window.get('id')
        # Semantic scope is HWND/PID, not an accessibility node's display name.
        # This is a window-bound key command, not a semantic-node action. The
        # independent full foreground title is checked on both sides of this read.
        require(isinstance(ident, str) and re.fullmatch(r'0x[0-9a-fA-F]+', ident) is not None
                and int(ident, 16) == self.hwnd and window.get('process_id') == self.proc.pid,
                browser_reason(self.browser, 'product_observer_not_bound_to_edge', 'product_observer_not_bound_to_opera_gx'))
        self.before_dispatch(title, focus)
        entry = {'action': label, 'owned_observer': True, 'reply_accepted': False}
        log.append(entry)
        result, packet = client.tool('desktop_act', {'action': {'key': {'chord': chord}},
                                                      'return_observation': False}, allow_refusal=True)
        accepted = packet.get('isError') is False and result.get('status') in (
            'executed', 'verified', 'applied_unverified')
        entry['reply_accepted'] = accepted
        entry['product_execution'] = result['status'] if accepted else 'refused'
        require(accepted, 'rustdive_action_refused')


class LoopbackBinding(Binding):
    def __init__(self, proc, token, diagnostics, browser, ready, pages):
        super().__init__(proc, token, diagnostics, browser, ready)
        self.pages, self.armed = pages, None

    def sample(self):
        win = self.owned_window()
        if win is None:
            self.armed = None
            return None
        self.diagnostics['owned_caption_kind'] = redacted_caption_kind(
            win['title'], self.pages.titles, {n: self.pages.url(n) for n in self.pages.paths}, self.browser)
        for page, marker in self.pages.titles.items():
            suffix = caption_suffix(win['title'], marker, self.token)
            if suffix is None:
                continue
            # Browser decoration can differ across tabs. For input, Binding.act
            # still requires the entire unmodified caption both before and
            # after a semantic identity check and a fresh visible page receipt.
            self.diagnostics['recognized_title_page'] = page
            if self.armed != page:
                self.pages.arm(page)
                self.armed = page
            raw, _ = self.pages.snapshot()
            if raw is None:
                return None
            state = {'page': page, 'url_matches': raw['address_matches'],
                     'visible_heading': raw['visible_heading'], 'focused_anchor': raw['focused_anchor']}
            self.diagnostics['last_receipt'] = state
            return win, suffix, state
        self.armed = None
        self.diagnostics['recognized_title_page'] = None
        return None

    def before_dispatch(self, title, focus):
        if self.browser == 'opera-gx':
            # Do not reuse the witness from before the product's semantic read.
            # Stay on the same owned window and full caption while re-arming.
            self.exact(title, focus)
            require(self.armed in self.pages.paths, 'expected_witness_page_missing_before_input')
            self.pages.arm(self.armed)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                win = self.owned_window()
                require(win is not None and win['title'] == title, 'exact_foreground_page_changed_before_input')
                if self.pages.snapshot()[0] is not None:
                    break
                time.sleep(.06)
            else:
                raise Refusal('fresh_loopback_receipt_missing_before_input')
        super().before_dispatch(title, focus)

    def wait(self, page, focus=False, timeout=20):
        self.armed = None  # Fresh app-side challenge for every required witness.
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            sample = self.sample()
            if sample:
                win, suffix, state = sample
                if state['page'] == page and state['url_matches'] and state['visible_heading'] and (not focus or state['focused_anchor']):
                    self.hwnd, self.suffix = win['hwnd'], suffix
                    return win['title'], state
            time.sleep(.06)
        raise Refusal('expected_fresh_visible_page_missing')

    def diagnose(self):
        """Sample page-driven receipts after refusal; never use them to admit input."""
        replies = {}
        for page in (2, 1):
            win = SHARED['foreground']()
            if self.proc.poll() is not None or self.hwnd is None or win['pid'] != self.proc.pid or win['hwnd'] != self.hwnd:
                break
            self.pages.arm(page)
            deadline = time.monotonic() + 2.5
            state = None
            while time.monotonic() < deadline:
                win = SHARED['foreground']()
                if self.proc.poll() is not None or win['pid'] != self.proc.pid or win['hwnd'] != self.hwnd:
                    break
                state, _ = self.pages.snapshot()
                if state is not None:
                    break
                time.sleep(.075)
            replies[str(page)] = state
        return replies


def run(args, root, execution, observations):
    if not args.witness_only:
        require(args.exe is not None and args.exe.is_absolute() and args.exe.is_file(), 'absolute_existing_exe_required')
    preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
    require(preflight['windows_build'] == execution['host']['windows_build'] and preflight['process_session'] not in (None, 0)
            and preflight['process_session'] == preflight['console_session'] and preflight['input_desktop_readable']
            and preflight['thread_matches_input_desktop_name'], 'not_expected_console_input_desktop')
    execution['preflight'] = preflight
    cases = json.loads((HERE / 'rustdive_desktop_cases.json').read_text(encoding='utf-8'))['cases']
    require([(c['task_key'], c['route'], c['app']) for c in cases if c['id'] == 'RD-086'] ==
            [('browser-local-open-new-tab', 'native', 'Microsoft Edge')], 'unexpected_corpus_case')
    require(not args.tab_inventory or args.transport == 'loopback', 'inventory_requires_loopback_fixture')
    require(args.browser == 'edge' or args.transport == 'loopback', 'opera_gx_requires_loopback_fixture')
    work = (root / 'work').resolve()
    work.mkdir()
    env = SHARED['safe_env'](work)
    system = Path(env['SystemRoot']) / 'System32'
    PILOT_BROWSER['ensure_no_existing_processes'](system, env, args.browser,
                                                  'preexisting_process_or_tasklist_result_unrecognized')
    executable, version = PILOT_BROWSER['resolve_browser'](args.browser, os.environ)
    execution['app_version'] = FORM['edge_file_version'](executable) if args.browser == 'edge' else version
    token = 'RD086-' + secrets.token_hex(12)
    with ExitStack() as servers:
        pages = servers.enter_context(LocalTabs(token)) if args.transport == 'loopback' else None
        if pages:
            initial = pages.url(1)
        else:
            paths = {n: work / f'{token}-{n}.html' for n in (1, 2)}
            for n, path in paths.items():
                path.write_text(page_html(token, n, path.as_uri()), encoding='utf-8')
            initial = paths[1].as_uri()
        try:
            run_tabs(args, work, env, system, executable, token, initial, pages, execution, observations)
        finally:
            if pages:
                execution['loopback_pages_served'] = pages.snapshot()[1]


def tab_chord(browser, direction):
    """GX Ctrl+Tab opens its recent-tab switcher rather than stepping directly."""
    require(direction in ('left', 'right'), 'unsupported_tab_direction')
    if browser == 'opera-gx':
        return ['Ctrl', 'PageUp' if direction == 'left' else 'PageDown']
    return ['Ctrl', 'Shift', 'Tab'] if direction == 'left' else ['Ctrl', 'Tab']


def run_tabs(args, work, env, system, executable, token, initial, pages, execution, observations):
    config = work / 'pilot.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    profile = work / (args.browser + '-profile')
    cmd = PILOT_BROWSER['browser_command'](args.browser, executable, profile, initial,
                                           tab=True, inventory=args.tab_inventory)
    proc = subprocess.Popen(cmd, executable=str(executable), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def ready():
        return PILOT_BROWSER['owned_profile_ready'](proc, executable, profile, args.browser)

    binding_args = proc, token, execution['page_diagnostics'], args.browser, ready
    binding = LoopbackBinding(*binding_args, pages) if pages else Binding(*binding_args)

    def inventory():
        return tab_inventory(profile, {n: pages.url(n) for n in pages.paths}, pages.titles)

    failure = None
    try:
        title, state = binding.wait(1, focus=True)
        if args.browser == 'opera-gx':
            execution.update({'browser_pid': proc.pid, 'owned_hwnd': binding.hwnd})
        observations.append({'stage': 'initial_page1', **state})
        if args.tab_inventory:
            listing, deadline = None, time.monotonic() + 5
            while time.monotonic() < deadline and proc.poll() is None:
                listing = inventory()
                if (listing and len(listing['targets']['1']) == 1 and listing['targets']['1'][0]['expected_title']
                        and not listing['targets']['2'] and not listing['other_pages']):
                    break
                time.sleep(.1)
            else:
                execution['initial_tab_inventory'] = listing
                raise Refusal('initial_inventory_not_exactly_one_owned_fixture_tab')
            execution['initial_tab_inventory'] = listing
        if args.witness_only:
            return
        helpers = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))
        with ExitStack() as children:
            client = helpers['Mcp'](children, [str(args.exe), 'mcp', '--headless', '--standalone',
                                               '--config', str(config), '--log', 'warn'], env)
            title, _ = binding.wait(1, focus=True)
            if pages:
                require(pages.snapshot()[1] == [1], 'second_page_requested_before_action')
            binding.act(client, title, ['Enter'], 'open_second_tab', execution['actions'])
            try:
                title, state = binding.wait(2, timeout=8)
            except Refusal as exc:
                # Some browsers select the new tab in the background. Do not
                # try Enter again. Confirm the second local document was
                # requested and that the original page is still foreground.
                if str(exc) != 'expected_fresh_visible_page_missing' or not pages or pages.snapshot()[1] != [1, 2]:
                    raise
                title, _ = binding.wait(1, timeout=4)
                binding.act(client, title, tab_chord(args.browser, 'right'), 'select_opened_tab', execution['actions'])
                title, state = binding.wait(2)
            observations.append({'stage': 'second_tab_visible', **state})
            for direction, action, current, target in (('left', 'return_to_first_tab', 2, 1),
                                                        ('right', 'return_to_second_tab', 1, 2)):
                title, _ = binding.wait(current)
                binding.act(client, title, tab_chord(args.browser, direction), action, execution['actions'])
                title, state = binding.wait(target)
                observations.append({'stage': action, **state})
            if args.tab_inventory:
                listing = inventory()
                execution['final_tab_inventory'] = listing
                require(listing and not listing['other_pages'] and len(listing['targets']['2']) == 1
                        and listing['targets']['2'][0]['expected_title']
                        and listing['targets']['1'] == execution['initial_tab_inventory']['targets']['1']
                        and listing['targets']['2'][0]['id'] != listing['targets']['1'][0]['id'],
                        'final_inventory_does_not_prove_two_retained_fixture_tabs')
    except BaseException as exc:
        failure = exc
        if pages and isinstance(exc, Refusal) and str(exc) == 'expected_fresh_visible_page_missing' and execution['actions']:
            execution['page_diagnostics']['read_only_replies_after_refusal'] = binding.diagnose()
        raise
    finally:
        cleaned = False
        if args.browser == 'opera-gx':
            PILOT_BROWSER['request_owned_close'](proc, binding.hwnd)
            if proc.poll() == 0:
                PILOT_BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'browser_child_did_not_close')
                cleaned = True
        if proc.poll() is None:
            if args.tab_inventory and 'final_tab_inventory' not in execution:
                execution['final_tab_inventory'] = inventory()
            result = subprocess.run([str(system / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode == 0:
                proc.wait(timeout=10)
                cleaned = True
        execution['owned_tree_cleanup_confirmed'] = cleaned
        if cleaned:
            try:
                PILOT_BROWSER['remove_owned_work'](work.parent, execution.setdefault('cleanup', {}))
            except Refusal:
                if failure is None:
                    raise
        elif failure is None:
            raise Refusal('owned_tree_cleanup_unconfirmed')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--witness-only', action='store_true')
    parser.add_argument('--runner', choices=('windows-2022',), required=True)
    parser.add_argument('--transport', choices=('file', 'loopback'), default='loopback')
    parser.add_argument('--tab-inventory', action='store_true', help='Opt-in read-only tab inventory on the disposable runner')
    PILOT_BROWSER['add_browser_argument'](parser)
    return parser.parse_args(argv)


def main():
    args = parse_args()
    case = PILOT_BROWSER['case_fields'](args.browser, 'RD-086')
    execution = {**case, 'kind': 'Execution', 'pilot': True, 'route': 'native',
                 'scope': 'initial-page-only' if args.witness_only else 'two-tabs-pilot', 'status': 'failed',
                 'transport': args.transport,
                 'started_at': datetime.now(timezone.utc).isoformat(), 'actions': [], 'page_diagnostics': {}}
    observations, root = [], None
    try:
        require(sys.platform == 'win32' and os.name == 'nt', 'windows_required')
        execution['host'] = FORM['qualify_runner'](args.runner, os.environ, sys.getwindowsversion(), platform.machine())
        head = os.environ.get('GITHUB_SHA', '')
        require(re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'exact_source_head_required')
        execution['head'] = head
        runner_temp = os.environ.get('RUNNER_TEMP')
        require(runner_temp and args.scratch.is_absolute() and args.scratch.is_dir()
                and args.scratch.resolve(strict=True) == Path(runner_temp).resolve(strict=True),
                'existing_absolute_runner_temp_required')
        root = Path(tempfile.mkdtemp(prefix=f'rustdive-{args.browser}-rd086-', dir=args.scratch))
        run(args, root, execution, observations)
        execution['status'] = 'witness_passed' if args.witness_only else 'passed'
    # The form helper loads its own copy of the shared module through runpy.
    except (Refusal, FORM['Refusal']) as exc:
        execution['reason'] = str(exc)
    except Exception as exc:
        execution['reason'] = 'pilot_exception:' + type(exc).__name__
    execution['finished_at'] = datetime.now(timezone.utc).isoformat()
    witness = {**case, 'kind': 'Witness', 'pilot': True, 'scope': execution['scope'],
               'status': execution['status'], 'observations': observations}
    if root is not None:
        SHARED['write_record'](root / 'execution.json', execution)
        SHARED['write_record'](root / 'witness.json', witness)
    print(json.dumps({'execution': execution, 'witness': witness}, sort_keys=True), flush=True)
    return int(execution['status'] not in ('passed', 'witness_passed'))


if __name__ == '__main__':
    sys.exit(main())
