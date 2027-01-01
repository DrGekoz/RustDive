"""Windows visible-slot routing for local RustDive integrations.

The Lemonade adapter here is deliberately read-only. Its WebView generally
exposes the terminal transport edit, not the agent's editable draft. An editor
adapter must independently attest to actual agent-editor state before it can
implement the staging contract below.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Protocol


class Blocked(RuntimeError):
    """A content-free refusal. An uncertain type attempt must never be replayed."""


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def valid(self):
        return (all(type(v) is int for v in (self.x, self.y, self.w, self.h))
                and abs(self.x) <= 131072 and abs(self.y) <= 131072
                and 0 < self.w <= 32768 and 0 < self.h <= 32768)

    @property
    def right(self):
        return self.x + self.w

    @property
    def bottom(self):
        return self.y + self.h

    def contains(self, other):
        return (self.x <= other.x and self.y <= other.y
                and self.right >= other.right and self.bottom >= other.bottom)

    def overlaps(self, other):
        return (max(self.x, other.x) < min(self.right, other.right)
                and max(self.y, other.y) < min(self.bottom, other.bottom))

    def center(self):
        return (self.x + self.w // 2, self.y + self.h // 2)


def rect(raw):
    if not isinstance(raw, dict) or not {'x', 'y', 'w', 'h'}.issubset(raw):
        raise Blocked('invalid_cell_geometry')
    out = Rect(*(raw[k] for k in ('x', 'y', 'w', 'h')))
    if not out.valid():
        raise Blocked('invalid_cell_geometry')
    return out


@dataclass(frozen=True)
class Cell:
    key: str  # Stable within its certified workspace epoch, not a title or visual order.
    rect: Rect
    terminal: bool  # Potential terminal; never by itself an attestation of draft capability.


@dataclass(frozen=True)
class GridSnapshot:
    window: tuple[str, int, int, int]  # Canonical process image, PID, HWND, process start.
    revision: str  # Host-issued workspace/layout lifetime, not a titled tab or a guessed number.
    bounds: Rect
    cells: tuple[Cell, ...]


@dataclass(frozen=True)
class StageObservation:
    grid: GridSnapshot
    foreground: bool
    focused_editor: str | None
    draft_editor_attested: bool
    value: str | None  # An independent agent-editor value; a PTY's proxy/textarea does not count.
    submissions: int | None


class StageHost(Protocol):
    """Trusted local adapter only, not claims accepted from a model or input JSON.

    The host must allow click only on the same currently foreground window and
    unchanged cell at the dispatch edge. type_literal must atomically target
    (or otherwise fence every input unit to) the bound agent editor, honor
    interruption/physical takeover, and never commit or retry the draft.
    """
    def inspect(self) -> StageObservation: ...
    def click(self, expected: StageObservation, cell: Cell) -> None: ...
    def type_literal(self, expected: StageObservation, cell: Cell, text: str) -> None: ...


WORDS = tuple('one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen'.split())


def ordinal(selector):
    m = re.fullmatch(r'agent ([1-9]|1[0-6]|[a-z]+)', selector, re.I | re.ASCII) if isinstance(selector, str) and len(selector) <= 20 else None
    if not m or (not m[1].isdigit() and m[1].lower() not in WORDS):
        raise Blocked('invalid_agent_selector')
    return int(m[1]) if m[1].isdigit() else WORDS.index(m[1].lower()) + 1


def ordered(grid, shape):
    if (not isinstance(shape, tuple) or len(shape) != 2 or any(type(d) is not int for d in shape)):
        raise Blocked('unsupported_grid_shape')
    rows, columns = shape
    n = rows * columns
    if not 1 <= n <= 16 or not 1 <= rows <= 16 or not 1 <= columns <= 16:
        raise Blocked('unsupported_grid_shape')
    if len(grid.cells) != n or not grid.bounds.valid():
        raise Blocked('incomplete_grid')
    seen = set()
    for i, c in enumerate(grid.cells):
        if (not c.key or c.key in seen or type(c.terminal) is not bool or not c.rect.valid()
                or not grid.bounds.contains(c.rect) or min(c.rect.w, c.rect.h) < 32
                or any(c.rect.overlaps(old.rect) for old in grid.cells[:i])):
            raise Blocked('ambiguous_grid')
        seen.add(c.key)
    vertical = sorted(grid.cells, key=lambda c: (c.rect.y, c.rect.x))
    bands = [sorted(vertical[i:i+columns], key=lambda c: c.rect.x) for i in range(0, n, columns)]
    # Small scrollbars/header margins differ between a terminal and an embedded
    # document. Do not merge rows or infer a hidden cell from a missing slot.
    row_tolerance = 16
    for i, band in enumerate(bands):
        if max(c.rect.y for c in band) - min(c.rect.y for c in band) > row_tolerance:
            raise Blocked('ambiguous_grid_rows')
        if any(a.rect.right > b.rect.x for a, b in zip(band, band[1:])):
            raise Blocked('ambiguous_grid_columns')
        if i and (max(c.rect.bottom for c in bands[i-1]) > min(c.rect.y for c in band)
                  or any(abs(c.rect.x - first.rect.x) > row_tolerance
                         for c, first in zip(band, bands[0]))):
            raise Blocked('ambiguous_grid_columns')
    return tuple(c for band in bands for c in band)


def resolve(grid, selector, shape):
    wanted = ordinal(selector)
    cells = ordered(grid, shape)
    if wanted > len(cells):
        raise Blocked('agent_slot_absent')
    cell = cells[wanted-1]
    if not cell.terminal:
        raise Blocked('not_a_terminal_slot')
    return cell


def same_grid(a, b):
    return ((a.window, a.revision, a.bounds) == (b.window, b.revision, b.bounds)
            and sorted(a.cells, key=lambda c: c.key) == sorted(b.cells, key=lambda c: c.key))


def validate_literal(text):
    if (not isinstance(text, str) or not 0 < len(text) <= 4096 or not text.strip()
            or any(not ' ' <= char <= '~' for char in text)):
        raise Blocked('not_a_staging_literal')
    return text  # Do not trim, reformat, insert a newline, or generate special keys.


def stage_reviewed(host: StageHost, reviewed_grid, selector, shape, reviewed_text):
    text = validate_literal(reviewed_text)
    cell = resolve(reviewed_grid, selector, shape)
    before = host.inspect()
    if not (before.foreground is True and same_grid(reviewed_grid, before.grid)
            and type(before.submissions) is int and before.submissions >= 0):
        raise Blocked('reviewed_grid_no_longer_current')
    host.click(before, cell)
    selected = host.inspect()
    if not (selected.foreground is True and same_grid(before.grid, selected.grid)
            and selected.focused_editor == cell.key and selected.draft_editor_attested is True
            and selected.value == '' and selected.submissions == before.submissions):
        raise Blocked('destination_not_verified')
    # The adapter, not the external request, owns the final in-pane fence.
    host.type_literal(selected, cell, text)
    delivered = host.inspect()
    if not (delivered.foreground is True and same_grid(selected.grid, delivered.grid)
            and delivered.focused_editor == cell.key and delivered.draft_editor_attested is True
            and delivered.value == text and delivered.submissions == before.submissions):
        raise Blocked('dispatch_not_verified')
    return {'state': 'staged', 'ordinal': ordinal(selector), 'submitted': False}


def lemonade_projection(raw, identity, shape):
    """Document + terminal transport geometry from the observed Lemonade 2.8 UI.

    Accessibility node indices are valid for this read only. A projection does
    not produce an editor attestation or an actionable focus target.
    """
    _image, pid, hwnd, _start = identity
    if (raw.get('pid') != pid or raw.get('window_id') != hwnd or raw.get('elements_complete') is not True
            or raw.get('truncated') is not False or raw.get('degraded')):
        raise Blocked('incomplete_lemonade_observation')
    elements = raw.get('elements')
    snap = raw.get('snapshot_id')
    if (not isinstance(elements, list) or len(elements) > 240 or raw.get('returned_element_count') != len(elements)
            or not isinstance(snap, str) or not re.fullmatch(r's[0-9a-f]{8}', snap)):
        raise Blocked('incomplete_lemonade_observation')
    by_id = {}
    for node in elements:
        if not isinstance(node, dict):
            raise Blocked('invalid_lemonade_node')
        i = node.get('element_index')
        if type(i) is not int or not 0 <= i < 4096 or i in by_id:
            raise Blocked('invalid_lemonade_node')
        by_id[i] = node

    def usable(node, *, root=False):
        return (node.get('enabled') is True and (root or node.get('in_web_content') is True)
                and not any(node.get(k) is True for k in ('is_offscreen', 'offscreen', 'is_password')))

    cells, layout_group = [], None
    for node in elements:
        if node.get('role') != 'Edit' or node.get('label') != 'Terminal input':
            continue
        helper = by_id.get(node.get('parent_index'), {})
        container = by_id.get(helper.get('parent_index'), {})
        layout = by_id.get(container.get('parent_index'), {})
        if (not usable(node) or not usable(helper) or not usable(container) or not usable(layout)
                or any(n.get('role') != 'Group' for n in (helper, container, layout))
                or layout_group not in (None, layout['element_index'])):
            raise Blocked('unbound_lemonade_terminal_proxy')
        envelope = rect(container.get('frame'))
        inner = rect(helper.get('frame'))
        if not envelope.contains(inner) or not inner.contains(rect(node.get('frame'))):
            raise Blocked('unbound_lemonade_terminal_proxy')
        layout_group = layout['element_index']
        cells.append(Cell(f"cell-{container['element_index']}", envelope, True))
    if layout_group is None:
        raise Blocked('no_lemonade_terminal_proxy')
    layout_bounds = rect(by_id[layout_group].get('frame'))
    native = raw.get('window_bounds')
    if not isinstance(native, dict) or set(native) != {'x', 'y', 'width', 'height'}:
        raise Blocked('invalid_window_geometry')
    bounds = Rect(native['x'], native['y'], native['width'], native['height'])
    if (not bounds.valid()
            or not Rect(bounds.x-1, bounds.y-1, bounds.w+2, bounds.h+2).contains(layout_bounds)):
        raise Blocked('lemonade_grid_outside_window')
    # UIA may round the enclosing document out by a pixel. Never expand the
    # allowed window to accept cell rectangles; verify each against the real bounds.
    for node in elements:
        if node.get('role') != 'Document' or not usable(node, root=True) or node.get('parent_index') is not None:
            continue
        panel = rect(node.get('frame'))
        if panel.contains(bounds):
            continue # Whole renderer document, not a cell.
        if (not bounds.contains(panel) or any(c.rect.overlaps(panel) for c in cells)
                or min(panel.w, panel.h) < 32):
            raise Blocked('ambiguous_embedded_lemonade_document')
        cells.append(Cell(f"document-{node['element_index']}", panel, False))
    result = GridSnapshot(identity, snap, bounds, tuple(cells))
    ordered(result, shape)
    return result


def installed_lemonade():
    """Find one ordinary window, match its process image and lifetime, no activation."""
    import win32api
    import win32gui
    import win32process
    import ctypes as c
    from ctypes import wintypes as w

    wanted = Path(os.environ['LOCALAPPDATA']) / 'Lemonade' / 'lemonade.exe'
    if not wanted.is_file():
        raise Blocked('lemonade_install_not_found')
    info = win32api.GetFileVersionInfo(str(wanted), '\\')
    if (info['FileVersionMS'], info['FileVersionLS']) != (0x00020008, 0):
        raise Blocked('unverified_lemonade_build')
    k = c.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = (w.HANDLE,)
    k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))
    k.GetProcessTimes.argtypes = (w.HANDLE,) + (c.POINTER(w.FILETIME),) * 4
    d = c.WinDLL('dwmapi')
    d.DwmGetWindowAttribute.argtypes = (w.HWND, w.DWORD, w.LPVOID, w.DWORD)
    rows = []

    def visit(h, _):
        if (not win32gui.IsWindowVisible(h) or win32gui.IsIconic(h)
                or win32gui.GetClassName(h) != 'Tauri Window'):
            return True
        cloak = w.DWORD()
        if d.DwmGetWindowAttribute(h, 14, c.byref(cloak), c.sizeof(cloak)) != 0 or cloak.value:
            return True
        _, pid = win32process.GetWindowThreadProcessId(h)
        ph = k.OpenProcess(0x1000, False, pid)
        if not ph:
            return True
        try:
            p = c.create_unicode_buffer(4096)
            n = w.DWORD(len(p))
            if not k.QueryFullProcessImageNameW(ph, 0, p, c.byref(n)) or Path(p.value) != wanted:
                return True
            times = [w.FILETIME() for _ in range(4)]
            if k.GetProcessTimes(ph, *(c.byref(t) for t in times)):
                start = times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
                rows.append((str(wanted), pid, h, start))
        finally:
            k.CloseHandle(ph)
        return True

    win32gui.EnumWindows(visit, None)
    if len(rows) != 1:
        raise Blocked('ambiguous_or_unavailable_lemonade_window')
    return rows[0]


def inspect_lemonade(driver, selector, shape):
    from rustdive_window_focus_proof import child_classes

    ordinal(selector)
    if not driver.is_absolute() or not driver.is_file() or driver.name.casefold() != 'cua-driver.exe':
        raise Blocked('no_explicit_cua_driver')
    identity = installed_lemonade()
    _image, pid, hwnd, _start = identity
    env = {k: v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT', 'WINDIR', 'PATH',
           'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA'}}
    env['DO_NOT_TRACK'] = '1'
    version = subprocess.run([str(driver), '--version'], stdin=subprocess.DEVNULL, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=6,
                             creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    if version.returncode != 0 or version.stdout.strip() != b'cua-driver 0.84.0':
        raise Blocked('unverified_cua_driver_build')
    _, Mcp = child_classes()
    with ExitStack() as stack:
        client = Mcp(stack, [str(driver), 'mcp', '--legacy-mcp', '--direct', '--text-only'], env)
        raw, packet = client.tool('get_window_state', {'pid': pid, 'window_id': hwnd,
            'include_screenshot': False, 'tree_format': 'elements', 'max_elements': 240, 'timeout_ms': 3600},
            allow_refusal=True)
    if packet.get('isError') or installed_lemonade() != identity:
        raise Blocked('observation_lost')
    graph = lemonade_projection(raw, identity, shape)
    result = resolve(graph, selector, shape)
    index = ordinal(selector) - 1
    return {'state': 'located', 'ordinal': index + 1, 'row': index // shape[1] + 1,
            'column': index % shape[1] + 1, 'terminal_slots': sum(c.terminal for c in graph.cells),
            'total_slots': len(graph.cells), 'slot_xywh': [result.rect.x, result.rect.y, result.rect.w, result.rect.h],
            'clicks': 0, 'text_actions': 0, 'staging_eligible': False,
            'staging_reason': 'terminal_proxy_is_not_the_agent_composer'}


def main():
    p = argparse.ArgumentParser(description='Read-only inspect of a numbered Lemonade terminal slot.')
    p.add_argument('agent', metavar='"agent N"')
    p.add_argument('--grid', choices=tuple(f'{r}x{c}' for r in range(1, 17) for c in range(1, 17)
                                          if r*c <= 16), default='2x2', help='Expected rows x columns')
    p.add_argument('--driver', required=True, type=Path, help='Absolute path of the trusted CUA Driver 0.84.0')
    a = p.parse_args()
    try:
        if sys.platform != 'win32':
            raise Blocked('windows_required')
        report = inspect_lemonade(a.driver, a.agent, tuple(map(int, a.grid.split('x'))))
    except Blocked as e:
        report = {'state': 'blocked', 'reason': str(e), 'clicks': 0, 'text_actions': 0}
    except Exception:
        # Raw accessibility text and driver error payloads stay local and are never printed.
        report = {'state': 'blocked', 'reason': 'lemonade_observation_unavailable', 'clicks': 0, 'text_actions': 0}
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['state'] == 'located' else 2


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
