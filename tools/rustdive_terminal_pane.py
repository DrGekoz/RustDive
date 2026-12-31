"""Read-only Windows Terminal pane preflight on a disposable hosted desktop.

There is no keyboard, clipboard, mouse, activation, or product input path in
this pilot. It tests a real Terminal UIA read, not actual Pi or draft staging.
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import struct
import subprocess
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
FLAGS = {'GITHUB_ACTIONS': 'true', 'CI': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted',
         'RUNNER_OS': 'Windows'}
RUNNERS = {'windows-2022': ('X64', 'win22', 0x8664),
           'windows-11-arm': ('ARM64', 'win11-vs2026-arm64', 0xaa64)}
BOOLEAN = {'owner_matches', 'runtime_id_present', 'exact_text_matches', 'exact_pane_input_surface', 'complete'}
COUNTS = {'matches': 96, 'focused_matches': 96, 'ranges_read': 96 * 32, 'max_range_units': 4096,
          'document_ranges_read': 4}
DOCUMENT_FLAGS = {'document_excerpt_exact_line_seen', 'document_excerpt_limit_hit'}
RANGE_FLAGS = {'marker_fragment_seen', 'diagnostic_fragment_seen', 'expected_substring_seen'} | DOCUMENT_FLAGS
PAINT_FLAGS = {'bound_before', 'bound_after', 'positive_color', 'negative_color'}
STAGES = (b'witness-started', b'native-uia-started', b'root-bound', b'focused-element-read',
          b'focused-descendant-bound', b'bounded-owned-tree', b'text-pattern-bound', b'visible-ranges-read', b'first-range-bound',
          b'next-range-bound', b'bounded-text-read', b'document-excerpt-started', b'document-excerpt-read', b'witness-finished')


def qualifies_runner(label, env, windows_build, product_type, platform, native):
    if platform != 'win32' or label not in RUNNERS or not all(env.get(k) == v for k, v in FLAGS.items()):
        return False
    arch, image, pe = RUNNERS[label]
    if (env.get('RUNNER_ARCH'), env.get('ImageOS'), native) != (arch, image, (0, pe)):
        return False
    return ((product_type, windows_build) == (3, 20348) if label == 'windows-2022'
            else product_type == 1 and windows_build >= 22000)


def native_machine():
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = w.HANDLE
    check = kernel.IsWow64Process2
    check.argtypes = (w.HANDLE, c.POINTER(w.USHORT), c.POINTER(w.USHORT))
    check.restype = w.BOOL
    process, native = w.USHORT(), w.USHORT()
    return (process.value, native.value) if check(kernel.GetCurrentProcess(), c.byref(process), c.byref(native)) else None


def pe_machine(binary):
    with binary.open('rb') as stream:
        header = stream.read(64)
        if len(header) != 64 or not header.startswith(b'MZ'):
            return None
        offset, = struct.unpack_from('<I', header, 60)
        if not 64 <= offset <= 65536:
            return None
        stream.seek(offset)
        signature = stream.read(6)
        return struct.unpack_from('<H', signature, 4)[0] if len(signature) == 6 and signature.startswith(b'PE\0\0') else None


def admit_observation(seen):
    return (isinstance(seen, dict) and set(seen) == BOOLEAN | {'matches', 'focused_matches'}
            and all(seen[k] is True for k in BOOLEAN)
            and all(type(seen[k]) is int and seen[k] == 1 for k in ('matches', 'focused_matches')))


def split_observation(payload):
    require(isinstance(payload, dict) and set(payload) == BOOLEAN | COUNTS.keys() | RANGE_FLAGS
            and all(type(payload[k]) is bool for k in BOOLEAN | RANGE_FLAGS)
            and all(type(payload[k]) is int and 0 <= payload[k] <= limit for k, limit in COUNTS.items())
            and (payload['document_ranges_read'] or not any(payload[k] for k in DOCUMENT_FLAGS)),
            'invalid visible range witness receipt')
    admission_keys = BOOLEAN | {'matches', 'focused_matches'}
    return ({k: payload[k] for k in admission_keys}, {k: v for k, v in payload.items() if k not in admission_keys})


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def record_uia_stages(report, output):
    lines = (output or b'').splitlines()
    report['uia_stages'] = [s.decode('ascii') for s in STAGES if b'RD-STAGE:'+s in lines]
    return [line for line in lines if line.startswith(b'{')]


def parse_paint_receipt(output, capture='print_window'):
    flags = PAINT_FLAGS | {capture}
    require(0 < len(output) <= 384, 'invalid paint witness receipt')
    try:
        payload = json.loads(output)
    except (ValueError, UnicodeError):
        raise ValueError('invalid paint witness receipt') from None
    require(isinstance(payload, dict) and set(payload) == flags
            and all(type(payload[k]) is bool for k in flags)
            and (not (payload['positive_color'] or payload['negative_color'])
                 or all(payload[k] for k in ('bound_before', 'bound_after', capture))),
            'invalid paint witness receipt')
    return payload


def observe_paint(command, root, env, report, mode, capture):
    try:
        result = subprocess.run([*command, '--'+mode], env=env, cwd=root, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=7, creationflags=subprocess.CREATE_NO_WINDOW)
        report[mode+'_exit'] = result.returncode
        if result.returncode == 0:
            report[mode+'_diagnostic'] = parse_paint_receipt(result.stdout, capture)
    except subprocess.TimeoutExpired:
        report[mode+'_timed_out'] = True
    except (ValueError, OSError):
        report[mode+'_diagnostic_invalid'] = True


class Coord(c.Structure):
    _fields_ = [('x', c.c_short), ('y', c.c_short)]


class ConsoleInfo(c.Structure):
    _fields_ = [('size', Coord), ('cursor', Coord), ('attributes', w.WORD),
                ('window', c.c_short * 4), ('max_window', Coord)]


def owned_console_readback(kernel, handle, expected):
    """Read exactly the test child's console; no content is emitted to a receipt."""
    info_call = kernel.GetConsoleScreenBufferInfo
    info_call.argtypes, info_call.restype = (w.HANDLE, c.POINTER(ConsoleInfo)), w.BOOL
    row_read = kernel.ReadConsoleOutputCharacterW
    row_read.argtypes, row_read.restype = (w.HANDLE, w.LPWSTR, w.DWORD, Coord, c.POINTER(w.DWORD)), w.BOOL
    info = ConsoleInfo()
    if not info_call(handle, c.byref(info)):
        return {'available': False}
    left, top, right, bottom = info.window
    width, height = right-left+1, bottom-top+1
    if not (0 <= left <= right < info.size.x and 0 <= top <= bottom < info.size.y
            and 1 <= width <= 240 and 1 <= height <= 100):
        return {'available': False}
    count = w.DWORD()
    buf = c.create_unicode_buffer(width+1)
    matches = 0
    for y in range(top, bottom+1):
        if not row_read(handle, buf, width, Coord(left, y), c.byref(count)) or count.value != width:
            return {'available': False}
        matches += buf[:width].rstrip(' ') == expected
    return {'available': True, 'columns': width, 'rows': height, 'exact_line_matches': matches}


def source(directory):
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.GetStdHandle.argtypes = [w.DWORD]
    kernel.GetStdHandle.restype = w.HANDLE
    kernel.GetConsoleMode.argtypes = [w.HANDLE, c.POINTER(w.DWORD)]
    kernel.GetConsoleMode.restype = w.BOOL
    kernel.SetConsoleMode.argtypes, kernel.SetConsoleMode.restype = (w.HANDLE, w.DWORD), w.BOOL
    root = directory.resolve(strict=True)
    # This command is started directly as the child program in the pane. It sends no input.
    require(root.name.startswith('rustdive-terminal-'), 'not an owned pane source directory')
    nonce = root.joinpath('nonce').read_text(encoding='ascii')
    require(re.fullmatch('[0-9a-f]{24}', nonce) is not None, 'invalid source nonce')
    mode = w.DWORD()
    require(bool(kernel.GetConsoleMode(kernel.GetStdHandle(-10 & 0xffffffff), c.byref(mode))), 'no console input handle')
    output = kernel.GetStdHandle(-11 & 0xffffffff)
    require(bool(kernel.GetConsoleMode(output, c.byref(mode))), 'no console output handle')
    failure = subprocess.run([sys.executable, '-I', '-B', '-c', 'raise ValueError("owned-diagnostic")'],
                             timeout=5, stdin=subprocess.DEVNULL, capture_output=True, check=False)
    expected = b'ValueError: owned-diagnostic'
    require(failure.returncode == 1 and failure.stderr.splitlines()[-1] == expected, 'wrong source diagnostic')
    # The witness must actually retrieve this line from a visible text range.
    rendered = f'RUSTDIVE-TEXT-{nonce} {expected.decode("ascii")}'
    # Draw a unique test color behind this line. Color alone cannot prove readable text or focus.
    painted = bool(kernel.SetConsoleMode(output, mode.value | 4))
    print(f'\x1b[48;2;252;17;239m{rendered}                \x1b[0m' if painted else rendered, flush=True)
    console_readback = owned_console_readback(kernel, output, rendered)
    temporary = root / 'child-ready.tmp'
    temporary.write_text(json.dumps({'nonce': nonce, 'pid': os.getpid(), 'console': True,
                                     'diagnostic_sha256': hashlib.sha256(expected).hexdigest(),
                                     'console_readback': console_readback, 'vt_paint_enabled': painted}), encoding='ascii')
    temporary.rename(root/'child-ready.json')
    deadline = time.monotonic() + 65
    while time.monotonic() < deadline and not root.joinpath('close-pane').is_file():
        time.sleep(.10)


def user_api():
    usr = c.WinDLL('user32', use_last_error=True)
    enum_proc = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    usr.EnumWindows.argtypes = [enum_proc, w.LPARAM]
    usr.EnumWindows.restype = w.BOOL
    usr.IsWindow.argtypes = [w.HWND]
    usr.IsWindow.restype = w.BOOL
    usr.IsWindowVisible.argtypes = [w.HWND]
    usr.IsWindowVisible.restype = w.BOOL
    usr.GetForegroundWindow.restype = w.HWND
    usr.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    usr.GetWindowThreadProcessId.restype = w.DWORD
    for name in ('GetWindowTextW', 'GetClassNameW'):
        method = getattr(usr, name)
        method.argtypes = [w.HWND, w.LPWSTR, c.c_int]
        method.restype = c.c_int
    return usr, enum_proc


def configure_software_renderer(terminal, runner_temp):
    """Set one documented v1.25 option on a fresh owned portable installation."""
    root = terminal.resolve(strict=True).parent
    extracted = runner_temp.resolve(strict=True) / 'terminal-portable'
    require(root.is_relative_to(extracted) and root.joinpath('.portable').is_file(),
            'software comparison requires a fresh hosted portable installation')
    settings = root / 'settings'
    # Never follow an existing directory or replace a profile, even in this fixture.
    settings.mkdir()
    with (settings / 'settings.json').open('x', encoding='utf-8') as file:
        json.dump({'rendering.software': True}, file)


def owned_windows(usr, enum_proc, pid, nonce):
    windows = []

    @enum_proc
    def item(handle, _context):
        owner = w.DWORD()
        if usr.GetWindowThreadProcessId(handle, c.byref(owner)) and owner.value == pid and usr.IsWindowVisible(handle):
            title, kind = c.create_unicode_buffer(256), c.create_unicode_buffer(96)
            usr.GetWindowTextW(handle, title, len(title))
            usr.GetClassNameW(handle, kind, len(kind))
            # Title only corroborates the HWND owner; it cannot supply observation or routing authority.
            if kind.value == 'CASCADIA_HOSTING_WINDOW_CLASS' and re.search(r'(?<![A-Za-z0-9-])RUSTDIVE-TAB-'+nonce+r'(?![A-Za-z0-9-])', title.value):
                windows.append((handle, title.value))
        return True

    require(usr.EnumWindows(item, 0), 'native window enumeration failed')
    return windows


def run(args, report):
    version = sys.getwindowsversion()
    require(qualifies_runner(args.runner, os.environ, version.build, version.product_type, sys.platform, native_machine()),
            'selected disposable Windows runner required')
    require(args.scratch.is_absolute() and args.scratch.resolve(strict=True) == Path(os.environ['RUNNER_TEMP']).resolve(strict=True),
            'expected hosted scratch root')
    require(args.terminal.is_absolute() and args.terminal.resolve(strict=True).is_relative_to(args.scratch.resolve())
            and args.terminal.name == 'WindowsTerminal.exe', 'expected an absolute, hosted portable Terminal executable')
    require(args.terminal.with_name('.portable').is_file(), 'not an isolated portable Terminal')
    witness = args.scratch / 'terminal-pane-witness.exe'
    require(witness.is_file() and witness.resolve(strict=True) == witness, 'expected the hosted native witness binary')
    require(pe_machine(args.terminal) == pe_machine(witness) == RUNNERS[args.runner][2], 'Terminal and witness must both be native')
    report['windows_build'] = version.build
    report['windows_product_type'] = version.product_type
    report['architecture'] = RUNNERS[args.runner][0]
    report['runner'] = args.runner
    report['head'] = os.environ.get('GITHUB_SHA')
    allowed = {'SYSTEMROOT', 'WINDIR', 'PATH', 'COMSPEC', 'PATHEXT', 'RUNNER_ARCH', 'IMAGEOS', *(key.upper() for key in FLAGS)}
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in allowed}
    usr, enum_proc = user_api()
    with tempfile.TemporaryDirectory(dir=args.scratch, prefix='rustdive-terminal-') as temp:
        root = Path(temp)
        nonce = secrets.token_hex(12)
        root.joinpath('nonce').write_text(nonce, encoding='ascii')
        for key in ('HOME', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP'):
            personal = root / key.lower()
            personal.mkdir()
            env[key] = str(personal)
        report['uia_witness_sha256'] = hashlib.sha256(witness.read_bytes()).hexdigest()
        report['renderer_setting'] = 'portable_default'
        if args.software_renderer:
            configure_software_renderer(args.terminal, Path(os.environ['RUNNER_TEMP']))
            report['renderer_setting'] = 'portable_software_requested'
        startup = time.monotonic()
        p = subprocess.Popen([args.terminal, '-w', 'new', '--size', '100,25', 'new-tab', '--title', 'RUSTDIVE-TAB-'+nonce,
                              '--suppressApplicationTitle', sys.executable, '-I', '-B', str(Path(__file__).resolve()),
                              '--runner', args.runner, '--pane-source', root], env=env, cwd=root, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        owned = None
        try:
            while p.poll() is None and time.monotonic() < startup + 25:
                candidates = owned_windows(usr, enum_proc, p.pid, nonce)
                require(len(candidates) <= 1, 'ambiguous Terminal HWND')
                if candidates and root.joinpath('child-ready.json').is_file():
                    owned = candidates[0]
                    break
                report['bound_hwnd_seen'] |= bool(candidates)
                time.sleep(.15)
            report['terminal_exited_before_binding'] = p.poll()
            report['source_started'] = root.joinpath('child-ready.json').is_file()
            require(owned is not None, 'Terminal did not expose an owned pane and console source')
            report['bound_hwnd_seen'] = True
            child = json.loads(root.joinpath('child-ready.json').read_bytes())
            require(child['nonce'] == nonce and child['console'] is True and type(child['pid']) is int
                    and child['diagnostic_sha256'] == hashlib.sha256(b'ValueError: owned-diagnostic').hexdigest(),
                    'independent console source receipt missing')
            report['console_source_verified'] = True
            buffer = child['console_readback']
            require(isinstance(buffer, dict) and (buffer == {'available': False}
                    or (set(buffer) == {'available', 'columns', 'rows', 'exact_line_matches'} and buffer['available'] is True
                        and all(type(buffer[k]) is int for k in ('columns', 'rows', 'exact_line_matches'))
                        and 1 <= buffer['columns'] <= 240 and 1 <= buffer['rows'] <= 100
                        and 0 <= buffer['exact_line_matches'] <= buffer['rows'])), 'invalid console readback receipt')
            report['console_buffer_readback'] = buffer
            report['console_vt_paint_enabled'] = child['vt_paint_enabled'] is True
            # A child flush happens ahead of the UI renderer. Wait once; do not request focus.
            time.sleep(1.0)
            require(p.poll() is None and owned_windows(usr, enum_proc, p.pid, nonce) == [owned],
                    'owned Terminal changed identity before observing')
            report['owned_foreground_before'] = usr.GetForegroundWindow() == owned[0]
            require(report['owned_foreground_before'], 'owned Terminal did not gain normal foreground; no pane read or input possible')
            command = [str(witness), str(owned[0]), str(p.pid), f'RUSTDIVE-TEXT-{nonce} ValueError: owned-diagnostic',
                       f'RUSTDIVE-ABSENT-{nonce}']
            if report['console_vt_paint_enabled']:
                observe_paint(command, root, env, report, 'paint', 'print_window')
                observe_paint(command, root, env, report, 'wgc', 'wgc_frame')
            try:
                query = subprocess.run(command, env=env, cwd=root, stdin=subprocess.DEVNULL,
                                       capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired as error:
                record_uia_stages(report, error.stdout)
                raise ValueError('bounded UI Automation witness timed out') from None
            report['uia_witness_exit'] = query.returncode
            rows = record_uia_stages(report, query.stdout)
            require(query.returncode == 0 and 0 < len(query.stdout) <= 2048, 'visible range witness did not produce a receipt')
            require(len(rows) == 1, 'visible range witness did not produce exactly one receipt')
            observed, diagnostics = split_observation(json.loads(rows[0]))
            report['observed'] = observed
            report['range_diagnostics'] = diagnostics
            report['scoped_visible_text_proven'] = bool(observed['owner_matches'] and observed['complete'] and observed['exact_text_matches'])
            report['owned_foreground_after'] = usr.GetForegroundWindow() == owned[0]
            report['bound_after_observe'] = p.poll() is None and owned_windows(usr, enum_proc, p.pid, nonce) == [owned]
            require(report['bound_after_observe'], 'owned Terminal changed identity while observing')
            require(report['scoped_visible_text_proven'], 'visible diagnostic and negative control were not both witnessed')
            require(report['owned_foreground_before'] and report['owned_foreground_after']
                    and admit_observation(observed), 'read-only result; focused pane not independently bound')
            report.pop('reason', None)
            report['foreground_read_gate_passed'] = True
        finally:
            root.joinpath('close-pane').touch()
            try:
                p.wait(4)
            except subprocess.TimeoutExpired:
                p.terminate()  # Windows process handle for the exact launched instance.
                p.wait(6)
            report['owned_terminal_stopped'] = p.poll() is not None and (owned is None or not usr.IsWindow(owned[0]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--terminal', type=Path)
    parser.add_argument('--scratch', type=Path)
    parser.add_argument('--runner', choices=RUNNERS, default='windows-2022')
    parser.add_argument('--pane-source', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--software-renderer', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'win32' or not qualifies_runner(args.runner, os.environ, sys.getwindowsversion().build,
                                                       sys.getwindowsversion().product_type, sys.platform, native_machine()):
        parser.error('selected disposable Windows runner required; no local window was opened')
    if args.pane_source:
        source(args.pane_source)
        return 0
    if args.terminal is None or args.scratch is None:
        parser.error('provide --terminal and --scratch')
    report = {'kind': 'windows-terminal-read-only-preflight', 'release_corpus_credit': 0,
              'input_sent': False, 'bound_hwnd_seen': False, 'scoped_visible_text_proven': False,
              'foreground_read_gate_passed': False, 'owned_terminal_stopped': False}
    try:
        run(args, report)
    except ValueError as error:
        report.setdefault('reason', str(error) if type(error) is ValueError else 'invalid child receipt')
    except (OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        report.setdefault('reason', type(error).__name__)
    data = json.dumps(report, indent=2)
    with (Path(os.environ['RUNNER_TEMP'])/'rustdive-terminal-pane-preflight.json').open('x', encoding='utf-8') as out:
        out.write(data+'\n')
    print(data, flush=True)
    return 0 if report['foreground_read_gate_passed'] and report['owned_terminal_stopped'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
