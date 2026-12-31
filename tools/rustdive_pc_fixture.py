"""Disposable Windows benchmark target. Emits receipts only for actual button commands.

The parent must launch this process with a random --token and read newline JSON
from stdout. This script never sends input, accesses the network, or submits text.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sys
import time


def paint_color(index):
    return (24 + index * 9, 229 - index * 8, 40 + index * 7)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--token', required=True)
    p.add_argument('--background', action='store_true')
    p.add_argument('--paint-request', type=Path, help='read a disposable test paint index (0-20)')
    args = p.parse_args()
    if os.name != 'nt':
        p.error('Windows only')
    if not args.token.isalnum() or len(args.token) < 16:
        p.error('token must be at least 16 alphanumeric characters')
    u = C.WinDLL('user32', use_last_error=True)
    k = C.WinDLL('kernel32', use_last_error=True)
    LRESULT = C.c_ssize_t
    WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

    class WNDCLASS(C.Structure):
        _fields_ = [('style', W.UINT), ('lpfnWndProc', WNDPROC),
                    ('cbClsExtra', C.c_int), ('cbWndExtra', C.c_int),
                    ('hInstance', W.HINSTANCE), ('hIcon', W.HICON),
                    ('hCursor', W.HANDLE), ('hbrBackground', W.HANDLE),
                    ('lpszMenuName', W.LPCWSTR), ('lpszClassName', W.LPCWSTR)]

    def api(lib, name, restype, argtypes):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = restype, argtypes
        return fn

    instance = api(k, 'GetModuleHandleW', W.HMODULE, [W.LPCWSTR])(None)
    default = api(u, 'DefWindowProcW', LRESULT, [W.HWND, W.UINT, W.WPARAM, W.LPARAM])
    create = api(u, 'CreateWindowExW', W.HWND,
                 [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int,
                  C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID])
    api(u, 'RegisterClassW', W.ATOM, [C.POINTER(WNDCLASS)])
    api(u, 'ShowWindow', W.BOOL, [W.HWND, C.c_int])
    api(u, 'SetForegroundWindow', W.BOOL, [W.HWND])
    api(u, 'GetMessageW', W.BOOL, [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT])
    api(u, 'TranslateMessage', W.BOOL, [C.POINTER(W.MSG)])
    api(u, 'DispatchMessageW', LRESULT, [C.POINTER(W.MSG)])
    api(u, 'PostQuitMessage', None, [C.c_int])
    api(u, 'DestroyWindow', W.BOOL, [W.HWND])
    if args.paint_request:
        if not args.paint_request.is_absolute() or not args.paint_request.parent.is_dir():
            p.error('paint request must be in an absolute disposable directory')
        g = C.WinDLL('gdi32', use_last_error=True)
        api(g, 'CreateSolidBrush', W.HANDLE, [W.DWORD])
        api(g, 'DeleteObject', W.BOOL, [W.HANDLE])
        api(u, 'FillRect', C.c_int, [W.HDC, C.POINTER(W.RECT), W.HANDLE])
        api(u, 'GetClientRect', W.BOOL, [W.HWND, C.POINTER(W.RECT)])
        api(u, 'InvalidateRect', W.BOOL, [W.HWND, C.POINTER(W.RECT), W.BOOL])
        api(u, 'SetTimer', C.c_size_t, [W.HWND, C.c_size_t, W.UINT, W.LPVOID])
        api(u, 'SetFocus', W.HWND, [W.HWND])
        api(u, 'GetForegroundWindow', W.HWND, [])

        class PaintStruct(C.Structure):
            _fields_ = [('hdc', W.HDC), ('erase', W.BOOL), ('rect', W.RECT),
                        ('restore', W.BOOL), ('update', W.BOOL), ('reserved', C.c_byte * 32)]

        api(u, 'BeginPaint', W.HDC, [W.HWND, C.POINTER(PaintStruct)])
        api(u, 'EndPaint', W.BOOL, [W.HWND, C.POINTER(PaintStruct)])
    buttons = {}
    count = 0
    paint_index, emitted_paint, switched = 0, 0, False

    def emit(kind, **fields):
        print(json.dumps(dict(event=kind, token=args.token, pid=os.getpid(),
                              monotonic_ns=time.perf_counter_ns(), **fields)), flush=True)

    @WNDPROC
    def proc(hwnd, msg, wp, lp):
        nonlocal count, paint_index, emitted_paint, switched
        if args.paint_request and msg == 0x0113 and wp == 1:
            try:
                with args.paint_request.open('rb') as f:
                    requested = f.read(7)
                if requested.isdigit() and paint_index < int(requested) <= 20:
                    paint_index = int(requested)
                    u.InvalidateRect(hwnd, None, False)
                if requested == b'switch' and not switched and u.GetForegroundWindow() == hwnd:
                    switched = True
                    second_title = title + ' switch'
                    second = create(0, cls, second_title, 0x00CF0000, 160, 160, 500, 210,
                                    None, None, instance, None)
                    if second:
                        u.ShowWindow(second, 1)
                        u.SetForegroundWindow(second)
                        emit('switched', hwnd=int(second), title=second_title)
            except OSError:
                pass
            return 0
        if args.paint_request and msg == 0x000F:
            ps, rect = PaintStruct(), W.RECT()
            dc = u.BeginPaint(hwnd, C.byref(ps))
            r, g1, b = paint_color(paint_index)
            brush = g.CreateSolidBrush(r | (g1 << 8) | (b << 16))
            painted = bool(dc and brush and u.GetClientRect(hwnd, C.byref(rect))
                           and u.FillRect(dc, C.byref(rect), brush))
            if brush:
                g.DeleteObject(brush)
            u.EndPaint(hwnd, C.byref(ps))
            if painted and paint_index != emitted_paint:
                emitted_paint = paint_index
                emit('painted', hwnd=int(hwnd), paint=paint_index)
            return 0
        button_id = wp & 0xffff
        if msg == 0x0111 and (wp >> 16) == 0 and buttons.get(button_id) == lp:
            count += 1
            emit('marker_clicked', hwnd=int(hwnd), button_hwnd=int(lp), button_id=button_id, count=count)
            # Change an independent visible postcondition, not the clicked node's identity.
            u.SetWindowTextW(status, f'Local actions: {count}')
            return 0
        if msg == 0x0010:
            u.DestroyWindow(hwnd)
            return 0
        if msg == 0x0002:
            u.PostQuitMessage(0)
            return 0
        return default(hwnd, msg, wp, lp)

    cls = 'RustDiveFixture_' + args.token
    wc = WNDCLASS(0, proc, 0, 0, instance, None, None, W.HANDLE(6), None, cls)
    if not u.RegisterClassW(C.byref(wc)):
        raise C.WinError(C.get_last_error())
    title = 'RustDive benchmark fixture ' + args.token
    hwnd = create(0, cls, title, 0x00CF0000, 100, 100, 640, 240,
                  None, None, instance, None)
    if not hwnd:
        raise C.WinError(C.get_last_error())
    for index, name in enumerate(('Zoom in', 'Zoom out'), 1001):
        button = create(0, 'Button', name, 0x50010000,
                        30 + 220 * (index - 1001), 35, 200, 45,
                        hwnd, W.HMENU(index), instance, None)
        if not button:
            raise C.WinError(C.get_last_error())
        buttons[index] = button
    status = create(0, 'Static', 'Local actions: 0', 0x50000000, 30, 110, 200, 35,
                    hwnd, None, instance, None)
    if not status:
        raise C.WinError(C.get_last_error())
    api(u, 'SetWindowTextW', W.BOOL, [W.HWND, W.LPCWSTR])
    u.ShowWindow(hwnd, 4 if args.background else 1)
    if not args.background:
        # Request focus only for this process's own top-level window. The OS may refuse.
        u.SetForegroundWindow(hwnd)
    if args.paint_request:
        if not args.background:
            # Focus an ordinary owned control; do not simulate key or mouse input.
            u.SetFocus(buttons[1001])
        if not u.SetTimer(hwnd, 1, 30, None):
            raise C.WinError(C.get_last_error())
    emit('ready', hwnd=int(hwnd), buttons=buttons, title=title)
    message = W.MSG()
    while True:
        result = u.GetMessageW(C.byref(message), None, 0, 0)
        if result == -1:
            raise C.WinError(C.get_last_error())
        if result == 0:
            break
        u.TranslateMessage(C.byref(message))
        u.DispatchMessageW(C.byref(message))


if __name__ == '__main__':
    main()
