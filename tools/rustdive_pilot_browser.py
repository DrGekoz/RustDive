"""Identity and launch policy for the three disposable Windows browser pilots only."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
from urllib.parse import urlsplit


BROWSERS = ('edge', 'opera-gx')
GX_PRODUCT = 'Opera GX Internet Browser'
GX_COMPANY = 'Opera Software'
GX_VERSION = re.compile(r'[0-9]{1,5}(?:\.[0-9]{1,5}){3}')
NO_TASKS = b'INFO: No tasks are running which match the specified criteria.'


class Refusal(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def add_browser_argument(parser):
    parser.add_argument('--browser', choices=BROWSERS, default='edge')


def case_fields(browser, canonical):
    require(browser in BROWSERS, 'unsupported_pilot_browser')
    require(canonical in ('RD-083', 'RD-086', 'RD-089'), 'unsupported_browser_pilot_case')
    if browser == 'edge':
        return {'case': canonical}
    return {'case': 'GX-' + canonical.removeprefix('RD-'), 'browser': browser,
            'app': GX_PRODUCT, 'canonical_case': False}


def browser_reason(browser, edge_reason, gx_reason):
    return edge_reason if browser == 'edge' else gx_reason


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


def gx_install_root(localappdata):
    require(localappdata is not None and Path(localappdata).is_absolute(), 'absolute_localappdata_required')
    return Path(localappdata) / 'Programs' / 'Opera GX'


def version_identity(path):
    """Read exact PE product and company strings in every declared translation."""
    version = C.WinDLL('version', use_last_error=True)
    size = version.GetFileVersionInfoSizeW
    size.argtypes, size.restype = (W.LPCWSTR, C.POINTER(W.DWORD)), W.DWORD
    load = version.GetFileVersionInfoW
    load.argtypes, load.restype = (W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID), W.BOOL
    query = version.VerQueryValueW
    query.argtypes = (W.LPCVOID, W.LPCWSTR, C.POINTER(W.LPVOID), C.POINTER(W.UINT))
    query.restype = W.BOOL
    capacity = size(str(path), C.byref(W.DWORD()))
    require(0 < capacity <= 2 * 1024 * 1024, 'gx_version_resource_unavailable')
    buf = C.create_string_buffer(capacity)
    require(load(str(path), 0, capacity, buf), 'gx_version_resource_read_failed')
    value, length = W.LPVOID(), W.UINT()

    def lookup(name):
        require(query(buf, name, C.byref(value), C.byref(length)) and value.value and length.value,
                'gx_version_identity_missing')

    lookup(r'\VarFileInfo\Translation')
    require(length.value % 4 == 0 and 0 < length.value <= 128, 'gx_invalid_pe_translations')
    words = (W.WORD * (length.value // 2)).from_address(value.value)
    translations = [(words[i], words[i + 1]) for i in range(0, len(words), 2)]
    identities = set()
    for lang, codepage in translations:
        fields = []
        for key in ('ProductName', 'CompanyName', 'ProductVersion'):
            lookup(f'\\StringFileInfo\\{lang:04x}{codepage:04x}\\{key}')
            require(length.value <= 256, 'gx_invalid_pe_identity_string')
            fields.append(C.wstring_at(value.value, length.value).removesuffix('\0'))
        identities.add(tuple(fields))
    require(len(identities) == 1, 'gx_ambiguous_pe_identity')
    return identities.pop()


def opera_gx_identity(path, localappdata, read_identity=version_identity):
    """Accept only direct or one versioned opera.exe under the GX install root."""
    root = gx_install_root(localappdata)
    path = Path(path)
    require(path.is_absolute() and path.is_relative_to(root), 'gx_path_outside_vendor_install')
    parts = path.relative_to(root).parts
    require(path.name.lower() == 'opera.exe' and (len(parts) == 1 or
            (len(parts) == 2 and GX_VERSION.fullmatch(parts[0]))), 'gx_not_vendor_browser_image')
    require(path.is_file(), 'gx_browser_image_missing')
    # Do not let a junction/symlink turn an approved path into a different install.
    resolved = path.resolve(strict=True)
    require(resolved == Path(localappdata).resolve(strict=True).joinpath('Programs', 'Opera GX', *parts),
            'gx_path_escapes_vendor_install')
    product, company, version = read_identity(resolved)
    require((product, company) == (GX_PRODUCT, GX_COMPANY) and GX_VERSION.fullmatch(version),
            'gx_product_identity_mismatch')
    require(len(parts) == 1 or parts[0] == version, 'gx_version_directory_mismatch')
    return resolved, version


def resolve_browser(browser, env, read_identity=version_identity):
    require(browser in BROWSERS, 'unsupported_pilot_browser')
    if browser == 'edge':
        return edge_binary(), None
    localappdata = env.get('LOCALAPPDATA')
    root = gx_install_root(localappdata)
    require(root.is_dir(), 'trusted_localappdata_opera_gx_not_found')
    # Prefer the actual versioned image over a top-level launcher or handoff.
    versions = [child for child in root.iterdir() if GX_VERSION.fullmatch(child.name)
                and (child / 'opera.exe').is_file()]
    if versions:
        newest = max(versions, key=lambda child: tuple(map(int, child.name.split('.'))))
        candidate = newest / 'opera.exe'
    else:
        candidate = root / 'opera.exe'
    return opera_gx_identity(candidate, localappdata, read_identity)


def ensure_no_existing_processes(system32, env, browser, reason):
    image = 'msedge.exe' if browser == 'edge' else 'opera.exe'
    for name in (image, 'deskdive.exe', 'rustdive.exe'):
        result = subprocess.check_output([str(system32 / 'tasklist.exe'), '/fo', 'csv', '/nh',
                                          '/fi', 'imagename eq ' + name], env=env, timeout=6,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
        require([line.strip() for line in result.splitlines() if line.strip()] == [NO_TASKS], reason)


def browser_command(browser, executable, profile, url, *, tab=False, inventory=False):
    require(browser in BROWSERS, 'unsupported_pilot_browser')
    require(profile.is_absolute() and not profile.exists() and not profile.is_symlink(), 'new_browser_profile_required')
    parsed = urlsplit(url)
    loopback = (parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port
                and parsed.netloc == f'127.0.0.1:{parsed.port}' and not parsed.fragment)
    require(loopback or (browser == 'edge' and parsed.scheme == 'file' and not parsed.netloc),
            'pilot_requires_local_fixture')
    argv = [str(executable), '--user-data-dir=' + str(profile), '--no-first-run',
            '--no-default-browser-check', '--disable-extensions', '--disable-sync']
    if tab or browser == 'opera-gx':
        argv.append('--disable-signin')
    argv.append('--disable-background-mode')
    if browser == 'edge':
        argv.append('--disable-features=msEdgeStartupBoost')
    argv.append('--disable-background-networking')
    if tab or browser == 'opera-gx':
        argv.append('--disable-quic')
    argv += ['--mute-audio', '--proxy-server=http://127.0.0.1:9',
             '--host-resolver-rules=MAP * ~NOTFOUND' + (', EXCLUDE 127.0.0.1' if loopback or tab else '')]
    if inventory:
        require(tab and loopback, 'inventory_requires_loopback_fixture')
        argv += ['--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0']
    return argv + ['--new-window', url]


def process_image(pid):
    kernel = C.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (W.DWORD, W.BOOL, W.DWORD)
    kernel.OpenProcess.restype = W.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
    kernel.QueryFullProcessImageNameW.restype = W.BOOL
    kernel.CloseHandle.argtypes = (W.HANDLE,)
    kernel.CloseHandle.restype = W.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    require(handle, 'owned_browser_process_open_failed')
    try:
        text = C.create_unicode_buffer(32768)
        size = W.DWORD(len(text))
        require(kernel.QueryFullProcessImageNameW(handle, 0, text, C.byref(size)) and size.value,
                'owned_browser_image_query_failed')
        return Path(text.value)
    finally:
        kernel.CloseHandle(handle)


def owned_profile_ready(proc, executable, profile, browser, read_image=process_image):
    """Never follow a launcher handoff or admit input without the selected image."""
    require(proc.poll() is None and read_image(proc.pid) == executable and proc.poll() is None,
            'owned_browser_image_changed_or_process_exited')
    if browser == 'edge':
        return True
    # GX must have actually initialized the requested disposable profile, not
    # just accepted the launch arguments. No read of any personal profile.
    marker = profile / 'Local State'
    if not marker.is_file():
        return False
    require(marker.resolve(strict=True) == marker, 'gx_profile_escapes_disposable_root')
    return True


def request_owned_close(proc, hwnd):
    """Give the exact owned top-level window a chance to flush its profile."""
    if not hwnd or proc.poll() is not None:
        return
    user = C.WinDLL('user32', use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = (W.HWND, C.POINTER(W.DWORD))
    user.GetWindowThreadProcessId.restype = W.DWORD
    user.PostMessageW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    user.PostMessageW.restype = W.BOOL
    pid = W.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, C.byref(pid)) or pid.value != proc.pid or proc.poll() is not None:
        return
    if user.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE, not keyboard or foreground activation
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            pass


def remove_owned_work(root, diagnostic=None):
    """Remove only the pilot-created work tree after the owned process exits."""
    work = root / 'work'
    require(root.is_absolute() and root.resolve(strict=True) == root and
            work.resolve(strict=True) == work and work.is_dir(), 'disposable_work_identity_changed')

    def fix_readonly(operation, failed_path, error):
        path = Path(failed_path)
        if not isinstance(error[1], PermissionError) or not path.is_relative_to(work):
            raise error[1]
        info = path.lstat()
        attrs = getattr(info, 'st_file_attributes', 0)
        if diagnostic is not None:
            diagnostic.update(os_error=getattr(error[1], 'winerror', None), operation=operation.__name__,
                              attributes=attrs, depth=len(path.relative_to(work).parts),
                              name=path.name if re.fullmatch(r'[A-Za-z_ ]{1,36}', path.name) else None)
        is_owned_node = stat.S_ISREG(info.st_mode) or (operation.__name__ == 'rmdir' and stat.S_ISDIR(info.st_mode))
        if (path == work or path.resolve(strict=True) != path or not is_owned_node or
                attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or not attrs & stat.FILE_ATTRIBUTE_READONLY):
            raise error[1]
        path.chmod(info.st_mode | stat.S_IWRITE)
        operation(path)

    # A closed Chromium child can still have a handle draining on Windows.
    # Never waive the cleanup requirement or broaden deletion beyond work.
    for delay in (.15, .35, .7, 1.4, None):
        try:
            shutil.rmtree(work, onerror=fix_readonly)
            return
        except PermissionError as exc:
            if delay is None:
                raise Refusal('owned_work_cleanup_denied_' + str(getattr(exc, 'winerror', 0))) from None
            time.sleep(delay)
