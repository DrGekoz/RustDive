"""Untimed RD-086 Edge tab pilot, restricted to disposable Windows 2022 runners.

No clipboard, debugging protocol, alternate input motor, focus forcing or retries.
The page's only script reports read-only observations in its own document title.
Flags and OS checks are safeguards, not proof of GitHub runner provenance. OS
foreground checks around a semantic query cannot make input dispatch atomic.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import runpy
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SHARED = runpy.run_path(str(HERE / 'rustdive_edge_acceptance.py'))
FORM = runpy.run_path(str(HERE / 'rustdive_edge_form.py'))
Refusal, require = SHARED['Refusal'], SHARED['require']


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
let sequence = 0;
function onScreen(element) {
  if (!element) return false;
  const r = element.getBoundingClientRect(), s = getComputedStyle(element);
  const x = r.left + Math.min(3, r.width / 2), y = r.top + r.height / 2;
  return r.width > 3 && r.height > 0 && x >= 0 && y >= 0 && x < innerWidth && y < innerHeight &&
    s.visibility === 'visible' && s.display !== 'none' && Number(s.opacity) > 0 &&
    document.elementFromPoint(x, y) === element;
}
function observe() {
  const url = location.href === expectedUrl && location.protocol === 'file:';
  const visible = document.visibilityState === 'visible' && document.hasFocus() && onScreen(heading);
  const correct = heading.innerText === expectedHeading;
  const focus = !!link && document.hasFocus() && document.activeElement === link && onScreen(link);
  const resources = performance.getEntriesByType('resource').length;
  const receipt = `${token}-P${page}-U${+url}V${+visible}H${+correct}F${+focus}N${resources}-Q${sequence}`;
  if (document.title !== receipt) document.title = receipt;
  sequence = (sequence + 1) % 10000;
}
observe(); setInterval(observe, 1000);
</script></body></html>'''
    return (template.replace('__HEADING__', heading).replace('__LINK__', link)
            .replace('__URL__', json.dumps(url)).replace('__EXPECTED__', json.dumps(heading))
            .replace('__TOKEN__', json.dumps(token)).replace('__PAGE__', str(page)))


def decode_title(title, token):
    m = re.fullmatch(re.escape(token) + r'-P([12])-U([01])V([01])H([01])F([01])N([0-9]{1,5})-Q([0-9]{1,4})(.{0,160})', title)
    if not m:
        return None
    page, url, visible, heading, focus, resources, seq, suffix = m.groups()
    if suffix and (not suffix.startswith(' - ') or token in suffix or not all(c.isprintable() or c == '\u200b' for c in suffix)):
        return None
    return suffix, {'page': int(page), 'url_matches': url == '1', 'visible_heading': visible == '1' and heading == '1',
                    'focused_anchor': focus == '1', 'resource_requests': int(resources), 'sequence': int(seq)}


class Binding:
    def __init__(self, proc, token, diagnostics):
        self.proc, self.token, self.diagnostics = proc, token, diagnostics
        self.hwnd = self.suffix = None

    def sample(self):
        require(self.proc.poll() is None, 'edge_process_exited')
        win = SHARED['foreground']()
        if not win['hwnd'] or win['pid'] != self.proc.pid:
            return None
        require(self.hwnd is None or win['hwnd'] == self.hwnd, 'owned_foreground_hwnd_changed')
        decoded = decode_title(win['title'], self.token)
        if not decoded:
            return None
        suffix, state = decoded
        require(self.suffix is None or suffix == self.suffix, 'owned_title_suffix_changed')
        require(state['resource_requests'] == 0, 'page_resource_detected')
        self.diagnostics['last_receipt'] = {k: v for k, v in state.items() if k != 'sequence'}
        return win, suffix, state

    def wait(self, page, focus=False):
        # Require two successive fresh title sequences after each transition, not
        # a stale title left behind while the old tab was last visible.
        deadline, previous = time.monotonic() + 20, None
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

    def exact(self, title):
        sample = self.sample()
        require(sample is not None and self.hwnd is not None and sample[0]['title'] == title
                and sample[2]['url_matches'] and sample[2]['visible_heading'],
                'exact_foreground_page_changed_before_input')

    def act(self, client, title, chord, label, log):
        self.exact(title)
        meta, packet = client.tool('desktop_observe', {'include_image': False})
        require(not any(item.get('type') == 'image' for item in packet.get('content', [])), 'unexpected_image')
        semantic = meta.get('semantic') or {}
        window = semantic.get('window') or {}
        ident = window.get('id')
        # The current semantic window identity does not contain a title. Require
        # an unambiguous unprotected root node whose name is the exact full title.
        # If UIA supplies a different root name, refuse rather than infer it.
        nodes = semantic.get('nodes')
        require(isinstance(ident, str) and re.fullmatch(r'0x[0-9a-fA-F]+', ident) is not None
                and int(ident, 16) == self.hwnd and window.get('process_id') == self.proc.pid
                and semantic.get('truncated') is False and isinstance(nodes, list)
                and sum(1 for n in nodes if isinstance(n, dict) and n.get('parent') is None
                        and n.get('protected') is False and n.get('name') == title) == 1,
                'semantic_window_identity_or_full_title_missing')
        self.exact(title)
        result, packet = client.tool('desktop_act', {'action': {'key': {'chord': chord}},
                                                      'return_observation': False}, allow_refusal=True)
        state = str(result.get('state', '')).lower()
        accepted = not packet.get('isError') and state not in ('refused', 'blocked', 'failed', 'error')
        log.append({'action': label, 'owned_observer': True, 'reply_accepted': accepted})
        require(accepted, 'rustdive_action_refused')


def run(args, root, execution, observations):
    if not args.witness_only:
        require(args.exe is not None and args.exe.is_absolute() and args.exe.is_file(), 'absolute_existing_exe_required')
    preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
    require(preflight['windows_build'] == execution['host']['windows_build'] and preflight['process_session'] not in (None, 0)
            and preflight['process_session'] == preflight['console_session'] and preflight['input_desktop_readable']
            and preflight['thread_matches_input_desktop_name'], 'not_expected_console_input_desktop')
    execution['preflight'] = preflight
    cases = json.loads((HERE / 'rustdive_desktop_cases.json').read_text(encoding='utf-8'))['cases']
    require([(c['task_key'], c['route']) for c in cases if c['id'] == 'RD-086'] ==
            [('browser-local-open-new-tab', 'native')], 'unexpected_corpus_case')
    work = root / 'work'
    work.mkdir()
    env = SHARED['safe_env'](work)
    system = Path(env['SystemRoot']) / 'System32'
    for image in ('msedge.exe', 'deskdive.exe', 'rustdive.exe'):
        result = subprocess.check_output([str(system / 'tasklist.exe'), '/fo', 'csv', '/nh', '/fi', 'imagename eq ' + image],
                                         env=env, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
        lines = [line.strip() for line in result.splitlines() if line.strip()]
        require(lines == [b'INFO: No tasks are running which match the specified criteria.'],
                'preexisting_process_or_tasklist_result_unrecognized')
    edge = SHARED['edge_binary']()
    execution['app_version'] = FORM['edge_file_version'](edge)
    token = 'RD086-' + secrets.token_hex(12)
    paths = {n: work / f'{token}-{n}.html' for n in (1, 2)}
    for n, path in paths.items():
        path.write_text(page_html(token, n, path.as_uri()), encoding='utf-8')
    config = work / 'pilot.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    cmd = [str(edge), '--user-data-dir=' + str(work / 'edge-profile'), '--no-first-run', '--no-default-browser-check',
           '--disable-extensions', '--disable-sync', '--disable-signin', '--disable-background-mode', '--disable-features=msEdgeStartupBoost',
           '--disable-background-networking', '--disable-quic', '--mute-audio', '--proxy-server=http://127.0.0.1:9',
           '--host-resolver-rules=MAP * ~NOTFOUND', '--new-window', paths[1].as_uri()]
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    binding = Binding(proc, token, execution['page_diagnostics'])
    failure = None
    try:
        title, state = binding.wait(1, focus=True)
        observations.append({'stage': 'initial_page1', **state})
        if args.witness_only:
            return
        helpers = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))
        with ExitStack() as children:
            client = helpers['Mcp'](children, [str(args.exe), 'mcp', '--headless', '--standalone',
                                               '--config', str(config), '--log', 'warn'], env)
            for chord, action, target, focused in ((['Enter'], 'open_second_tab', 2, False),
                                                   (['Ctrl', 'Shift', 'Tab'], 'return_to_first_tab', 1, False),
                                                   (['Ctrl', 'Tab'], 'return_to_second_tab', 2, False)):
                # Refresh before every product query; no repeated action on refusal.
                title, _ = binding.wait(1 if action == 'open_second_tab' else (2 if target == 1 else 1),
                                        focus=(action == 'open_second_tab'))
                binding.act(client, title, chord, action, execution['actions'])
                title, state = binding.wait(target, focus=focused)
                observations.append({'stage': action, **state})
    except BaseException as exc:
        failure = exc
        raise
    finally:
        cleaned = False
        if proc.poll() is None:
            result = subprocess.run([str(system / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode == 0:
                proc.wait(timeout=10)
                cleaned = True
        execution['owned_tree_cleanup_confirmed'] = cleaned
        if cleaned:
            shutil.rmtree(work)
        elif failure is None:
            raise Refusal('owned_tree_cleanup_unconfirmed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--witness-only', action='store_true')
    parser.add_argument('--runner', choices=('windows-2022',), required=True)
    args = parser.parse_args()
    execution = {'case': 'RD-086', 'kind': 'Execution', 'pilot': True, 'route': 'native',
                 'scope': 'initial-page-only' if args.witness_only else 'two-tabs-pilot', 'status': 'failed',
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
        root = Path(tempfile.mkdtemp(prefix='rustdive-edge-rd086-', dir=args.scratch))
        run(args, root, execution, observations)
        execution['status'] = 'witness_passed' if args.witness_only else 'passed'
    # The form helper loads its own copy of the shared module through runpy.
    except (Refusal, FORM['Refusal']) as exc:
        execution['reason'] = str(exc)
    except Exception as exc:
        execution['reason'] = 'pilot_exception:' + type(exc).__name__
    execution['finished_at'] = datetime.now(timezone.utc).isoformat()
    witness = {'case': 'RD-086', 'kind': 'Witness', 'pilot': True, 'scope': execution['scope'],
               'status': execution['status'], 'observations': observations}
    if root is not None:
        SHARED['write_record'](root / 'execution.json', execution)
        SHARED['write_record'](root / 'witness.json', witness)
    print(json.dumps({'execution': execution, 'witness': witness}, sort_keys=True), flush=True)
    return int(execution['status'] not in ('passed', 'witness_passed'))


if __name__ == '__main__':
    sys.exit(main())
