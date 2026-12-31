"""Qualify an idle, non-default VB-CABLE with Core Audio; never start a stream."""
from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
import json
import sys
import uuid

CAPTURE = 'CABLE Output (VB-Audio Virtual Cable)'
RENDER = 'CABLE Input (VB-Audio Virtual Cable)'
ALIASES = {CAPTURE, RENDER, 'CABLE In 16ch (VB-Audio Virtual Cable)'}


class Refused(RuntimeError):
    pass


def require(ok, code):
    if not ok:
        raise Refused(code)


class Guid(C.Structure):
    _fields_ = [('raw', C.c_ubyte * 16)]


def guid(value):
    return Guid.from_buffer_copy(uuid.UUID(value).bytes_le)


class PropertyKey(C.Structure):
    _fields_ = [('fmtid', Guid), ('pid', W.DWORD)]


class PropertyVariant(C.Structure):
    # PROPV's union starts after vt + three WORDs. The extra union space
    # accommodates Windows' 64-bit counted-pointer members.
    _fields_ = [('vt', W.WORD), ('reserved', W.WORD * 3),
                ('pointer', C.c_void_p), ('union_tail', C.c_void_p)]


P = C.c_void_p
PP = C.POINTER(P)
PG = C.POINTER(Guid)
IID_ENUMERATOR = guid('a95664d2-9614-4f35-a746-de8db63617e6')
CLSID_ENUMERATOR = guid('bcde0395-e52f-467c-8e3d-c4579291692e')
IID_MANAGER = guid('77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f')
IID_SESSION2 = guid('bfb7ff88-7239-4fc9-8fa2-07c950be9c6d')
KEY_NAME = PropertyKey(guid('a45c254e-df1c-4efd-8020-67d146a850e0'), 14)


def method(ptr, slot, result, *types):
    require(bool(ptr), 'core_audio_null_interface')
    table = C.cast(ptr, C.POINTER(C.POINTER(P))).contents
    return C.WINFUNCTYPE(result, P, *types)(table[slot])


def release(ptr):
    if ptr:
        method(ptr, 2, W.ULONG)(ptr)


def check(hr, op):
    require(hr >= 0, f'{op}_failed_0x{hr & 0xffffffff:08x}')


def acquire(stack, ptr, slot, op, types, *args):
    value = P()
    check(method(ptr, slot, C.c_long, *types, PP)(ptr, *args, C.byref(value)), op)
    require(bool(value), op + '_null')
    stack.callback(release, value)
    return value


@contextmanager
def core_audio():
    require(sys.platform == 'win32' and C.sizeof(P) == 8, '64_bit_windows_required')
    ole = C.WinDLL('ole32')
    ole.CoInitializeEx.argtypes, ole.CoInitializeEx.restype = (P, W.DWORD), C.c_long
    ole.CoCreateInstance.argtypes, ole.CoCreateInstance.restype = (PG, P, W.DWORD, PG, PP), C.c_long
    ole.CoTaskMemFree.argtypes, ole.CoTaskMemFree.restype = (P,), None
    ole.PropVariantClear.argtypes, ole.PropVariantClear.restype = (C.POINTER(PropertyVariant),), C.c_long
    check(ole.CoInitializeEx(None, 0), 'core_audio_initialize_mta')
    try:
        with ExitStack() as stack:
            enumerator = P()
            check(ole.CoCreateInstance(C.byref(CLSID_ENUMERATOR), None, 1, C.byref(IID_ENUMERATOR),
                                       C.byref(enumerator)), 'core_audio_enumerator')
            stack.callback(release, enumerator)
            yield ole, enumerator
    finally:
        ole.CoUninitialize()


def device_id(ole, device):
    identity = P()
    check(method(device, 5, C.c_long, PP)(device, C.byref(identity)), 'endpoint_id')
    try:
        require(bool(identity), 'endpoint_id_null')
        return C.wstring_at(identity).casefold()
    finally:
        ole.CoTaskMemFree(identity)


def friendly_name(ole, device):
    with ExitStack() as stack:
        store = acquire(stack, device, 4, 'endpoint_properties', (W.DWORD,), 0)
        value = PropertyVariant()
        check(method(store, 5, C.c_long, C.POINTER(PropertyKey), C.POINTER(PropertyVariant))(
            store, C.byref(KEY_NAME), C.byref(value)), 'endpoint_name')
        try:
            require(value.vt == 31 and value.pointer, 'endpoint_name_type')  # VT_LPWSTR
            return C.wstring_at(value.pointer)
        finally:
            ole.PropVariantClear(C.byref(value))


def active_session_pids(device):
    with ExitStack() as stack:
        manager = acquire(stack, device, 3, 'session_manager', (PG, W.DWORD, P), C.byref(IID_MANAGER), 1, None)
        sessions = acquire(stack, manager, 5, 'session_enumerator', ())
        count = C.c_int()
        check(method(sessions, 3, C.c_long, C.POINTER(C.c_int))(sessions, C.byref(count)), 'session_count')
        require(0 <= count.value <= 256, 'unexpected_session_count')
        active = []
        for index in range(count.value):
            session = acquire(stack, sessions, 4, 'get_session', (C.c_int,), index)
            state = C.c_int()
            check(method(session, 3, C.c_long, C.POINTER(C.c_int))(session, C.byref(state)), 'session_state')
            require(state.value in (0, 1, 2), 'unrecognized_session_state')
            if state.value == 1:  # AudioSessionStateActive
                extended = acquire(stack, session, 0, 'session_control2', (PG,), C.byref(IID_SESSION2))
                pid = W.DWORD()
                hr = method(extended, 14, C.c_long, C.POINTER(W.DWORD))(extended, C.byref(pid))
                require(hr == 0 and pid.value > 0, 'ambiguous_active_session_owner')
                active.append(pid.value)
        return active


def qualify(capture_pid=None):
    """Return only the matched virtual endpoint identity; fail closed on any uncertainty."""
    require(capture_pid is None or type(capture_pid) is int and capture_pid > 0, 'invalid_owned_pid')
    with core_audio() as (ole, enumerator), ExitStack() as stack:
        defaults = set()
        owned = {}
        for flow in (0, 1):  # eRender, eCapture
            for role in (0, 1, 2):  # eConsole, eMultimedia, eCommunications
                default = P()
                hr = method(enumerator, 4, C.c_long, C.c_int, C.c_int, PP)(enumerator, flow, role, C.byref(default))
                if hr & 0xffffffff == 0x80070490:  # E_NOTFOUND
                    continue
                check(hr, 'default_endpoint')
                stack.callback(release, default)
                defaults.add(device_id(ole, default))
            endpoints = acquire(stack, enumerator, 3, 'active_endpoints', (C.c_int, W.DWORD), flow, 1)
            count = W.UINT()
            check(method(endpoints, 3, C.c_long, C.POINTER(W.UINT))(endpoints, C.byref(count)), 'endpoint_count')
            require(count.value <= 256, 'unexpected_endpoint_count')
            for index in range(count.value):
                device = acquire(stack, endpoints, 4, 'endpoint', (W.UINT,), index)
                name = friendly_name(ole, device)
                if 'vb-audio virtual cable' not in name.casefold():
                    continue
                require(name in ALIASES and name not in owned, 'unreviewed_or_ambiguous_cable_endpoint')
                require((flow == 1) == (name == CAPTURE), 'virtual_endpoint_flow_mismatch')
                owned[name] = (device, device_id(ole, device))
        require({CAPTURE, RENDER}.issubset(owned), 'expected_virtual_endpoint_pair_missing')
        require(not any(ident in defaults for _, ident in owned.values()), 'cable_configured_as_default_device')
        counts = {}
        for name, (device, _) in owned.items():
            pids = active_session_pids(device)
            require(not pids or name == CAPTURE and capture_pid is not None and set(pids) == {capture_pid},
                    'virtual_cable_in_use')
            counts[name] = len(pids)
        return {'capture_id': 'wasapi:' + owned[CAPTURE][1], 'render_id': owned[RENDER][1],
                'non_default_for_all_roles': True, 'active_session_counts': counts}


if __name__ == '__main__':
    try:
        state = qualify()
    except (OSError, Refused) as error:
        print(json.dumps({'admitted': False, 'reason': str(error)}), flush=True)
        raise SystemExit(1) from None
    print(json.dumps({'admitted': True, 'non_default_for_all_roles': state['non_default_for_all_roles'],
                      'active_session_count': sum(state['active_session_counts'].values()),
                      'reviewed_alias_count': len(state['active_session_counts'])}), flush=True)
