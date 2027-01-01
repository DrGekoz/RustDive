"""Opt-in Win32 split-grid proof using the real RustDive owner and composer.

This starts four inert edit controls, NOT Lemonade or real agents. No terminal,
clipboard, Jev request, shell command, or Enter is sent. Never target a live app.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import queue
import re
import secrets
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
from rustdive_agent_panes import Blocked, Cell, GridSnapshot, Rect, StageObservation, same_grid, stage_reviewed
import rustdive_window_focus_proof as focus


def fixture(nonce):
    import win32api as a
    import win32con as k
    import win32gui as g
    import win32event as e

    C.WinDLL('user32').SetThreadDpiAwarenessContext(C.c_void_p(-4))
    title, cls = focus.fixture_title('B', nonce), focus.fixture_class(nonce)
    windows, callbacks = {}, {}
    clicks, chars, key_enters = {}, {}, {}

    def main_proc(hwnd, msg, wp, lp):
        if msg == k.WM_MOUSEACTIVATE and g.GetForegroundWindow() != hwnd:
            return 4  # Prevent a user click from proving the activation step.
        return g.DefWindowProc(hwnd, msg, wp, lp)

    wc = g.WNDCLASS()
    wc.hInstance, wc.lpszClassName, wc.lpfnWndProc = a.GetModuleHandle(None), cls, main_proc
    wc.hbrBackground = 6
    g.RegisterClass(wc)
    root = g.CreateWindowEx(k.WS_EX_TOOLWINDOW, cls, title, k.WS_OVERLAPPEDWINDOW,
                            160, 220, 1050, 668, 0, 0, wc.hInstance, None)

    def packet(event, **fields):
        body = dict(event=event, role='B', nonce=nonce, title=title, pid=os.getpid(), hwnd=root, **fields)
        print(json.dumps(body), flush=True)

    def watch(slot, h, msg, wp, lp):
        if msg == k.WM_LBUTTONDOWN:
            clicks[slot] += 1
        if msg in (k.WM_KEYDOWN, k.WM_CHAR) and wp in (10, 13):
            key_enters[slot] += 1
            return 0
        if msg == k.WM_CHAR:
            chars[slot] += 1
        original, _ = callbacks[slot]
        return g.CallWindowProc(original, h, msg, wp, lp)

    # Create in nonvisual order to exercise ordinal resolution on a real host.
    for slot in (4, 1, 3, 2):
        x, y = 22 + (slot-1)%2*490, 70 + (slot-1)//2*265
        g.CreateWindow('STATIC', f'Agent {slot} (owned test editor)', k.WS_VISIBLE | k.WS_CHILD,
                       x, y-25, 400, 21, root, 800 + slot, wc.hInstance, None)
        edit = g.CreateWindowEx(k.WS_EX_CLIENTEDGE, 'EDIT', '',
                                k.WS_CHILD | k.WS_VISIBLE | k.WS_TABSTOP | k.ES_MULTILINE,
                                x, y, 465, 205, root, 900 + slot, wc.hInstance, None)
        clicks[slot] = chars[slot] = key_enters[slot] = 0
        proc = lambda h, m, w, l, s=slot: watch(s, h, m, w, l)
        previous = g.SetWindowLong(edit, k.GWL_WNDPROC, proc)
        callbacks[slot] = (previous, proc)
        windows[slot] = edit
    g.SetWindowPos(root, 0, 0, 0, 0, 0, k.SWP_NOACTIVATE | k.SWP_NOMOVE | k.SWP_NOSIZE | k.SWP_SHOWWINDOW)
    packet('ready')

    channel = queue.Queue(maxsize=2)
    try:
        wake = e.CreateEvent(None, False, False, None)
    except Exception:
        g.DestroyWindow(root)
        raise
    wake_lock = threading.Lock()
    closed = False

    def enqueue(request):
        channel.put(request)
        # The listener may outlive the UI thread while blocked on stdin or put().
        with wake_lock:
            if not closed:
                e.SetEvent(wake)

    def listen():
        for line in sys.stdin.buffer:
            if len(line) > 1024:
                break
            try:
                request = json.loads(line)
            except ValueError:
                break
            if not isinstance(request, dict) or request.get('nonce') != nonce:
                break
            enqueue(request)
        enqueue(None)
    end = time.monotonic() + 145
    try:
        threading.Thread(target=listen, daemon=True).start()
        while time.monotonic() < end:
            if g.PumpWaitingMessages():
                return 2
            try:
                q = channel.get_nowait()
            except queue.Empty:
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                result = e.MsgWaitForMultipleObjects(
                    (wake,), False, int(remaining * 1000) + 1, e.QS_ALLINPUT)
                if result not in (e.WAIT_OBJECT_0, e.WAIT_OBJECT_0 + 1, e.WAIT_TIMEOUT):
                    return 2
                continue
            if q is None:
                return 0
            kind = q.get('command')
            if kind == 'snapshot':
                packet('snapshot', serial=q.get('serial'), foreground=g.GetForegroundWindow() == root,
                       active=g.GetFocus(), bounds=g.GetWindowRect(root),
                       rows=[{'slot': i, 'hwnd': h, 'value': g.GetWindowText(h),
                              'rect': g.GetWindowRect(h), 'clicks': clicks[i], 'chars': chars[i],
                              'enters': key_enters[i]} for i,h in windows.items()])
            elif kind == 'flip' and g.GetForegroundWindow() == root:
                # An owned negative control: change focused child but not HWND/PID.
                g.SetFocus(windows[2]); packet('flipped', serial=q.get('serial'))
            else:
                return 2
    finally:
        with wake_lock:
            closed = True
            wake.Close()
        g.DestroyWindow(root)
    return 2


def box(rect):
    x, y, r, b = rect
    return Rect(x, y, r-x, b-y)


def accepted(meta, packet):
    # Keep the acknowledgement and effect checks separate.
    if focus.marker_receipt_valid(meta, packet):
        return True
    receipt = focus.marker_reply_evidence(meta, packet)
    return (receipt['status'] == 'verified' and receipt['verdict'] == 'confirmed'
            and receipt['is_error'] is False and receipt['has_execution_timing'])


def client_click_receipt(meta, packet):
    return meta.get('status') == 'executed' and focus.marker_receipt_valid(meta, packet)


def native_click_witness(before, after, hwnd):
    earlier = {r['hwnd']: r for r in before}
    later = {r['hwnd']: r for r in after}
    if not (len(earlier) == len(before) == len(after) == len(later) == 4
            and earlier.keys() == later.keys() and hwnd in earlier):
        return False
    return all(later[h]['clicks'] == row['clicks'] + (h == hwnd)
               and all(later[h][key] == row[key] for key in ('chars', 'enters', 'value'))
               for h, row in earlier.items())


PIXEL_ONLY_OUTCOMES = {
    'Target pixels changed. The requested effect is unverified': 'pixels_changed_effect_unverified',
    'Insufficient local evidence': 'insufficient_local_evidence',
    'No clear target change. The effect may be outside the region': 'no_clear_target_change',
}


def redact_literal_reason(reason):
    if not isinstance(reason, str):
        return 'missing'
    if reason in PIXEL_ONLY_OUTCOMES:
        return PIXEL_ONLY_OUTCOMES[reason]
    for prefix, kind in (('Action executed. Capture failed:', 'post_capture_failed'),
                         ('Action executed. Verification failed:', 'post_verification_failed')):
        if reason.startswith(prefix):
            return kind
    known = ('input_delivery_uncertain', 'stale_target', 'preflight_unavailable', 'protected_entry',
             'input_unavailable', 'stale_context', 'entry_evidence_required', 'boundary_unresolved',
             'observation_expired', 'policy_denied', 'policy_unavailable', 'surface_revoked', 'elevated_target')
    if reason == 'Input delivery uncertain':
        return 'input_delivery_uncertain'
    if reason == 'No confirmed target change':
        return 'no_confirmed_target_change'
    if reason == 'Action executed. No fresh observation available.':
        return 'no_fresh_post_observation'
    return reason if reason in known else 'other'


def literal_observation(before, after, hwnd, text):
    earlier = {r['hwnd']: r for r in before}
    later = {r['hwnd']: r for r in after}
    if not (len(earlier) == len(before) == len(after) == len(later) == 4
            and earlier.keys() == later.keys() and hwnd in earlier):
        return {'identical_child_set': False}
    target = later[hwnd]
    value = target['value']
    state = ('exact' if value == text else 'empty' if not value else
             'prefix' if text.startswith(value) else 'different')
    return {'identical_child_set': True, 'expected_characters': len(text),
            'value_state': state, 'target_character_events': target['chars'] - earlier[hwnd]['chars'],
            'other_panes_unchanged': all(later[h] == earlier[h] for h in earlier if h != hwnd),
            'click_counts_unchanged': all(later[h]['clicks'] == earlier[h]['clicks'] for h in earlier),
            'enter_events': sum(r['enters'] for r in after)}


def owned_literal_receipt(meta, packet, witnessed):
    """Only the disposable receiving controls can replace a pixel-only effect check."""
    if not witnessed or any(k in meta for k in ('observation_error', 'executed')):
        return False
    if accepted(meta, packet):
        return True
    receipt = focus.marker_reply_evidence(meta, packet)
    reason = meta.get('reason')
    # These exact pixel-only outcomes follow a completed dispatch in work.rs.
    # Capture failures, missing replies, partial input and refusals stay fail-closed.
    return (receipt['status'] == 'applied_unverified' and receipt['is_error'] is False
            and receipt['has_execution_timing'] and receipt['retryable'] is False
            and 'verdict' not in meta and isinstance(reason, str) and reason in PIXEL_ONLY_OUTCOMES)


def native_literal_witness(before, after, hwnd, text):
    earlier = {r['hwnd']: r for r in before}
    later = {r['hwnd']: r for r in after}
    if not (len(earlier) == len(before) == len(after) == len(later) == 4
            and earlier.keys() == later.keys() and hwnd in earlier and earlier[hwnd]['value'] == ''):
        return False
    return all(later[h]['value'] == (text if h == hwnd else row['value'])
               and later[h]['chars'] == row['chars'] + (len(text) if h == hwnd else 0)
               and later[h]['clicks'] == row['clicks']
               and later[h]['enters'] == row['enters'] == 0
               for h, row in earlier.items())


class FixtureHost:
    """This adapter accepts only the nonce-bound test HWND/PID it launched."""
    def __init__(self, native, client, child, target, report):
        import win32gui
        import win32process
        self.g, self.win32process = win32gui, win32process
        self.native, self.client, self.child, self.target = native, client, child, target
        self.last_observation = 0
        self.serial, self.rows = 0, []
        self.clicks = self.types = 0
        self.report = report
        self.flip_on_click = False

    def recv(self, kind):
        self.serial += 1
        response = self.child.command(self.target, kind, serial=self.serial)
        focus.require(response.get('serial') == self.serial, 'stale_native_pane_receipt')
        return response

    def inspect(self):
        focus.require(self.child.proc.poll() is None and self.native.is_foreground(self.target),
                      'pane_window_not_exact_foreground')
        raw = self.recv('snapshot')
        focus.require(self.target.matches_packet(raw, 'snapshot') and raw.get('foreground') is True,
                      'wrong_native_pane_receipt')
        rows = raw['rows']
        focus.require({r['slot'] for r in rows} == {1,2,3,4} and len(rows) == 4
                      and len({r['hwnd'] for r in rows}) == 4, 'invalid_native_editor_set')
        for r in rows:
            h = r['hwnd']
            focus.require(self.g.GetClassName(h) == 'Edit' and self.g.GetParent(h) == self.target.hwnd
                          and self.win32process.GetWindowThreadProcessId(h)[1] == self.target.pid
                          and self.g.GetWindowRect(h) == tuple(r['rect']), 'wrong_native_editor_identity')
        self.rows = rows
        epoch = self.target.nonce
        grid = GridSnapshot(('owned-win32', self.target.pid, self.target.hwnd, 1), epoch,
                            box(raw['bounds']), tuple(Cell(str(r['hwnd']), box(r['rect']), True) for r in rows))
        active = next((r for r in rows if r['hwnd'] == raw['active']), None)
        return StageObservation(grid, self.native.is_foreground(self.target), str(active['hwnd']) if active else None,
                                active is not None, active['value'] if active else None, sum(r['enters'] for r in rows))

    def action_observation(self):
        meta, packet = self.client.tool('desktop_observe', {'max_size': [320, 180]})
        envelope = focus.observation_envelope(meta, packet, self.target, after=self.last_observation)
        self.last_observation = envelope['observation_id']
        return envelope, meta['bounds']

    def click(self, expected, cell):
        self.report['stage'] = 'native_click'
        envelope, bounds = self.action_observation()
        actual = self.inspect()
        x, y = cell.rect.center()
        focus.require(same_grid(expected.grid, actual.grid) and self.g.WindowFromPoint((x,y)) == int(cell.key),
                      'native_cell_hit_changed_before_dispatch')
        nx = (x - bounds['x']) / (bounds['width'] - 1)
        ny = (y - bounds['y']) / (bounds['height'] - 1)
        focus.require(0 <= nx <= 1 and 0 <= ny <= 1, 'native_cell_outside_observation')
        self.clicks += 1
        self.report['click_attempts'] = self.clicks
        baseline = list(self.rows)
        args = {'envelope': envelope, 'action': {'click': {'target': {'point': {'x':nx, 'y':ny}},
                                                           'button':'left', 'count':1}},
                'post_action': 'client_managed', 'return_observation': False}
        meta, packet = self.client.tool('desktop_act', args, allow_refusal=True)
        self.report['click_reply'] = focus.marker_reply_evidence(meta, packet)
        # Only the owned receiving editor can witness exact delivery; generic
        # pixel changes are not evidence for which pane got the click.
        received = self.inspect()
        witnessed = native_click_witness(baseline, self.rows, int(cell.key))
        focused = same_grid(actual.grid, received.grid) and received.focused_editor == cell.key
        self.report.update(click_receiver_exact_once=witnessed, click_focused_exact_child=focused)
        focus.require(client_click_receipt(meta, packet), 'native_cell_click_receipt_unconfirmed')
        focus.require(witnessed, 'native_cell_click_receiver_unconfirmed')
        focus.require(focused, 'native_click_did_not_focus_cell')
        if self.flip_on_click:
            focus.require(self.target.matches_packet(self.recv('flip'), 'flipped'), 'negative_focus_control_failed')

    def type_literal(self, expected, cell, text):
        self.report['stage'] = 'native_literal'
        envelope, _ = self.action_observation()
        actual = self.inspect()
        focus.require(same_grid(expected.grid, actual.grid) and actual == expected
                      and actual.focused_editor == cell.key and actual.value == '', 'native_editor_changed_before_dispatch')
        self.types += 1
        self.report['text_attempts'] = self.types
        baseline = list(self.rows)
        meta, packet = self.client.tool('desktop_act', {'envelope': envelope, 'action': {'text': text},
                                      'return_observation': False}, allow_refusal=True)
        self.report['text_reply'] = focus.marker_reply_evidence(meta, packet)
        self.report['text_reply']['reason'] = redact_literal_reason(meta.get('reason'))
        self.report['literal_receiver_exact_once'] = False
        # Read even if the reply was ambiguous; a second action must never be
        # used to discover whether the first landed. Reports contain no text.
        received = self.inspect()
        self.report['literal_readback'] = literal_observation(baseline, self.rows, int(cell.key), text)
        self.report['literal_readback'].update(
            same_layout=same_grid(actual.grid, received.grid), exact_child_focused=received.focused_editor == cell.key)
        witnessed = (same_grid(actual.grid, received.grid) and received.focused_editor == cell.key
                     and native_literal_witness(baseline, self.rows, int(cell.key), text))
        self.report['literal_receiver_exact_once'] = witnessed
        focus.require(witnessed, 'native_text_receiver_unconfirmed')
        focus.require(owned_literal_receipt(meta, packet, witnessed), 'native_text_receipt_unconfirmed')


def run(args, root, report):
    # Use the existing real draft CLI contract, deterministic loopback, and no
    # desktop source. Until this succeeds no desktop window is opened.
    from rustdive_edge_form import require_draft_support, validate_literal_draft
    report['stage'] = 'local_composer'
    env = {k: v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT', 'WINDIR'}}
    env.update({key: str(root) for key in ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'TMP')})
    require_draft_support(args.exe, root, env)
    text = validate_literal_draft(args.exe, root)
    report['real_draft_cli_loopback'] = True
    config = root / 'proof.toml'
    config.write_text(focus.CONFIG, encoding='ascii')
    native = focus.Native()
    focus.api(native.u, 'SetThreadDpiAwarenessContext', C.c_void_p, (C.c_void_p,))(C.c_void_p(-4))
    Fixture, Mcp = focus.child_classes()
    # Only the exact standalone child for this disposable test gets this flag.
    # Read a bounded stderr stream and retain fixed diagnostic tokens only.
    class DiagnosticMcp(Mcp):
        def read_err(self):
            pattern = re.compile(rb'rd_owned_text_stop:(owner_before_uia|uia_startup|live_uia|native_preflight|'
                                 rb'missing_pinned_uia_editor|matching_editor|owner_before_send|'
                                 rb'freshness_window|native_keyboard)\r?\n')
            sample = re.compile(rb'rd_owned_uia_sample:(startup|send|receive|decode|serial|late):'
                                rb'([0-9]{1,5}):([0-9]{1,5})\r?\n')
            outcome = re.compile(rb'rd_owned_uia_result:(slot_busy|slot_backoff|slot_deadline|'
                                 rb'transport_timeout|transport_exit|transport_io|other)\r?\n')
            try:
                for _ in range(512):
                    line = self.proc.stderr.readline(4096)
                    if not line:
                        return
                    match = pattern.fullmatch(line)
                    if match and 'native_text_stop_stage' not in report:
                        report['native_text_stop_stage'] = match[1].decode('ascii')
                    match = sample.fullmatch(line)
                    if match:
                        report['native_uia_sample'] = {'phase': match[1].decode('ascii'),
                                                       'serial': int(match[2]), 'elapsed_ms': int(match[3])}
                    match = outcome.fullmatch(line)
                    if match:
                        report['native_uia_result'] = match[1].decode('ascii')
            except (OSError, ValueError):
                return

    nonce = secrets.token_hex(16)
    with ExitStack() as processes:
        report['stage'] = 'owned_window_setup'
        child = Fixture(processes, [sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--fixture', nonce], env)
        target = focus.window_from_ready(child.receive(5), 'B', nonce, child.proc.pid)
        focus.require(native.exact(target) and native.foreground() != target.hwnd, 'target_precondition', blocked=True)
        source_proc = Fixture(processes, [sys.executable, '-I', '-B', str(HERE / 'rustdive_window_focus_proof.py'),
                                          '--fixture', 'A', nonce], env)
        source = focus.window_from_ready(source_proc.receive(5), 'A', nonce, source_proc.proc.pid)
        deadline = time.monotonic() + 1.5
        while not native.is_foreground(source) and time.monotonic() < deadline:
            time.sleep(.02)
        report['stage'] = 'source_foreground'
        if not native.is_foreground(source) and args.wait_for_source:
            print('Click only the disposable SOURCE A, then leave the mouse and keyboard idle.', flush=True)
            deadline = time.monotonic() + args.wait_for_source
            while not native.is_foreground(source) and time.monotonic() < deadline:
                focus.require(native.foreground() != target.hwnd, 'target_activated_outside_rustdive', blocked=True)
                time.sleep(.025)
        focus.require(native.is_foreground(source) and native.exact(target), 'source_foreground_unavailable', blocked=True)
        report['stage'] = 'native_window_activation'
        client = DiagnosticMcp(processes, [str(args.exe), 'mcp', '--headless', '--standalone',
                                    '--config', str(config), '--log', 'warn'], dict(env, RUSTDIVE_DIAG_OWNED_TEXT='1'))
        view = focus.observe(client, source)
        focus.require(native.is_foreground(source) and native.exact(target), 'lost_source_before_activation', blocked=True)
        grant = source_proc.command(source, 'grant', pid=client.proc.pid)
        focus.require(source.matches_packet(grant, 'grant') and grant.get('child_pid') == client.proc.pid
                      and grant.get('accepted') is True, 'foreground_grant_refused', blocked=True)
        meta, packet = client.tool('desktop_act', focus.focus_args(hex(target.hwnd), view), allow_refusal=True)
        focus.require(packet.get('isError') is False and meta.get('status') == 'verified'
                      and 'confirmed' in (meta.get('verdict') or {}) and native.is_foreground(target), 'native_activation_unconfirmed')
        report['native_target_became_foreground'] = True
        host = FixtureHost(native, client, child, target, report)
        host.last_observation = view['observation_id']
        initial = host.inspect()
        focus.require(all(not(r['value'] or r['clicks'] or r['chars'] or r['enters']) for r in host.rows), 'fixture_not_pristine')
        # First establish the negative same-window drift without typing anywhere.
        host.flip_on_click = True
        try:
            stage_reviewed(host, initial.grid, 'agent 3', (2,2), text)
        except Blocked as e:
            focus.require(str(e) == 'destination_not_verified' and host.types == 0, 'did_not_refuse_moved_editor')
        else:
            raise focus.ProofError('moved_editor_was_not_refused')
        host.inspect()
        focus.require(all(r['chars'] == r['enters'] == 0 and r['value'] == '' for r in host.rows), 'negative_mutated_an_editor')
        report['same_window_focus_change_refused'] = True
        host.flip_on_click = False
        report['passed_agent_ordinals'] = []
        for slot in (3, 1, 4, 2):
            prior = host.inspect()
            baseline = {r['slot']: dict(r) for r in host.rows}
            state = stage_reviewed(host, prior.grid, f'agent {slot}', (2,2), text)
            time.sleep(.14)
            after = host.inspect()
            for r in host.rows:
                expected = baseline[r['slot']]
                chosen = r['slot'] == slot
                focus.require(r['value'] == (text if chosen else expected['value'])
                              and r['clicks'] == expected['clicks'] + chosen
                              and r['chars'] == expected['chars'] + (len(text) if chosen else 0)
                              and r['enters'] == 0, 'independent_same_window_editor_witness_failed')
            focus.require(state['submitted'] is False and after.submissions == 0, 'unexpected_submission')
            report['passed_agent_ordinals'].append(slot)
        report['wrong_pane_writes'] = 0
        report['enter_events'] = 0


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--fixture' and re.fullmatch(r'[0-9a-f]{32}', sys.argv[2]):
        return fixture(sys.argv[2])
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument('--exe', type=Path, required=True)
    p.add_argument('--scratch', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    p.add_argument('--expected-sha256', required=True)
    p.add_argument('--wait-for-source', type=float, default=0)
    args = p.parse_args()
    report = {'schema':'rustdive.owned_agent_panes.v1', 'stage':'preflight', 'status':'setup_blocked',
              'host':'owned_win32_editors', 'click_attempts':0, 'text_attempts':0, 'lemonade_input':False}
    if not args.report.is_absolute() or args.report.suffix != '.json':
        p.error('--report must be a fresh absolute .json path')
    with args.report.open('x', encoding='ascii') as out:
        try:
            focus.preflight(args, report)
            with tempfile.TemporaryDirectory(prefix='rustdive-owned-panes-', dir=args.scratch) as t:
                run(args, Path(t), report)
            report.update(status='pass', stage='complete')
        except focus.ProofError as e:
            report.update(status='setup_blocked' if e.blocked else 'fail', reason=e.reason)
        except Exception as e:
            # Diagnostics contain only fixed cases and exception types, no raw session data.
            report.update(status='fail', reason=type(e).__name__)
        json.dump(report, out, ensure_ascii=True, indent=2, sort_keys=True)
        out.write('\n')
    print(json.dumps(report, sort_keys=True))
    return focus.EXIT_CODES[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
