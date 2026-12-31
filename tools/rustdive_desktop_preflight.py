"""Check if a Windows test environment can host RustDive's native-owner smoke.

This reports OS capability and (when requested) the foreground of an owned
fixture. It never captures pixels, invokes a driver, sends input, switches
Windows desktops or counts as a real application task. A successful preflight
is necessary, not sufficient, for the foreground-bound acceptance run.
"""
import argparse
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
from queue import Empty
import runpy
import secrets
from subprocess import TimeoutExpired
import sys


def bind(dll, name, restype, *argtypes):
    func = getattr(dll, name)
    func.restype, func.argtypes = restype, argtypes
    return func


def inspect_desktop():
    user = C.WinDLL('user32', use_last_error=True)
    kernel = C.WinDLL('kernel32', use_last_error=True)
    active_console = bind(kernel, 'WTSGetActiveConsoleSessionId', W.DWORD)
    session_for = bind(kernel, 'ProcessIdToSessionId', W.BOOL, W.DWORD, C.POINTER(W.DWORD))
    thread_id = bind(kernel, 'GetCurrentThreadId', W.DWORD)
    thread_desktop = bind(user, 'GetThreadDesktop', W.HANDLE, W.DWORD)
    open_input = bind(user, 'OpenInputDesktop', W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
    close_desktop = bind(user, 'CloseDesktop', W.BOOL, W.HANDLE)
    foreground = bind(user, 'GetForegroundWindow', W.HWND)
    object_info = bind(user, 'GetUserObjectInformationW', W.BOOL, W.HANDLE, C.c_int,
                       W.LPVOID, W.DWORD, C.POINTER(W.DWORD))

    def desktop_name(handle):
        if not handle:
            return None
        name, needed = C.create_unicode_buffer(256), W.DWORD()
        return name.value if object_info(handle, 2, name, C.sizeof(name), C.byref(needed)) else None

    session = W.DWORD()
    process_session = session.value if session_for(os.getpid(), C.byref(session)) else None
    console_session = active_console()
    input_desk = open_input(0, False, 0x0001)  # DESKTOP_READOBJECTS, not switch access.
    input_error = None if input_desk else C.get_last_error()
    try:
        caller_desk = desktop_name(thread_desktop(thread_id()))
        input_name = desktop_name(input_desk)
        return {'windows_build': sys.getwindowsversion().build, 'process_session': process_session,
                'console_session': None if console_session == 0xFFFFFFFF else console_session,
                'input_desktop_readable': bool(input_desk), 'input_desktop_open_error': input_error,
                'thread_matches_input_desktop_name': bool(caller_desk and caller_desk == input_name),
                'foreground_exists': bool(foreground())}
    finally:
        if input_desk and not close_desktop(input_desk):
            raise C.WinError(C.get_last_error())


def probe_owned_foreground():
    allowed = {'SYSTEMROOT', 'WINDIR', 'PATH', 'USERPROFILE', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    token = secrets.token_hex(12)
    helper = runpy.run_path(str(Path(__file__).with_name('rustdive_windows_smoke.py')))
    fixture = str(Path(__file__).with_name('rustdive_pc_fixture.py'))
    with ExitStack() as children:
        child = helper['Child'](children, [sys.executable, '-I', '-B', fixture, '--token', token], env)
        ready = child.receive(8)
        if (ready.get('event') != 'ready' or ready.get('token') != token
                or ready.get('pid') != child.proc.pid or not ready.get('hwnd')):
            raise RuntimeError('owned fixture did not report its identity')
        try:
            helper['owned_target'](ready, wait_s=2)
        except RuntimeError:
            return False
        return child.proc.poll() is None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe-owned-foreground', action='store_true',
                        help='launch and close a disposable fixture that requests normal Windows foreground')
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('a Windows process is required')
    data = inspect_desktop()
    data['scope'] = 'OS preflight only; no desktop tasks and no input'
    data['owned_foreground'] = None
    data['owned_probe_error'] = None
    if args.probe_owned_foreground:
        if not data['input_desktop_readable'] or not data['thread_matches_input_desktop_name']:
            data['owned_probe_error'] = 'process is not on the readable input desktop'
        else:
            try:
                data['owned_foreground'] = probe_owned_foreground()
                if not data['owned_foreground']:
                    data['owned_probe_error'] = 'Windows did not grant foreground to the owned fixture'
            except (OSError, ValueError, RuntimeError, Empty, TimeoutExpired) as error:
                data['owned_probe_error'] = type(error).__name__
    print(json.dumps(data, sort_keys=True), flush=True)
    return int(args.probe_owned_foreground and data['owned_foreground'] is not True)


if __name__ == '__main__':
    sys.exit(main())
