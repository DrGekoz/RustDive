"""Untimed form-reset and literal-draft pilots on disposable GitHub Windows images.

Use a real browser with a fresh profile: a local file for Edge (RD-089) or one
loopback document for Opera GX (GX-089). Both report form state through the
title and block subresources, form navigation and script-driven input. The
opt-in draft pilot is a browser-only witness, not a release case or terminal
insertion. Only the real RustDive owner sends input. The harness checks exact
process/window/title before and after its semantic read. It does not prove an
atomic OS focus guarantee or network isolation of the whole runner.
"""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import platform
from queue import Empty, Queue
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
PILOT_BROWSER = SHARED['PILOT_BROWSER']
Refusal, require = SHARED['Refusal'], SHARED['require']
browser_reason = SHARED['browser_reason']
DRAFT_LITERAL = 'Preserve JSONDecodeError in the report and fix the JSON syntax.'
DRAFT_MULTILINE = DRAFT_LITERAL + '\r\nThis second line must never be staged.'
DRAFT_INSTRUCTION = 'Name the exact exception and propose a focused fix.'
HIDE_CONSOLE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def require_draft_support(exe, work, env):
    # The GX branch has the ordinary draft command but not the staging flag.
    # Probe without a browser, stdin context, network fixture or MCP process.
    result = subprocess.run([str(exe), 'draft', '--help'], cwd=work, env=env,
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=12,
                            creationflags=HIDE_CONSOLE)
    require(result.returncode == 0, 'draft_capability_probe_failed')
    require(re.search(rb'(?m)^[ \t]+--for-staging(?:[ \t]|\r?$)', result.stdout) is not None,
            'draft_for_staging_unsupported')


def validate_literal_draft(exe, work):
    """Run the staging checks from e14fa00's draft stdin smoke, never an input route."""
    # The original ordinary-preview smoke on this branch does not implement
    # these staging checks. Keep this narrow port local to the opt-in pilot.
    requests = Queue()
    responses = iter((DRAFT_LITERAL, DRAFT_MULTILINE, DRAFT_MULTILINE))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                self.connection.settimeout(3)
                require(self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'
                        and self.path == '/v1/chat/completions', 'unexpected_draft_endpoint')
                require(not any(self.headers.get(name) for name in ('Authorization', 'x-api-key', 'Cookie')),
                        'unexpected_draft_credentials')
                size = int(self.headers.get('Content-Length', '0'))
                require(0 < size < 100_000, 'unexpected_draft_body_size')
                request = json.loads(self.rfile.read(size))
                require(request['model'] == 'fixture' and request['stream'] is False
                        and not {'tools', 'tool_choice', 'functions', 'function_call'}.intersection(request),
                        'expected_text_only_draft_request')
                require([message['role'] for message in request['messages']] == ['system', 'user'],
                        'unexpected_draft_roles')
                user = json.loads(request['messages'][-1]['content'])
                require(set(user) == {'instruction', 'untrusted_terminal_output'}
                        and user['instruction'] == DRAFT_INSTRUCTION, 'unexpected_draft_instruction')
                text = next(responses, None)
                require(text is not None, 'unexpected_extra_draft_request')
            except (KeyError, OSError, Refusal, TypeError, ValueError):
                requests.put(('invalid', None))
                self.send_error(400)
                return
            requests.put(('context', user['untrusted_terminal_output']))
            reply = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': text}}]}).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with tempfile.TemporaryDirectory(dir=work, prefix='draft-compose-') as folder, \
            HTTPServer(('127.0.0.1', 0), Handler) as http:
        root = Path(folder)
        env = SHARED['safe_env'](root)
        diagnostic = subprocess.run([sys.executable, '-I', '-c', 'import json; json.loads("{")'],
                                    cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=5, creationflags=HIDE_CONSOLE)
        raw = diagnostic.stderr
        require(diagnostic.returncode != 0 and b'json.decoder.JSONDecodeError:' in raw,
                'expected_owned_python_diagnostic_missing')
        expected_context = raw.decode('utf-8')
        server = threading.Thread(target=http.serve_forever, daemon=True)
        server.start()
        command = [str(exe), 'draft', '--provider', 'loopback', '--endpoint',
                   f'http://127.0.0.1:{http.server_port}/v1', '--model', 'fixture',
                   '--instruction', DRAFT_INSTRUCTION, '--context-stdin']

        def call(*flags):
            return subprocess.run(command + list(flags), cwd=root, env=env, input=raw,
                                  capture_output=True, timeout=18, creationflags=HIDE_CONSOLE)

        def check_peer():
            require(requests.get(timeout=1) == ('context', expected_context) and requests.empty(),
                    'incorrect_staging_context_or_request_count')

        try:
            rejected = call('--for-staging')
            require(rejected.returncode != 0 and not rejected.stdout and b'--json' in rejected.stderr
                    and requests.empty(), 'staging_without_json_not_rejected_before_http')

            approved = call('--for-staging', '--json')
            require(approved.returncode == 0, 'valid_staging_draft_refused')
            preview = json.loads(approved.stdout)
            require(isinstance(preview, dict) and set(preview) == {'draft', 'staging_eligible', 'submitted'}
                    and preview['draft'] == DRAFT_LITERAL and preview['staging_eligible'] is True
                    and preview['submitted'] is False, 'staging_draft_did_not_match')
            check_peer()

            rejected = call('--for-staging', '--json')
            failure = json.loads(rejected.stdout) if rejected.stdout else {}
            require(rejected.returncode != 0 and isinstance(failure, dict) and failure.get('ok') is False
                    and not {'draft', 'staging_eligible'}.intersection(failure)
                    and isinstance(failure.get('detail'), str) and 'single-line printable ASCII' in failure['detail']
                    and DRAFT_MULTILINE.encode('utf-8') not in rejected.stderr, 'multiline_staging_not_rejected')
            check_peer()

            ordinary = call('--json')
            require(ordinary.returncode == 0, 'ordinary_draft_refused')
            preview_only = json.loads(ordinary.stdout)
            require(isinstance(preview_only, dict) and set(preview_only) == {'draft', 'submitted'}
                    and preview_only['draft'] == DRAFT_MULTILINE and preview_only['submitted'] is False,
                    'ordinary_preview_should_preserve_multiline')
            check_peer()
            return preview['draft']
        finally:
            http.shutdown()
            server.join(timeout=3)


def qualify_runner(label, env, version, machine):
    """Require the selected runner image as well as the observed OS and architecture."""
    require(all(env.get(key) == value for key, value in {
        'GITHUB_ACTIONS': 'true', 'CI': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted',
        'RUNNER_OS': 'Windows',
    }.items()), 'disposable_github_hosted_windows_required')
    arch = machine.upper()
    if label == 'windows-11-arm':
        admitted = (env.get('ImageOS') == 'win11-vs2026-arm64' and env.get('RUNNER_ARCH') == arch == 'ARM64'
                    and version.product_type == 1 and version.build >= 22000)
    else:
        admitted = (label == 'windows-2022' and env.get('ImageOS') == 'win22'
                    and env.get('RUNNER_ARCH') == 'X64' and arch == 'AMD64'
                    and version.product_type == 3 and version.build == 20348)
    require(admitted, 'selected_runner_image_os_or_architecture_mismatch')
    return {'runner_label': label, 'image': env['ImageOS'], 'architecture': arch,
            'product_type': version.product_type, 'windows_build': version.build}


def edge_file_version(path):
    """Read the owned executable's fixed file version without launching a process."""
    ver = C.WinDLL('version', use_last_error=True)
    size = ver.GetFileVersionInfoSizeW
    size.argtypes, size.restype = (W.LPCWSTR, C.POINTER(W.DWORD)), W.DWORD
    load = ver.GetFileVersionInfoW
    load.argtypes, load.restype = (W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID), W.BOOL
    query = ver.VerQueryValueW
    query.argtypes = (W.LPCVOID, W.LPCWSTR, C.POINTER(W.LPVOID), C.POINTER(W.UINT))
    query.restype = W.BOOL
    ignored = W.DWORD()
    capacity = size(str(path), C.byref(ignored))
    require(0 < capacity <= 2 * 1024 * 1024, 'edge_version_resource_unavailable')
    buf = C.create_string_buffer(capacity)
    require(load(str(path), 0, capacity, buf), 'edge_version_resource_read_failed')
    data, length = W.LPVOID(), W.UINT()
    require(query(buf, '\\', C.byref(data), C.byref(length)) and data.value is not None and length.value >= 52,
            'edge_fixed_file_version_unavailable')
    fixed = C.cast(data, C.POINTER(W.DWORD))
    require(fixed[0] == 0xFEEF04BD, 'edge_fixed_file_version_invalid')
    ms, ls = fixed[2], fixed[3]
    return '.'.join(str(part) for part in (ms >> 16, ms & 0xffff, ls >> 16, ls & 0xffff))


def form_html(token, expected_url=None, *, draft_pilot=False):
    prefix = 'RDDRAFT' if draft_pilot else 'RD089'
    require(re.fullmatch(prefix + r'-[0-9a-f]{24}', token) is not None, 'invalid_pilot_token')
    # The page knows the fixed answer, not the CLI output; it never writes the field.
    expected = json.dumps(DRAFT_LITERAL) if draft_pilot else "'updated'"
    draft_setup = '''
let enters = 0;
const documentId = Array.from(crypto.getRandomValues(new Uint8Array(8)),
    byte => byte.toString(16).padStart(2, '0')).join('');
document.addEventListener('keydown', event => { if (event.key === 'Enter') enters++; }, true);''' if draft_pilot else ''
    return '''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; connect-src 'none'; form-action 'none'; base-uri 'none'">
<title>Offline RustDive form</title></head><body>
<h1>Offline RustDive form</h1>
<form id="form" autocomplete="off"><label for="field">Local test text</label>
<input id="field" type="text" value="start" autofocus>
<button id="reset" type="reset">Reset</button></form>
<script>
const field = document.getElementById('field');
const reset = document.getElementById('reset');
const form = document.getElementById('form');
const token = __PILOT_TOKEN__;
const expectedUrl = __EXPECTED_URL__;__DRAFT_SETUP__
let submissions = 0, resets = 0, violations = 0;
form.addEventListener('submit', () => { submissions++; });
form.addEventListener('reset', () => { resets++; });
document.addEventListener('securitypolicyviolation', () => { violations++; });
function onScreen(element) {
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 &&
        document.elementFromPoint(rect.x + rect.width/2, rect.y + rect.height/2) === element;
}
function observe() {
    const value = field.value === 'start' ? 'D' : field.value === __EXPECTED_VALUE__ ? 'E' : 'O';
    const focus = document.activeElement === field ? 'I' : document.activeElement === reset ? 'B' : 'X';
    const selected = Number(field.selectionStart === 0 && field.selectionEnd === field.value.length);
    const expectedPage = expectedUrl === null
        ? location.protocol === 'file:' && location.pathname.endsWith('/' + token + '.html')
        : location.href === expectedUrl;
    const visible = Number(window === top && document.visibilityState === 'visible' && document.hasFocus() &&
        expectedPage && onScreen(field) && onScreen(reset));
    const resourceCount = performance.getEntriesByType('resource').length;
    const receipt = `${token}-${value}${focus}${selected}${visible}-S${submissions}R${resets}C${violations}N${resourceCount}__DRAFT_SUFFIX__`;
    if (document.title !== receipt) document.title = receipt;
}
setInterval(observe, 60);
</script></body></html>'''.replace('__PILOT_TOKEN__', json.dumps(token)).replace(
        '__EXPECTED_URL__', json.dumps(expected_url)).replace('__EXPECTED_VALUE__', expected).replace(
        '__DRAFT_SETUP__', draft_setup).replace('__DRAFT_SUFFIX__', 'K${enters}P${documentId}' if draft_pilot else '')


class LoopbackForm(SHARED['BrowserWitness']):
    def __init__(self, token, *, draft_pilot=False):
        super().__init__(token, page_numbers=(1,), receipts=False)
        self.token = token
        self.draft_pilot = draft_pilot

    def html(self, page):
        return form_html(self.token, self.url(page), draft_pilot=self.draft_pilot)


def decode_title(title, token):
    draft_pilot = token.startswith('RDDRAFT-')
    draft_suffix = r'K([0-9]{1,4})P([0-9a-f]{16})' if draft_pilot else ''
    match = re.fullmatch(re.escape(token) + r'-([DEO])([IBX])([01])([01])-S([0-9]{1,4})R([0-9]{1,4})C([0-9]{1,4})N([0-9]{1,4})'
                         + draft_suffix + r'(.{0,160})', title)
    if not match:
        return None
    value, focused, selected, visible, submit, reset, csp, resource, *draft, suffix = match.groups()
    # Only the browser's title suffix may follow the witness. Do not accept a
    # nonce embedded in another title or an extra witness token in the suffix.
    if suffix and SHARED['caption_suffix'](title, title[:-len(suffix)], token) is None:
        return None
    state = {'value': {'D': 'default', 'E': 'edited', 'O': 'unexpected'}[value],
             'focus': {'I': 'field', 'B': 'reset', 'X': 'other'}[focused],
             'all_selected': selected == '1', 'visible': visible == '1',
             'submissions': int(submit), 'resets': int(reset),
             'csp_violations': int(csp), 'resource_requests': int(resource)}
    if draft_pilot:
        state.update(enter_keydowns=int(draft[0]), document_id=draft[1])
    return suffix, state


def draft_action_accepted(result, packet):
    # Require the supported Owner receipt, not a text fallback, observation,
    # workflow result, replay report or a contradictory verification verdict.
    if (packet.get('isError') is not False or not isinstance(packet.get('structuredContent'), dict)
            or packet['structuredContent'] != result
            or any(item.get('type') != 'text' for item in packet.get('content', []))):
        return False
    status = result.get('status')
    common = {'status', 'observation_id', 'timings'}
    if status == 'verified':
        verdict = result.get('verdict')
        return (not set(result).difference(common, ('verdict', 'elapsed_ms')) and isinstance(verdict, dict)
                and set(verdict) in ({'confirmed'}, {'uncertain'}))
    if status == 'applied_unverified':
        return not set(result).difference(common, ('reason', 'retryable')) and result.get('retryable') is False
    return status == 'executed' and not set(result).difference(common)


class Binding:
    def __init__(self, proc, token, diagnostics, browser, ready):
        self.proc, self.token, self.diagnostics = proc, token, diagnostics
        self.browser, self.ready = browser, ready
        self.hwnd, self.suffix = None, None
        self.draft_pilot = token.startswith('RDDRAFT-')
        self.document_id = None

    def sample(self):
        require(self.proc.poll() is None, browser_reason(self.browser, 'edge_process_exited', 'opera_gx_process_exited_or_handoff'))
        window = SHARED['foreground']()
        if not window['hwnd'] or window['pid'] != self.proc.pid:
            return None
        require(self.hwnd is None or window['hwnd'] == self.hwnd, 'owned_foreground_hwnd_changed')
        self.diagnostics[browser_reason(self.browser, 'edge_foreground_seen', 'opera_gx_foreground_seen')] = True
        sample = decode_title(window['title'], self.token)
        if self.browser == 'opera-gx':
            self.diagnostics['static_form_title_seen'] = window['title'].startswith('Offline RustDive form')
            self.diagnostics['fixture_prefix_seen'] = window['title'].startswith(self.token + '-')
            self.diagnostics['parsed_form_caption'] = sample is not None
        if sample is None or not self.ready():
            return None
        suffix, state = sample
        require(self.suffix is None or self.suffix == suffix, 'owned_title_suffix_changed')
        if self.draft_pilot:
            document_id = state.pop('document_id')
            require(self.document_id is None or self.document_id == document_id, 'owned_draft_document_changed')
            self.document_id = document_id
        self.diagnostics['last_receipt'] = state
        if self.draft_pilot:
            require(state['enter_keydowns'] == 0, 'unexpected_enter_keydown')
            require(state['resets'] == 0, 'unexpected_native_reset_event')
        require(not (state['submissions'] or state['csp_violations'] or state['resource_requests']),
                'form_submission_or_page_resource_detected')
        return window, suffix, state

    def wait(self, value, focus, resets, selected=None, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            sample = self.sample()
            if sample:
                window, suffix, state = sample
                require(state['resets'] <= resets, 'unexpected_native_reset_event')
                if (state['visible'] and state['value'] == value and state['focus'] == focus
                        and state['resets'] == resets and (selected is None or state['all_selected'] == selected)):
                    self.hwnd, self.suffix = window['hwnd'], suffix
                    return window['title'], state
            time.sleep(.06)
        raise Refusal('expected_visible_form_state_missing')

    def assert_exact(self, title):
        sample = self.sample()
        require(sample is not None and self.hwnd is not None and sample[0]['title'] == title
                and sample[2]['visible'], 'exact_foreground_form_changed_before_input')
        return sample[2]

    def act(self, mcp, title, action, receipt, log):
        # Separate app-side witness (title) and product-side observation. Do not
        # request pixels, accept an unbound observation, or retry a refused action.
        if self.draft_pilot:
            allowed = (('select_input_text', {'key': {'chord': ['Ctrl', 'a']}}),
                       ('replace_with_literal', {'text': DRAFT_LITERAL}))
            require(len(log) < len(allowed) and allowed[len(log)] == (receipt, action)
                    and (not log or log[-1]['reply_accepted'] is True), 'unexpected_draft_action')
        before = self.assert_exact(title)
        if self.draft_pilot:
            require(before['value'] == 'default' and before['focus'] == 'field'
                    and before['all_selected'] == (receipt == 'replace_with_literal'),
                    'unexpected_draft_field_before_action')
        meta, packet = mcp.tool('desktop_observe', {'include_image': False})
        require(not any(item.get('type') == 'image' for item in packet.get('content', [])), 'unexpected_image')
        if self.draft_pilot:
            require(packet.get('isError') is False and packet.get('structuredContent') == meta,
                    'draft_needs_structured_owned_observation')
        window = (meta.get('semantic') or {}).get('window') or {}
        ident = window.get('id')
        require(isinstance(ident, str) and re.fullmatch(r'0x[0-9a-fA-F]+', ident) is not None
                and int(ident, 16) == self.hwnd and window.get('process_id') == self.proc.pid,
                browser_reason(self.browser, 'product_observer_not_bound_to_edge', 'product_observer_not_bound_to_opera_gx'))
        self.assert_exact(title)
        if self.draft_pilot:
            # Record the attempt before dispatch; even an ambiguous reply cannot
            # cause a retry. The native CUA fallback is click-query-only, and
            # neither of the two allowed primitive actions is a click.
            entry = {'action': receipt, 'owned_observer': True, 'reply_accepted': False}
            log.append(entry)
            result, packet = mcp.tool('desktop_act', {'action': action, 'return_observation': False}, allow_refusal=True)
            accepted = draft_action_accepted(result, packet)
            entry.update(reply_accepted=accepted, product_execution=result['status'] if accepted else 'refused')
            require(accepted, 'rustdive_action_refused')
            return
        result, packet = mcp.tool('desktop_act', {'action': action, 'return_observation': False}, allow_refusal=True)
        state = str(result.get('state', '')).lower()
        accepted = not packet.get('isError') and state not in ('refused', 'blocked', 'failed', 'error')
        if self.browser == 'opera-gx':
            accepted = accepted and packet.get('isError') is False and result.get('status') in (
                'executed', 'verified', 'applied_unverified')
        log.append({'action': receipt, 'owned_observer': True, 'reply_accepted': accepted})
        require(accepted, 'rustdive_action_refused')


def exe_digest(exe):
    with exe.open('rb') as binary:
        return hashlib.file_digest(binary, 'sha256').hexdigest()


def run(args, root, execution, observations, servers):
    draft_pilot = args.draft_pilot
    exe = args.exe
    if not args.witness_only:
        require(exe is not None and exe.is_absolute() and exe.is_file(), 'absolute_existing_exe_required')
        if draft_pilot:
            exe = exe.resolve(strict=True)
            execution['exe_sha256'] = exe_digest(exe)
            with tempfile.TemporaryDirectory(dir=root, prefix='draft-capability-') as folder:
                probe = Path(folder)
                require_draft_support(exe, probe, SHARED['safe_env'](probe))
    preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
    execution['preflight'] = preflight
    require(preflight['windows_build'] == execution['host']['windows_build'] and preflight['process_session'] not in (None, 0)
            and preflight['process_session'] == preflight['console_session'] and preflight['input_desktop_readable']
            and preflight['thread_matches_input_desktop_name'], 'not_expected_console_input_desktop')
    execution['windows_build'] = preflight['windows_build']
    corpus = json.loads((HERE / 'rustdive_desktop_cases.json').read_text(encoding='utf-8'))['cases']
    matches = [(row['task_key'], row['route'], row['app']) for row in corpus if row['id'] == 'RD-089']
    require(matches == [('browser-local-form-reset', 'native', 'Microsoft Edge')], 'unexpected_corpus_case')
    work = (root / 'work').resolve()
    work.mkdir()
    env = SHARED['safe_env'](work)
    system = Path(env['SystemRoot']) / 'System32'
    PILOT_BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'preexisting_browser_or_dive_process')
    executable, version = PILOT_BROWSER['resolve_browser'](args.browser, os.environ)
    execution['app_version'] = edge_file_version(executable) if args.browser == 'edge' else version
    token = ('RDDRAFT-' if draft_pilot else 'RD089-') + secrets.token_hex(12)
    if args.browser == 'edge':
        page = work / (token + '.html')
        page.write_text(form_html(token, draft_pilot=draft_pilot), encoding='utf-8')
        initial = page.as_uri()
        fixture = None
    else:
        fixture = servers.enter_context(LoopbackForm(token, draft_pilot=draft_pilot))
        initial = fixture.url(1)
    config = work / 'pilot.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    profile = work / (args.browser + '-profile')
    cmd = PILOT_BROWSER['browser_command'](args.browser, executable, profile, initial)
    if draft_pilot and args.browser == 'edge':
        cmd[-2:-2] = ['--disable-quic', '--disable-signin']
    proc = subprocess.Popen(cmd, executable=str(executable), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def ready():
        profile_ready = PILOT_BROWSER['owned_profile_ready'](proc, executable, profile, args.browser)
        fixture_ready = fixture is None or fixture.snapshot()[1] == [1]
        if draft_pilot:
            # Record failed prerequisites separately without logging the title,
            # candidate text, executable path, or disposable profile contents.
            execution['page_diagnostics'].update(owned_disposable_profile_ready=profile_ready,
                                                 only_run_page_seen=fixture_ready)
        return profile_ready and fixture_ready

    binding = Binding(proc, token, execution['page_diagnostics'], args.browser, ready)
    error = None
    try:
        title, state = binding.wait('default', 'field', 0, selected=False if draft_pilot else None,
                                    timeout=28 if draft_pilot else 12)
        if args.browser == 'opera-gx':
            execution.update({'browser_pid': proc.pid, 'owned_hwnd': binding.hwnd, 'transport': 'loopback'})
        observations.append({'stage': 'initial_value', **state})
        if args.witness_only:
            return
        if draft_pilot:
            execution['page_diagnostics']['phase'] = 'validate_draft_cli'
            require(exe_digest(exe) == execution['exe_sha256'], 'draft_exe_changed_after_probe')
            # The CLI cannot stage text. Confirm all four real CLI contracts and
            # the same unchanged browser field before starting the native owner.
            literal = validate_literal_draft(exe, work)
            require(literal == DRAFT_LITERAL, 'unreviewed_draft')
            require(exe_digest(exe) == execution['exe_sha256'], 'draft_exe_changed_after_preview')
            binding.assert_exact(title)
            execution['draft_checks'] = {
                'source': 'owned CPython stderr', 'composer': 'deterministic loopback',
                'same_context_at_peer': True, 'requires_json_before_http': True,
                'multiline_refused_for_staging': True, 'ordinary_preview_preserved': True,
                'literal_matched_expected': True, 'browser_unchanged_before_staging': True,
            }
            execution['page_diagnostics']['phase'] = 'initialize_mcp'
        else:
            literal = 'updated'
        helpers = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))
        with ExitStack() as children:
            client = helpers['Mcp'](children, [str(exe), 'mcp', '--headless', '--standalone',
                                    '--config', str(config), '--log', 'warn'], env)
            log = execution['actions']
            steps = (
                ({'key': {'chord': ['Ctrl', 'a']}}, 'select_input_text', 'default', 'field', 0, True),
                ({'text': literal}, 'replace_with_literal', 'edited', 'field', 0, False),
            )
            if not draft_pilot:
                steps += (
                    ({'key': {'chord': ['Tab']}}, 'focus_reset', 'edited', 'reset', 0, False),
                    ({'key': {'chord': ['Space']}}, 'activate_native_reset', 'default', 'reset', 1, False),
                )
            for action, operation, value, focus, count, selected in steps:
                if draft_pilot:
                    execution['page_diagnostics']['phase'] = 'dispatch_' + operation
                binding.act(client, title, action, operation, log)
                if draft_pilot:
                    execution['page_diagnostics']['phase'] = 'verify_' + operation
                title, state = binding.wait(value, focus, count, selected)
                observations.append({'stage': operation, **state})
            if not draft_pilot:
                # Keep the existing reset-pilot retention check unchanged.
                for _ in range(4):
                    time.sleep(.08)
                    binding.assert_exact(title)
        if draft_pilot:
            # Recheck the latched page receipt after Owner shutdown. No further
            # input is issued, even if the exact receipt goes away.
            binding.assert_exact(title)
            for _ in range(4):
                time.sleep(.08)
                binding.assert_exact(title)
    except BaseException as exc:
        error = exc
        raise
    finally:
        if fixture is not None:
            execution['page_diagnostics']['loopback_pages_served'] = fixture.snapshot()[1]
        cleaned = False
        if args.browser == 'opera-gx':
            PILOT_BROWSER['request_owned_close'](proc, binding.hwnd)
            if proc.poll() == 0:
                PILOT_BROWSER['ensure_no_existing_processes'](system, env, args.browser, 'browser_child_did_not_close')
                cleaned = True
        if proc.poll() is None:
            result = subprocess.run([str(system / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode == 0:
                proc.wait(timeout=10)
                cleaned = True
        execution['owned_tree_cleanup_confirmed'] = cleaned
        if cleaned:
            try:
                PILOT_BROWSER['remove_owned_work'](root, execution.setdefault('cleanup', {}))
            except Refusal:
                if error is None:
                    raise
        elif error is None:
            raise Refusal('owned_tree_cleanup_unconfirmed')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--witness-only', action='store_true')
    parser.add_argument('--draft-pilot', action='store_true',
                        help='witness a fixed draft staged in the owned browser field without Enter or submission')
    parser.add_argument('--runner', choices=('windows-2022', 'windows-11-arm'), default='windows-2022')
    PILOT_BROWSER['add_browser_argument'](parser)
    return parser.parse_args(argv)


def form_case_fields(args):
    case = PILOT_BROWSER['case_fields'](args.browser, 'RD-089')
    if args.draft_pilot:
        case.update(case='draft-staging-preview', browser=args.browser, canonical_case=False)
    return case


def main():
    args = parse_args()
    case = form_case_fields(args)
    scope = ('initial-form-only' if args.witness_only else 'form-reset-pilot')
    if args.draft_pilot:
        scope = 'draft-staging-witness-only' if args.witness_only else 'draft-staging-pilot'
    exec_row = {**case, 'kind': 'Execution', 'pilot': True, 'route': 'native',
                'scope': scope,
                'status': 'failed', 'started_at': datetime.now(timezone.utc).isoformat(),
                'actions': [], 'page_diagnostics': {}}
    observations = []
    root = None
    try:
        # Fail before any local launch or file creation on an ordinary workstation.
        require(sys.platform == 'win32' and os.name == 'nt', 'windows_required')
        exec_row['host'] = qualify_runner(args.runner, os.environ, sys.getwindowsversion(), platform.machine())
        head = os.environ.get('GITHUB_SHA', '')
        require(re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'exact_source_head_required')
        exec_row['head'] = head
        runner_temp = os.environ.get('RUNNER_TEMP')
        require(runner_temp and args.scratch.is_absolute() and args.scratch.is_dir()
                and args.scratch.resolve(strict=True) == Path(runner_temp).resolve(strict=True),
                'existing_absolute_runner_temp_required')
        name = 'draft' if args.draft_pilot else 'rd089'
        root = Path(tempfile.mkdtemp(prefix=f'rustdive-{args.browser}-{name}-', dir=args.scratch))
        with ExitStack() as servers:
            run(args, root, exec_row, observations, servers)
        exec_row['status'] = 'witness_passed' if args.witness_only else 'passed'
    except Refusal as exc:
        exec_row['reason'] = str(exc)
    except (OSError, ValueError, TypeError, Empty, subprocess.SubprocessError, RuntimeError) as exc:
        exec_row['reason'] = 'pilot_exception:' + type(exc).__name__
    exec_row['finished_at'] = datetime.now(timezone.utc).isoformat()
    witness = {**case, 'kind': 'Witness', 'pilot': True, 'scope': exec_row['scope'],
               'status': exec_row['status'], 'observations': observations}
    if root is not None:
        SHARED['write_record'](root / 'execution.json', exec_row)
        SHARED['write_record'](root / 'witness.json', witness)
    print(json.dumps({'execution': exec_row, 'witness': witness}, sort_keys=True), flush=True)
    return int(exec_row['status'] not in ('passed', 'witness_passed'))


if __name__ == '__main__':
    sys.exit(main())
