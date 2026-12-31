"""Exercise production HUD + WGC + Frame Tap IPC, only on a disposable hosted runner.

Only paints windows owned by a child this script launched. No input is sent and
no pixels, titles, tokens, or pipe addresses are logged or retained as artifacts.
This is a fixture check, never Windows 11 desktop-task or inference evidence.
"""
import argparse
from contextlib import ExitStack
import csv
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import statistics
import subprocess
import sys
import tempfile
import time

import msgpack


HERE = Path(__file__).resolve().parent
PRE = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))
SMOKE = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))
PAINT_COLOR = runpy.run_path(str(HERE / 'rustdive_pc_fixture.py'))['paint_color']
BIND, REQUIRE = PRE['bind'], SMOKE['require']
BROKEN_PIPE = {109, 232, 233}
MAX_FRAME = 1920 * 1080 * 3 + 4096
TAP_LOG_TARGET = 'deskdive::frame::rustdive_tap'
TAP_STAGES = frozenset('''
    listener_connected listener_error local_admission handoff_active entry_not_clear
    hud_evidence_missing pin_changed coverage_changed handoff_at_subscribe
    tap_stream_open_failed hud_verify_timeout hud_verify_refused window_open_refused
    wgc_timeout wgc_refused binding_changed sharing_indicator_refused sharing_owner_refused
    delivery_failed pin_dpi_unavailable pin_foreground_unavailable pin_app_unavailable
    pin_pid_unavailable pin_lifetime_unavailable pin_class_unavailable pin_not_allowlisted
    pin_affinity_or_iconic pin_dwm_bounds_unavailable pin_geometry_or_focus_changed
    hud_visibility_or_layout hud_native_exclusion_unavailable
    owner_blocked owner_tap_disabled owner_hud_invisible owner_capture_exclusion_missing
    owner_hud_strategy_not_native owner_tap_busy
'''.split())


def safe_tap_stages(raw):
    """Extract bounded codes only; never publish a log line or arbitrary field."""
    stages = []
    prefix = 'rd_tap_gate:'
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict) or event.get('target') != TAP_LOG_TARGET:
            continue
        fields = event.get('fields')
        message = fields.get('message') if isinstance(fields, dict) else None
        if isinstance(message, str) and message.startswith(prefix) and message[len(prefix):] in TAP_STAGES:
            stages.append(message[len(prefix):])
            if len(stages) == 16:
                break
    return stages


def frame_header(body, bounds, previous):
    size = int.from_bytes(body[:2], 'big')
    REQUIRE(0 < size <= 4096 and body[2 + size:6 + size] == b'RGB3', 'not RGB3 Frame Tap')
    meta = msgpack.unpackb(body[2:2 + size], raw=False, max_map_len=16, max_str_len=64)
    width, height = meta['width'], meta['height']
    REQUIRE(meta['bounds'] == bounds and (width, height) == (bounds['width'], bounds['height'])
            and len(body) == 6 + size + 3 * width * height and meta['repeat_base'] is None,
            'frame must match the independently measured owned visible window')
    current = meta['frame']
    REQUIRE(all(re.fullmatch(r'[1-9][0-9]{0,19}', current[key]) for key in ('sequence', 'stream_generation')),
            'bad stream counters')
    REQUIRE(int(current['sequence']) == (1 if previous is None else int(previous['sequence']) + 1)
            and (previous is None or current['stream_generation'] == previous['stream_generation']),
            'not a single sequenced stream')
    return current, memoryview(body)[6 + size:]


def marker_matches(pixels, width, height, index):
    expected = PAINT_COLOR(index)
    # Use a clear client-area patch, outside the title bar and test controls.
    for y in (height * 5 // 8, height * 3 // 4, height * 7 // 8):
        for x in (width * 3 // 4, width * 4 // 5, width * 7 // 8):
            at = 3 * (y * width + x)
            if any(abs(a - b) > 5 for a, b in zip(pixels[at:at + 3], expected)):
                return False
    return True


class Pipe:
    def __init__(self, stack, path, expected_pid):
        import msvcrt

        k = C.WinDLL('kernel32', use_last_error=True)
        open_pipe = BIND(k, 'CreateFileW', W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD,
                         W.LPVOID, W.DWORD, W.DWORD, W.HANDLE)
        pid_for = BIND(k, 'GetNamedPipeServerProcessId', W.BOOL, W.HANDLE, C.POINTER(W.ULONG))
        self.peek = BIND(k, 'PeekNamedPipe', W.BOOL, W.HANDLE, W.LPVOID, W.DWORD,
                         W.LPVOID, C.POINTER(W.DWORD), W.LPVOID)
        self.handle = open_pipe(path, 0xC0000000, 0, None, 3, 0x00110000, None)
        if self.handle in (None, C.c_void_p(-1).value):
            raise C.WinError(C.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(self.handle, os.O_BINARY | os.O_RDWR)
        except OSError:
            BIND(k, 'CloseHandle', W.BOOL, W.HANDLE)(self.handle)
            raise
        self.file = stack.enter_context(os.fdopen(fd, 'r+b', buffering=0))
        owner = W.ULONG()
        REQUIRE(pid_for(self.handle, C.byref(owner)) and owner.value == expected_pid,
                'pipe is not served by the launched binary')

    def read_exact(self, count, deadline):
        data, pending = bytearray(), W.DWORD()
        while len(data) < count and time.monotonic() < deadline:
            if not self.peek(self.handle, None, 0, None, C.byref(pending), None):
                error = C.get_last_error()
                if error not in BROKEN_PIPE:
                    raise C.WinError(error)
                if data:
                    raise RuntimeError('truncated Frame Tap record')
                return None
            if pending.value:
                piece = self.file.read(min(pending.value, count - len(data)))
                REQUIRE(bool(piece), 'unexpected empty read on an available record')
                data.extend(piece)
            else:
                time.sleep(.004)
        if len(data) != count:
            raise TimeoutError('no complete bounded Frame Tap record')
        return data

    def frame(self, deadline):
        header = self.read_exact(4, deadline)
        if header is None:
            return None
        length = int.from_bytes(header, 'big')
        REQUIRE(7 <= length <= MAX_FRAME, 'invalid Frame Tap length')
        body = self.read_exact(length, deadline)
        REQUIRE(body is not None, 'missing Frame Tap record')
        return body

    def ack(self, sequence):
        data = msgpack.packb({'delivered': sequence}, use_bin_type=True)
        packet = len(data).to_bytes(4, 'big') + data
        REQUIRE(self.file.write(packet) == len(packet), 'incomplete Frame Tap acknowledgement')


def exact_visible_bounds(hwnd):
    dwm = C.WinDLL('dwmapi', use_last_error=True)
    bounds = W.RECT()
    query = BIND(dwm, 'DwmGetWindowAttribute', C.c_long, W.HWND, W.DWORD, W.LPVOID, W.DWORD)
    REQUIRE(query(hwnd, 9, C.byref(bounds), C.sizeof(bounds)) == 0, 'owned DWM bounds unavailable')
    return {'x': bounds.left, 'y': bounds.top, 'width': bounds.right - bounds.left,
            'height': bounds.bottom - bounds.top}


def daemon_command(exe, config, env, command):
    result = subprocess.run([str(exe), '--config', str(config), '--json', 'daemon', command],
                            env=env, capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
    payload = json.loads(result.stdout) if result.stdout else {}
    return result.returncode, payload


def exercise(exe, scratch, receipt):
    desk = PRE['inspect_desktop']()
    receipt['windows_build'] = desk['windows_build']
    REQUIRE(desk['windows_build'] == 20348 and desk['thread_matches_input_desktop_name'],
            'not the expected hosted Server 2022 input desktop')
    keep = {'SYSTEMROOT', 'WINDIR', 'PATH'}
    base = {key.upper(): value for key, value in os.environ.items() if key.upper() in keep}
    with tempfile.TemporaryDirectory(dir=scratch, prefix='rustdive-frame-tap-') as name, ExitStack() as stack:
        root = Path(name)
        env = base | {key: str(root) for key in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP')}
        user = subprocess.check_output([str(Path(base['SYSTEMROOT']) / 'System32' / 'whoami.exe'),
                                        '/user', '/fo', 'csv', '/nh'], env=env, text=True, timeout=5)
        sid = next(csv.reader([user.strip()]))[-1]
        REQUIRE(re.fullmatch(r'S-1-[0-9]+(?:-[0-9]+)+', sid), 'no local test SID')
        endpoint = rf'\\.\pipe\deskdive-ipc-{sid}'
        k = C.WinDLL('kernel32', use_last_error=True)
        wait_pipe = BIND(k, 'WaitNamedPipeW', W.BOOL, W.LPCWSTR, W.DWORD)
        REQUIRE(not wait_pipe(endpoint, 20) and C.get_last_error() == 2, 'daemon pipe already exists or cannot be proved absent')
        config = root / 'config.toml'
        process = Path(sys.executable).name.lower()
        REQUIRE(re.fullmatch(r'[a-z0-9_.-]+\.exe', process), 'unsupported fixture executable name')
        config.write_text(f'''version = 2
[routing]
brain = "disabled"
speech = "disabled"
decide = "local"
motor = "direct"
verify = "os"
[privacy]
allowed_apps = ["{process}"]
[frame_tap]
enabled = true
foreground_window = true
max_fps = 15
''', encoding='ascii')
        receipt['phase'] = 'daemon_idle_and_hud'
        log_path = root / 'foreground-witness.jsonl'
        def save_gate_receipts():
            # The resident daemon writes operational records to a file, not stderr.
            # Read it after owned child cleanup and before deleting the private directory.
            receipt['refusal_stages'] = []
            if log_path.is_file():
                with log_path.open('rb') as stream:
                    raw = stream.read(256 * 1024 + 1)
                receipt['diagnostic_log_read'] = len(raw) <= 256 * 1024
                if receipt['diagnostic_log_read']:
                    receipt['refusal_stages'] = safe_tap_stages(raw)
        stack.callback(save_gate_receipts)
        child = SMOKE['Child'](stack, [str(exe), '--config', str(config), '--log-file', str(log_path),
                                      '--log-format', 'jsonl', 'daemon', 'run'],
                               env | {'RUST_LOG': f'warn,{TAP_LOG_TARGET}=debug'})
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            REQUIRE(child.proc.poll() is None, 'daemon exited before readiness')
            code, payload = daemon_command(exe, config, env, 'status')
            status = payload.get('status') or {}
            if code == 0 and status.get('instance'):
                REQUIRE(status['instance']['pid'] == child.proc.pid, 'another daemon answered')
                receipt['daemon_owned'] = True
                supervision = (status.get('session') or {}).get('supervision') or {}
                receipt['hud_status_available'] = type(supervision.get('hud_visible')) is bool
                if supervision.get('hud_visible') is True:
                    receipt['hud_visible'] = True
                    break
            time.sleep(.12)
        REQUIRE(receipt['hud_visible'], 'daemon did not report a visible HUD')
        token = secrets.token_hex(12)
        request = root / 'paint.txt'
        receipt['phase'] = 'owned_foreground'
        fixture = SMOKE['Child'](stack, [sys.executable, '-I', '-B', str(HERE / 'rustdive_pc_fixture.py'),
                                       '--token', token, '--paint-request', str(request)], env)
        ready = fixture.receive(8)
        REQUIRE(ready['event'] == 'ready' and ready['token'] == token and ready['pid'] == fixture.proc.pid,
                'test fixture identity mismatch')
        SMOKE['owned_target'](ready, wait_s=3)
        bounds = exact_visible_bounds(ready['hwnd'])
        receipt['owned_foreground'] = True
        receipt['phase'] = 'frame_tap_read'
        pipe = Pipe(stack, endpoint + '.tap', child.proc.pid)
        sequence, samples = None, []
        for index in range(1, 21):
            SMOKE['owned_target'](ready)
            request.write_text(f'{index:02d}', encoding='ascii')
            paint = fixture.receive(3)
            REQUIRE((paint['event'], paint['token'], paint['pid'], paint['hwnd'], paint.get('paint')) ==
                    ('painted', token, fixture.proc.pid, ready['hwnd'], index), 'wrong paint receipt')
            deadline = time.monotonic() + 4
            while True:
                frame = pipe.frame(deadline)
                REQUIRE(frame is not None, 'Frame Tap closed before all owned paints')
                sequence, pixels = frame_header(frame, bounds, sequence)
                matches = marker_matches(pixels, bounds['width'], bounds['height'], index)
                received_ns = time.perf_counter_ns()
                pipe.ack(sequence)
                del pixels, frame
                if matches:
                    SMOKE['owned_target'](ready)
                    samples.append((received_ns - paint['monotonic_ns']) / 1e6)
                    receipt['owned_paints_seen'] = len(samples)
                    break
        receipt['phase'] = 'pinned_window_switch'
        request.write_text('switch', encoding='ascii')
        second = fixture.receive(5)
        REQUIRE(second['event'] == 'switched' and second['token'] == token and second['pid'] == fixture.proc.pid
                and second['hwnd'] != ready['hwnd'], 'second window was not owned and distinct')
        SMOKE['owned_target'](second, wait_s=3)
        receipt['owned_switch_witnessed'] = True
        deadline = time.monotonic() + 3
        # A frame from A may already be on the pipe when the switch occurs.
        # It must still be an A frame; receiving B pixels or indefinite output fails.
        last = pipe.frame(deadline)
        if last is not None:
            sequence, pixels = frame_header(last, bounds, sequence)
            REQUIRE(marker_matches(pixels, bounds['width'], bounds['height'], 20), 'frame followed the new window')
            del pixels, last
            try:
                pipe.ack(sequence)
            except OSError as error:
                if error.winerror not in BROKEN_PIPE and error.errno != 32:
                    raise
            REQUIRE(pipe.frame(deadline) is None, 'pinned stream stayed live after switch')
        receipt['revoked_after_switch'] = True
        receipt['paint_to_client_ms'] = {'p50': statistics.median(samples), 'p95': sorted(samples)[18], 'max': max(samples)}
        receipt['phase'] = 'owned_shutdown'
        code, payload = daemon_command(exe, config, env, 'status')
        REQUIRE(code == 0 and payload['status']['instance']['pid'] == child.proc.pid, 'shutdown target changed')
        code, _ = daemon_command(exe, config, env, 'stop')
        REQUIRE(code == 0 and child.proc.wait(timeout=8) == 0, 'owned daemon did not shut down')
        REQUIRE(not wait_pipe(endpoint, 20) and C.get_last_error() == 2, 'daemon pipe remained after shutdown')
        receipt['shutdown_witnessed'] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--source', required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'
            or os.environ.get('RUNNER_ARCH') != 'X64' or sys.getwindowsversion().build != 20348):
        parser.error('foreground operations are restricted to a disposable GitHub-hosted Windows Server 2022 x64 runner')
    scratch = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    if (not args.exe.is_absolute() or not args.report.is_absolute() or args.report.parent.resolve() != scratch
            or not re.fullmatch(r'[0-9a-f]{40}', args.source)):
        parser.error('use an absolute binary path and a new receipt directly under RUNNER_TEMP')
    receipt = {'protocol': 'rustdive-owned-frame-tap-v1', 'acceptance_tasks': 0, 'inputs_sent': 0,
               'source': args.source,
               'phase': 'artifact_identity', 'daemon_owned': False, 'hud_visible': False,
               'owned_foreground': False, 'owned_paints_seen': 0, 'owned_switch_witnessed': False,
               'revoked_after_switch': False, 'shutdown_witnessed': False, 'passed': False}
    with args.report.open('x', encoding='utf-8') as out:
        try:
            with args.exe.open('rb') as binary:
                actual = hashlib.file_digest(binary, 'sha256').hexdigest()
            REQUIRE(actual == args.sha256, 'binary hash mismatch')
            receipt['exe_sha256'] = actual
            exercise(args.exe, scratch, receipt)
            receipt['phase'], receipt['passed'] = 'complete', True
        except Exception as error:
            receipt['error_type'] = type(error).__name__
            if isinstance(error, (RuntimeError, TimeoutError)) and len(error.args) == 1:
                # All our checks use fixed, non-payload messages. Child failures can include stderr.
                message = str(error)
                if not message.startswith('Child closed stdout:'):
                    receipt['detail'] = message
            if getattr(error, 'winerror', None) is not None:
                receipt['winerror'] = error.winerror
        json.dump(receipt, out, sort_keys=True, indent=2)
    print(json.dumps(receipt, sort_keys=True), flush=True)
    return 0 if receipt['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
