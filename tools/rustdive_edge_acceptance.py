"""RD-083 pilot on a disposable GitHub-hosted Windows 2022 desktop only.

python -I -B tools/rustdive_edge_acceptance.py --exe ABSOLUTE_DESKDIVE_EXE --scratch ABSOLUTE_EXISTING_DIR

This is a single acceptance pilot, not a benchmark or timing run. Environment
flags are an opt-in and cannot cryptographically establish runner provenance.
No foreground API is used to acquire focus. A missing focus/identity check is a
refusal; no input is retried. Witness uses read-only UI Automation on the owned
foreground window. It is intentionally fail-closed for Edge/UIA variations.
"""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import runpy
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit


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


def address_matches(value, expected):
    if value.lower().startswith('file:'):
        parts = urlsplit(value)
        if parts.netloc not in ('', 'localhost') or parts.query or parts.fragment:
            return False
        value = unquote(parts.path)
        if len(value) > 2 and value[0] == '/' and value[2] == ':':
            value = value[1:]
    try:
        return os.path.normcase(os.path.normpath(value)) == os.path.normcase(os.path.normpath(str(expected)))
    except (ValueError, TypeError):
        return False


def witness(powershell, env, hwnd, pid, heading, link, expected):
    script = Path(__file__).with_name('rustdive_edge_witness.ps1')
    command = [str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive',
               '-File', str(script), '-WindowHandle', str(hwnd), '-OwnerPid', str(pid),
               '-Heading', heading, '-LinkName', link]
    result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    require(result.returncode == 0, 'uia_witness_failed')
    try:
        data = json.loads(result.stdout.decode('utf-8-sig'))
        addresses = data['address_values']
        require(isinstance(addresses, list), 'uia_address_format_invalid')
        return {'visible_heading': data['heading_count'] == 1,
                'address_matches': len(addresses) == 1 and address_matches(addresses[0], expected),
                'focused_anchor': data['focused_link_count'] == 1}
    except (ValueError, KeyError, TypeError):
        raise Refusal('uia_witness_response_invalid') from None


def wait_page(proc, marker, hwnd, powershell, env, heading, link, expected, focus_required):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        require(proc.poll() is None, 'edge_main_process_exited_or_handoff')
        current = foreground()
        # While Edge starts or navigates, do not send input or solicit foreground.
        if current['pid'] == proc.pid and current['hwnd'] and marker in current['title']:
            require(hwnd is None or hwnd == current['hwnd'], 'foreground_hwnd_changed')
            value = witness(powershell, env, current['hwnd'], proc.pid, heading, link, expected)
            owned(proc.pid, marker, current['hwnd'])
            if value['visible_heading'] and value['address_matches'] and (value['focused_anchor'] or not focus_required):
                return current, value
        time.sleep(.25)
    raise Refusal('page_not_ready_or_foreground_not_granted')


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


def run(args, execution, observations, root):
    require(sys.platform == 'win32' and os.name == 'nt', 'windows_required')
    require(os.environ.get('GITHUB_ACTIONS') == 'true' and os.environ.get('CI') == 'true'
            and os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted'
            and os.environ.get('RUNNER_OS') == 'Windows' and os.environ.get('ImageOS') == 'win22',
            'isolated_github_hosted_windows_2022_opt_in_required')
    require(args.exe.is_absolute() and args.exe.is_file(), 'absolute_existing_exe_required')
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
    powershell = system / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    require(powershell.is_file(), 'system_powershell_missing')
    tasklist = system / 'System32' / 'tasklist.exe'
    for image in ('msedge.exe', 'deskdive.exe', 'rustdive.exe'):
        running = subprocess.check_output([str(tasklist), '/fo', 'csv', '/nh', '/fi', 'imagename eq ' + image],
                                          env=env, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
        require(not any(line.lower().startswith(('"' + image + '",').encode('ascii'))
                        for line in running.splitlines()), 'preexisting_edge_or_dive_process')
    token = 'RD083-' + secrets.token_hex(12)
    title1, title2 = token + '-PAGE1', token + '-PAGE2'
    heading1, heading2 = token + ' heading one', token + ' heading two'
    link = token + ' follow link'
    page1, page2 = work / 'page1.html', work / 'page2.html'
    page1.write_text('<!doctype html><html><head><title>' + title1 + '</title></head><body><h1>' + heading1 + '</h1><a autofocus href="page2.html">' + link + '</a></body></html>', encoding='utf-8')
    page2.write_text('<!doctype html><html><head><title>' + title2 + '</title></head><body><h1>' + heading2 + '</h1><a href="page1.html">Return link</a></body></html>', encoding='utf-8')
    config = work / 'pilot.toml'
    config.write_text('version=2\n[routing]\nbrain="disabled"\nspeech="disabled"\ndecide="local"\nmotor="direct"\nverify="os"\n', encoding='utf-8')
    argv = [str(edge), '--user-data-dir=' + str(work / 'edge-profile'), '--no-first-run',
            '--no-default-browser-check', '--disable-extensions', '--disable-sync', '--disable-background-mode',
            '--disable-features=msEdgeStartupBoost', '--disable-background-networking', '--mute-audio',
            '--proxy-server=http://127.0.0.1:9', '--host-resolver-rules=MAP * ~NOTFOUND',
            '--new-window', page1.as_uri()]
    helpers = runpy.run_path(str(Path(__file__).with_name('rustdive_windows_smoke.py')))
    proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    cleanup_ok = False
    failure = None
    try:
        with ExitStack() as children:
            ready, state = wait_page(proc, title1, None, powershell, env, heading1, link, page1, True)
            hwnd = ready['hwnd']
            execution.update({'edge_pid': proc.pid, 'owned_hwnd': hwnd, 'normal_edge_window': True})
            observations.append({'stage': 'initial_page1', **state})
            client = helpers['Mcp'](children, [str(args.exe), 'mcp', '--headless', '--standalone',
                                    '--config', str(config), '--log', 'warn'], env)
            # Re-check link focus after MCP startup, immediately before production observe.
            owned(proc.pid, title1, hwnd)
            state = witness(powershell, env, hwnd, proc.pid, heading1, link, page1)
            owned(proc.pid, title1, hwnd)
            require(all(state.values()), 'anchor_not_focused_or_initial_page_changed')
            guarded_action(client, proc, hwnd, title1, ['Enter'], execution['actions'],
                           lambda: witness(powershell, env, hwnd, proc.pid, heading1, link, page1))
            _, state = wait_page(proc, title2, hwnd, powershell, env, heading2, link, page2, False)
            observations.append({'stage': 'arrived_page2', **state})
            guarded_action(client, proc, hwnd, title2, ['Alt', 'Left'], execution['actions'])
            _, state = wait_page(proc, title1, hwnd, powershell, env, heading1, link, page1, False)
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
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--scratch', required=True, type=Path)
    args = parser.parse_args()
    execution = {'case': 'RD-083', 'kind': 'Execution', 'pilot': True, 'actions': [], 'status': 'failed'}
    observations = []
    witness_record = {'case': 'RD-083', 'kind': 'Witness', 'pilot': True, 'observations': observations}
    root = None
    try:
        require(args.scratch.is_absolute() and args.scratch.is_dir(), 'absolute_existing_scratch_required')
        root = Path(tempfile.mkdtemp(prefix='rustdive-edge-rd083-', dir=args.scratch))
        run(args, execution, observations, root)
        execution['status'] = 'passed'
        witness_record['status'] = 'passed'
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
                      'actions': execution['actions'], 'observations': observations,
                      'owned_tree_cleanup_confirmed': execution.get('owned_tree_cleanup_confirmed')}), flush=True)
    return 0 if execution['status'] == 'passed' else 1


if __name__ == '__main__':
    sys.exit(main())
