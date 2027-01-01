"""Opt-in Windows proof: RustDive switches between two owned native windows.

Use an idle interactive desktop. If requested, click only the window marked
SOURCE A when prompted; do not use other input until the run finishes. The
report contains only redacted verdicts, observation IDs and marker counts.
"""

import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time

TOOLS = Path(__file__).resolve().parent
CONFIG = '''version=2
[routing]
brain="disabled"
speech="disabled"
decide="local"
motor="direct"
verify="os"
[voice_output]
enabled=false
[logging]
max_file_bytes=0
'''
VK_F6 = 0x75
WM_KEYDOWN = 0x0100
QUIET_SECONDS = 0.35
EXIT_CODES = {'pass': 0, 'fail': 1, 'setup_blocked': 2}


class ProofError(Exception):
    def __init__(self, reason, *, blocked=False):
        super().__init__(reason)
        self.reason, self.blocked = reason, blocked


def require(condition, reason, *, blocked=False):
    if not condition:
        raise ProofError(reason, blocked=blocked)


def positive_int(value):
    return type(value) is int and value > 0


def hwnd_value(value):
    if isinstance(value, str) and re.fullmatch(r'0[xX][0-9a-fA-F]{1,16}', value):
        return int(value, 16)
    return None


@dataclass(frozen=True)
class OwnedWindow:
    role: str
    nonce: str
    title: str
    pid: int
    hwnd: int

    def matches_packet(self, packet, event):
        return isinstance(packet, dict) and all((
            packet.get('event') == event, packet.get('role') == self.role,
            packet.get('nonce') == self.nonce, packet.get('title') == self.title,
            positive_int(packet.get('pid')) and packet['pid'] == self.pid,
            positive_int(packet.get('hwnd')) and packet['hwnd'] == self.hwnd,
        ))


def fixture_title(role, nonce):
    label = 'SOURCE A (click only if prompted)' if role == 'A' else 'TARGET B (do not click)'
    return f'RustDive focus proof {nonce} - {label}'


def fixture_class(nonce):
    # Tier-1 exact class match for both disposable windows, never a generic title.
    return f'RustDiveOwnedFocus_{nonce}'


def window_from_ready(packet, role, nonce, pid):
    hwnd = packet.get('hwnd') if isinstance(packet, dict) else None
    window = OwnedWindow(role, nonce, fixture_title(role, nonce), pid, hwnd)
    require(window.matches_packet(packet, 'ready'), 'fixture_identity_mismatch', blocked=True)
    return window


def observation_envelope(meta, packet, window, *, after=0):
    observed = meta.get('active_window')
    obs_id = meta.get('observation_id')
    envelope = meta.get('envelope')
    require(not packet.get('isError') and isinstance(observed, dict)
            and hwnd_value(observed.get('id')) == window.hwnd
            and observed.get('title') == window.title, 'observer_wrong_window')
    require(positive_int(obs_id) and obs_id > after and isinstance(envelope, dict)
            and type(envelope.get('observation_id')) is int
            and envelope['observation_id'] == obs_id, 'stale_or_unbound_observation')
    return envelope


def ambiguity_refused(meta, packet, a, b):
    if packet.get('isError') is not True or set(meta) != {'status', 'reason'} or meta['status'] != 'failed':
        return False
    candidate = r'"([^"\r\n]+)" \(id: (0[xX][0-9a-fA-F]{1,16})\)'
    pattern = (re.escape(f'Ambiguous focus_window target "{fixture_class(a.nonce)}"; matching windows: ')
               + candidate + ', ' + candidate
               + re.escape('. Pass a more exact window title or window ID.'))
    reason = meta['reason']
    matched = re.fullmatch(pattern, reason) if isinstance(reason, str) else None
    return matched is not None and {
        (matched[1], hwnd_value(matched[2])), (matched[3], hwnd_value(matched[4]))
    } == {(a.title, a.hwnd), (b.title, b.hwnd)}


def marker_reply_evidence(meta, packet):
    status = meta.get('status')
    if status not in ('executed', 'applied_unverified', 'verified', 'failed', 'nack', 'planned', 'reviewing'):
        status = 'unrecognized'
    timing = meta.get('timings')
    elapsed = timing.get('execution_ms') if isinstance(timing, dict) else None
    verdict = meta.get('verdict')
    error, retryable = packet.get('isError'), meta.get('retryable')
    evidence = {
        'status': status,
        'is_error': error if type(error) is bool else None,
        'has_execution_timing': type(elapsed) is int and elapsed >= 0,
        'retryable': retryable if type(retryable) is bool else None,
        'verdict': next((word for word in ('confirmed', 'contradicted', 'uncertain')
                         if isinstance(verdict, dict) and set(verdict) == {word}), None),
    }
    if meta.get('reason') == 'No confirmed target change':
        evidence['reason'] = 'no_confirmed_target_change'
    return evidence


def marker_receipt_valid(meta, packet):
    """Validate dispatch only; the receiving window must still prove delivery."""
    reply = marker_reply_evidence(meta, packet)
    if (reply['is_error'] is not False or not reply['has_execution_timing']
            or any(key in meta for key in ('verdict', 'observation_error', 'executed'))):
        return False
    if reply['status'] == 'executed':
        return 'retryable' not in meta and 'reason' not in meta
    # The Owner may settle a successful inert key as unverified because there
    # was no visible progress. Don't accept interrupted or uncertain delivery.
    return (reply['status'] == 'applied_unverified' and reply['retryable'] is False
            and reply.get('reason') == 'no_confirmed_target_change')


def snapshot_fields(packet, window, sample):
    require(window.matches_packet(packet, 'snapshot') and type(packet.get('sample')) is int
            and packet['sample'] == sample, 'snapshot_identity_mismatch')
    for field in ('activations', 'marker_downs'):
        require(type(packet.get(field)) is int and 0 <= packet[field] <= 2, 'invalid_fixture_count')
    return packet


def validate_marker_receipts(a, b, a_packet, b_packet, sample, sent_ns, received_ns):
    a_packet = snapshot_fields(a_packet, a, sample)
    b_packet = snapshot_fields(b_packet, b, sample)
    require(a.role == 'A' and b.role == 'B' and a.nonce == b.nonce
            and a.pid != b.pid and a.hwnd != b.hwnd, 'fixture_pair_not_distinct')
    require(a_packet['marker_downs'] == 0 and a_packet.get('first_marker') is None,
            'source_received_marker')
    require(b_packet['marker_downs'] == 1, 'target_marker_count_mismatch')
    event = b_packet.get('first_marker')
    require(b.matches_packet(event, 'marker') and event.get('message') == WM_KEYDOWN
            and event.get('vk') == VK_F6 and event.get('foreground') is True,
            'target_marker_identity_mismatch')
    require(type(event.get('lparam')) is int and event['lparam'] & 0xC000FFFF == 1,
            'target_marker_is_repeat')
    at_ns = event.get('at_ns')
    require(positive_int(at_ns) and sent_ns <= at_ns <= received_ns, 'target_marker_outside_dispatch')


def api(lib, name, result, args=()):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class Native:
    def __init__(self):
        self.u = u = C.WinDLL('user32', use_last_error=True)
        self.foreground = api(u, 'GetForegroundWindow', W.HWND)
        self.window_pid = api(u, 'GetWindowThreadProcessId', W.DWORD, (W.HWND, C.POINTER(W.DWORD)))
        self.window_title = api(u, 'GetWindowTextW', C.c_int, (W.HWND, W.LPWSTR, C.c_int))
        self.window_class = api(u, 'GetClassNameW', C.c_int, (W.HWND, W.LPWSTR, C.c_int))
        self.visible = api(u, 'IsWindowVisible', W.BOOL, (W.HWND,))
        self.iconic = api(u, 'IsIconic', W.BOOL, (W.HWND,))
        self.ancestor = api(u, 'GetAncestor', W.HWND, (W.HWND, W.UINT))
        self.key_state = api(u, 'GetAsyncKeyState', C.c_short, (C.c_int,))

    def exact(self, window):
        pid, title, cls = W.DWORD(), C.create_unicode_buffer(128), C.create_unicode_buffer(96)
        hwnd = window.hwnd
        return (self.ancestor(hwnd, 2) == hwnd and bool(self.visible(hwnd)) and not self.iconic(hwnd)
                and bool(self.window_pid(hwnd, C.byref(pid))) and pid.value == window.pid
                and self.window_title(hwnd, title, len(title)) == len(window.title)
                and title.value == window.title
                and bool(self.window_class(hwnd, cls, len(cls))) and cls.value == fixture_class(window.nonce))

    def is_foreground(self, window):
        return self.foreground() == window.hwnd and self.exact(window) and self.foreground() == window.hwnd


def fixture(role, nonce):
    """Only this process owns its WndProc. Commands arrive over inherited stdin."""
    native = Native()
    u = native.u
    k = C.WinDLL('kernel32', use_last_error=True)
    lresult = C.c_ssize_t
    wndproc = C.WINFUNCTYPE(lresult, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    class WndClass(C.Structure):
        _fields_ = [('style', W.UINT), ('proc', wndproc), ('cls_extra', C.c_int),
                    ('wnd_extra', C.c_int), ('instance', W.HINSTANCE), ('icon', W.HICON),
                    ('cursor', W.HANDLE), ('background', W.HANDLE), ('menu', W.LPCWSTR),
                    ('name', W.LPCWSTR)]

    default = api(u, 'DefWindowProcW', lresult, (W.HWND, W.UINT, W.WPARAM, W.LPARAM))
    register = api(u, 'RegisterClassW', W.ATOM, (C.POINTER(WndClass),))
    create = api(u, 'CreateWindowExW', W.HWND,
                 (W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int,
                  C.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID))
    show_noactivate = api(u, 'SetWindowPos', W.BOOL,
                          (W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT))
    destroy = api(u, 'DestroyWindow', W.BOOL, (W.HWND,))
    quit_loop = api(u, 'PostQuitMessage', None, (C.c_int,))
    peek = api(u, 'PeekMessageW', W.BOOL, (C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT))
    dispatch = api(u, 'DispatchMessageW', lresult, (C.POINTER(W.MSG),))
    title, cls = fixture_title(role, nonce), fixture_class(nonce)
    pid = os.getpid()
    activates = downs = 0
    activation_ns = first_marker = None

    def event(kind, hwnd, **fields):
        return dict(event=kind, role=role, nonce=nonce, title=title, pid=pid, hwnd=hwnd, **fields)

    def emit(kind, **fields):
        print(json.dumps(event(kind, hwnd, **fields)), flush=True)

    @wndproc
    def procedure(handle, msg, wp, lp):
        nonlocal activates, activation_ns, downs, first_marker
        if msg == 0x0006 and wp & 0xFFFF:  # WM_ACTIVATE, not WA_INACTIVE
            if activates == 0:
                activation_ns = time.perf_counter_ns()
            activates = min(2, activates + 1)
        if role == 'B' and msg == 0x0021:  # WM_MOUSEACTIVATE -> MA_NOACTIVATEANDEAT
            return 4
        if msg in (WM_KEYDOWN, 0x0104) and wp == VK_F6:  # Also count anomalous WM_SYSKEYDOWN.
            downs = min(2, downs + 1)
            if downs == 1:
                first_marker = event('marker', handle, message=msg, vk=wp, lparam=lp,
                                     at_ns=time.perf_counter_ns(), foreground=native.foreground() == handle)
            return 0
        if msg == 0x0002:  # WM_DESTROY
            quit_loop(0)
            return 0
        return default(handle, msg, wp, lp)

    instance = api(k, 'GetModuleHandleW', W.HMODULE, (W.LPCWSTR,))(None)
    cursor = api(u, 'LoadCursorW', W.HANDLE, (W.HINSTANCE, W.LPVOID))(None, 32512)  # IDC_ARROW
    wc = WndClass(0, procedure, 0, 0, instance, None, cursor, 6, None, cls)
    require(register(C.byref(wc)), 'fixture_class_registration_failed')
    # B is a normal programmatically activatable top-level window, but does not
    # appear in Alt+Tab (WS_EX_TOOLWINDOW) or activate on mouse click.
    hwnd = create(0 if role == 'A' else 0x80, cls, title, 0x00CF0000,
                  60 if role == 'A' else 150, 80 if role == 'A' else 310,
                  560, 150, None, None, instance, None)
    require(hwnd, 'fixture_create_failed')
    commands = queue.Queue(maxsize=4)

    def read_commands():
        with sys.stdin.buffer as stream:
            while line := stream.readline(1025):
                try:
                    request = json.loads(line) if len(line) <= 1024 else None
                except ValueError:
                    request = None
                commands.put(request)
                if request is None:
                    return
        commands.put(None)

    try:
        # HWND_TOP keeps the manual source visible; SWP_NOACTIVATE is retained
        # for both windows (also SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE).
        require(show_noactivate(hwnd, None, 0, 0, 0, 0, 0x53), 'fixture_show_failed')
        if role == 'A':
            api(u, 'SetForegroundWindow', W.BOOL, (W.HWND,))(hwnd)  # one ordinary request
        emit('ready')
        threading.Thread(target=read_commands, daemon=True).start()
        message = W.MSG()
        deadline = time.monotonic() + 240  # own lifetime bounded even if controller disappears
        granted = False
        while time.monotonic() < deadline:
            for _ in range(64):
                if not peek(C.byref(message), None, 0, 0, 1):  # PM_REMOVE
                    break
                if message.message == 0x0012:  # WM_QUIT
                    return 0
                dispatch(C.byref(message))
            else:
                # Do not issue a witness sample with a backlogged message pump.
                continue
            try:
                request = commands.get(timeout=.01)
            except queue.Empty:
                continue
            if request is None:
                return 0
            require(isinstance(request, dict) and request.get('nonce') == nonce, 'fixture_command_invalid')
            if request.get('command') == 'snapshot':
                emit('snapshot', sample=request['sample'], activations=activates,
                     activation_ns=activation_ns, marker_downs=downs, first_marker=first_marker)
            elif request.get('command') == 'grant' and role == 'A' and not granted:
                child_pid = request.get('pid')
                require(positive_int(child_pid) and child_pid < 0xFFFFFFFF and child_pid != pid,
                        'fixture_grant_pid_invalid')
                # Only A's GUI thread, only while A is foreground, only once.
                granted = True
                allow = api(u, 'AllowSetForegroundWindow', W.BOOL, (W.DWORD,))
                accepted = native.foreground() == hwnd and bool(allow(child_pid))
                emit('grant', child_pid=child_pid, accepted=accepted)
            else:
                raise ProofError('fixture_command_refused')
        return 1
    finally:
        if native.ancestor(hwnd, 2) == hwnd:
            destroy(hwnd)


def child_classes():
    # Resolve the exact sibling under `python -I`, without adding cwd or tools to sys.path.
    spec = spec_from_file_location('_focus_proof_smoke', TOOLS / 'rustdive_windows_smoke.py')
    smoke = module_from_spec(spec)
    spec.loader.exec_module(smoke)

    class BoundedPipes:
        # Reuse the stdio MCP protocol, but never retain stderr and cap frames.
        def read_out(self):
            try:
                for _ in range(64):
                    line = self.proc.stdout.readline(262145)
                    if not line or len(line) > 262144 or not line.endswith(b'\n'):
                        break
                    self.out.put(line)
            except (OSError, ValueError):
                pass
            finally:
                self.out.put(None)

        def read_err(self):
            try:
                while self.proc.stderr.read(4096):
                    pass
            except (OSError, ValueError):
                pass

        def close(self):
            if self.proc.stdout.closed:
                return
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.terminate()  # Popen's exact process handle, never a name or PID search
                    self.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                raise ProofError('child_cleanup_failed') from None
            self.proc.stdout.close()
            self.proc.stderr.close()

    class Fixture(BoundedPipes, smoke.Child):
        def command(self, window, command, **fields):
            data = json.dumps(dict(nonce=window.nonce, command=command, **fields)).encode('ascii')
            self.proc.stdin.write(data + b'\n')
            self.proc.stdin.flush()
            return self.receive(2)

    class Mcp(BoundedPipes, smoke.Mcp):
        pass

    return Fixture, Mcp


def focus_args(target, envelope):
    return {'envelope': envelope, 'update': {'semantic_action': {
        'intent': 'focus_window', 'target': target,
        'expected_effect': 'The specified disposable window becomes foreground.',
    }}}


def observe(client, window, after=0):
    # The MCP image observation advances action authority; semantic-only does
    # not. Keep the small JPEG in RAM only and discard it immediately.
    meta, packet = client.tool('desktop_observe', {'max_size': [320, 180]})
    return observation_envelope(meta, packet, window, after=after)


def drive(args, root, report, children):
    native = Native()
    Fixture, Mcp = child_classes()
    env = {k: v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT', 'WINDIR'}}
    env.update({key: str(root) for key in ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP')})
    config = root / 'proof.toml'
    config.write_text(CONFIG, encoding='ascii')
    nonce = secrets.token_hex(16)
    fixtures, windows = {}, {}
    for role in ('B', 'A'):
        report['stage'] = f'fixture_{role.lower()}'
        child = Fixture(children, [sys.executable, '-I', '-B', str(TOOLS / Path(__file__).name),
                                   '--fixture', role, nonce], env)
        window = window_from_ready(child.receive(5), role, nonce, child.proc.pid)
        require(native.exact(window), 'fixture_not_exact_visible_top_level', blocked=True)
        if role == 'B':
            require(native.foreground() != window.hwnd, 'target_started_foreground', blocked=True)
        fixtures[role], windows[role] = child, window
    a, b = windows['A'], windows['B']
    require(a.pid != b.pid and a.hwnd != b.hwnd, 'fixture_pair_not_distinct', blocked=True)
    checks = report['checks']
    checks['distinct_owned_windows'] = True

    def owned_foreground(window):
        return fixtures[window.role].proc.poll() is None and native.is_foreground(window)

    def pair(sample):
        return tuple(snapshot_fields(fixtures[w.role].command(w, 'snapshot', sample=sample), w, sample)
                     for w in (a, b))

    def clean_baseline(sample):
        source, target = pair(sample)
        require(target['activations'] == 0 and source['marker_downs'] == target['marker_downs'] == 0,
                'unexpected_fixture_activity_before_dispatch')

    report['stage'] = 'source_foreground'
    normal_deadline = time.monotonic() + 2
    while not owned_foreground(a) and time.monotonic() < normal_deadline:
        require(fixtures['A'].proc.poll() is None, 'source_fixture_exited', blocked=True)
        require(native.foreground() != b.hwnd, 'target_activated_externally', blocked=True)
        time.sleep(.025)
    checks['source_activated_normally'] = owned_foreground(a)
    if not owned_foreground(a) and args.wait_for_source:
        print('Click only the disposable SOURCE A window once; then leave input idle.', file=sys.stderr, flush=True)
        deadline = time.monotonic() + args.wait_for_source
        while not owned_foreground(a) and time.monotonic() < deadline:
            require(fixtures['A'].proc.poll() is None, 'source_fixture_exited', blocked=True)
            require(native.foreground() != b.hwnd, 'target_activated_externally', blocked=True)
            time.sleep(.025)
    require(owned_foreground(a), 'source_not_foreground', blocked=True)
    checks['source_setup_foreground'] = True
    clean_baseline(1)

    report['stage'] = 'mcp_startup'
    client = Mcp(children, [str(args.exe), 'mcp', '--headless', '--standalone',
                            '--config', str(config), '--log', 'warn'], env)
    require(owned_foreground(a), 'source_lost_before_observation', blocked=True)
    report['stage'] = 'source_observe'
    source_view = observe(client, a)
    checks['source_observation_id'] = source_view['observation_id']

    report['stage'] = 'ambiguity'
    require(owned_foreground(a) and native.exact(b), 'ambiguity_precondition_lost', blocked=True)
    meta, packet = client.tool('desktop_act', focus_args(fixture_class(nonce), source_view), allow_refusal=True)
    require(owned_foreground(a), 'ambiguity_changed_foreground')
    require(ambiguity_refused(meta, packet, a, b), 'missing_exact_ambiguity_refusal')
    clean_baseline(2)
    checks['ambiguous_target_refused'] = True

    report['stage'] = 'source_refresh'
    require(owned_foreground(a) and native.exact(b), 'source_or_target_precondition_lost', blocked=True)
    source_view = observe(client, a, after=source_view['observation_id'])
    checks['source_observation_id'] = source_view['observation_id']

    report['stage'] = 'foreground_grant'
    require(owned_foreground(a) and client.proc.poll() is None, 'grant_precondition_lost', blocked=True)
    grant = fixtures['A'].command(a, 'grant', pid=client.proc.pid)
    require(a.matches_packet(grant, 'grant') and grant.get('child_pid') == client.proc.pid,
            'grant_identity_mismatch')
    require(grant.get('accepted') is True, 'foreground_grant_refused', blocked=True)
    checks['exact_child_grant'] = True

    report['stage'] = 'rustdive_focus'
    focus = focus_args(hex(b.hwnd), source_view)
    require(fixtures['B'].proc.poll() is None and native.exact(b) and owned_foreground(a),
            'foreground_precondition_lost', blocked=True)
    focus_ns = time.perf_counter_ns()
    checks['source_foreground_before_focus'] = True
    try:
        meta, packet = client.tool('desktop_act', focus, allow_refusal=True)
    finally:
        focus_reply_ns = time.perf_counter_ns()
        checks['target_foreground_after_focus'] = owned_foreground(b)
    require(checks['target_foreground_after_focus'], 'target_not_foreground_after_focus')
    verdict = meta.get('verdict')
    require(packet.get('isError') is False and meta.get('status') == 'verified'
            and isinstance(verdict, dict) and set(verdict) == {'confirmed'}, 'rustdive_focus_not_verified')
    checks['rustdive_focus_confirmed'] = True
    source, target = pair(3)
    at_ns = target.get('activation_ns')
    require(target['activations'] == 1 and positive_int(at_ns) and focus_ns <= at_ns <= focus_reply_ns,
            'target_activation_outside_dispatch')
    require(source['marker_downs'] == target['marker_downs'] == 0, 'marker_seen_before_key')
    checks['target_activation_in_focus_call'] = True

    report['stage'] = 'target_observe'
    require(owned_foreground(b), 'target_lost_before_observation')
    target_view = observe(client, b, after=source_view['observation_id'])
    checks['target_observation_id'] = target_view['observation_id']

    report['stage'] = 'rustdive_marker'
    args_key = {'envelope': target_view, 'action': {'key': {'chord': ['F6']}}}
    require(not any(native.key_state(vk) & 0x8000 for vk in (VK_F6, 0x10, 0x11, 0x12, 0x5B, 0x5C)),
            'marker_or_modifier_already_held')
    require(owned_foreground(b), 'target_lost_before_key')
    checks['target_foreground_before_key'] = True
    sent_ns = time.perf_counter_ns()
    try:
        meta, packet = client.tool('desktop_act', args_key, allow_refusal=True)
        checks['rustdive_marker_reply'] = marker_reply_evidence(meta, packet)
        checks['rustdive_marker_receipt_valid'] = marker_receipt_valid(meta, packet)
    except (OSError, RuntimeError, queue.Empty, ValueError):
        # An absent/failed acknowledgement is not proof that no key was sent.
        checks['rustdive_marker_reply'] = {'status': 'rpc_unavailable'}
        checks['rustdive_marker_receipt_valid'] = False
    client.close()  # settle the sender before the bounded no-duplicates window

    report['stage'] = 'marker_witness'
    time.sleep(QUIET_SECONDS)
    source, target = pair(4)
    checks['source_marker_downs'] = source['marker_downs']
    checks['target_marker_downs'] = target['marker_downs']
    validate_marker_receipts(a, b, source, target, 4, sent_ns, time.perf_counter_ns())
    require(target['activations'] == 1 and owned_foreground(b), 'target_foreground_not_retained')
    checks['exact_target_marker_witnessed'] = True
    require(checks['rustdive_marker_receipt_valid'], 'rustdive_marker_receipt_unconfirmed')
    require(client.proc.returncode == 0, 'mcp_shutdown_not_clean')


def preflight(args, report):
    require(os.name == 'nt', 'windows_required', blocked=True)
    version = sys.getwindowsversion()
    report['windows_build'] = version.build
    report['windows_product_type'] = version.product_type
    require(args.exe.is_absolute() and args.exe.suffix.lower() == '.exe' and args.exe.is_file(),
            'absolute_executable_required', blocked=True)
    require(args.scratch.is_absolute() and args.scratch.is_dir(), 'absolute_existing_scratch_required', blocked=True)
    require(0 <= args.wait_for_source <= 120, 'invalid_source_wait', blocked=True)
    expected = args.expected_sha256
    require(expected is None or re.fullmatch(r'[a-fA-F0-9]{64}', expected), 'invalid_expected_sha256', blocked=True)
    digest = hashlib.sha256()
    with args.exe.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    report['exe_sha256'] = digest.hexdigest()
    require(expected is None or digest.hexdigest() == expected.lower(), 'exe_sha256_mismatch', blocked=True)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 3 and argv[0] == '--fixture' and argv[1] in ('A', 'B') and re.fullmatch(r'[0-9a-f]{32}', argv[2]):
        return fixture(argv[1], argv[2]) if os.name == 'nt' else 2
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--scratch', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--wait-for-source', type=float, default=0,
                        help='Seconds (0-120) to allow one manual click on SOURCE A only, if needed.')
    parser.add_argument('--expected-sha256')
    args = parser.parse_args(argv)
    if not args.report.is_absolute() or args.report.suffix.lower() != '.json':
        parser.error('--report must be a new absolute .json path')
    try:
        output = args.report.open('x', encoding='ascii', newline='\n')
    except OSError:
        parser.error('--report could not be created exclusively; no desktop actions attempted')
    report = {'schema': 'rustdive.owned_window_focus_proof.v2', 'status': 'setup_blocked',
              'stage': 'preflight', 'reason': None, 'checks': {}}
    setup_stages = {'preflight', 'fixture_a', 'fixture_b', 'source_foreground', 'mcp_startup'}
    with output:
        try:
            preflight(args, report)
            with tempfile.TemporaryDirectory(prefix='rustdive-focus-', dir=args.scratch) as folder, ExitStack() as children:
                drive(args, Path(folder), report, children)
                report['stage'] = 'cleanup'
            report.update(status='pass', stage='complete')
        except ProofError as error:
            report.update(status='setup_blocked' if error.blocked else 'fail', reason=error.reason)
        except KeyboardInterrupt:
            report.update(status='fail', reason='interrupted')
        except Exception:
            # Never copy raw MCP text, stderr, window details, exception paths or image data.
            report.update(status='setup_blocked' if report['stage'] in setup_stages else 'fail',
                          reason='stage_did_not_complete')
        json.dump(report, output, sort_keys=True, indent=2)
        output.write('\n')
    return EXIT_CODES[report['status']]


if __name__ == '__main__':
    sys.exit(main())
