"""Measure the normal RustDive owner/native-miss/CUA path on owned Win32 controls.

This is an explicitly gated fixture benchmark, not the 100-task desktop
benchmark and not model quality. It runs only on an opt-in, disposable GitHub
Windows Server 2022 desktop. No user app, credentials, or cursor is involved.
"""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import runpy
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
GOALS = ('zoom in', 'zoom out')
PREVIEW = {
    'source': '9a525644ff30f1bb7229348e1c26bbd0f265fcf5',
    'run': 52927545505,
    'archive_sha256': 'c2428a8e0d1a8e28abb782324c945f7e7ba020cdaff317a97e47b950bfb53deb',
    'exe_sha256': '2259e0b7f04a8c8d111cf8589b59abc5441ec1c655d1af619452e224fe65f925',
}


def summarize(rows):
    def sample(key):
        values = sorted(row[key] for row in rows if row['status'] == 'passed')
        if not values:
            return None
        if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError('invalid measured latency')
        return {'n': len(values), 'p50': values[math.ceil(.50 * len(values)) - 1],
                'p95': values[math.ceil(.95 * len(values)) - 1], 'max': values[-1]}
    return {'independent_effect_ms': sample('independent_effect_ms'), 'rpc_reply_ms': sample('ms')}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def require_host(os_name, env):
    required = {'GITHUB_ACTIONS': 'true', 'CI': 'true', 'RUNNER_ENVIRONMENT': 'github-hosted',
                'RUNNER_OS': 'Windows', 'ImageOS': 'win22', 'RUNNER_ARCH': 'X64'}
    require(os_name == 'nt' and all(env.get(k) == v for k, v in required.items()), 'disposable_hosted_win22_required')


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def run(args, report):
    require_host(os.name, os.environ)
    preflight = runpy.run_path(str(HERE / 'rustdive_desktop_preflight.py'))['inspect_desktop']()
    require(preflight['windows_build'] == 20348 and preflight['process_session'] not in (None, 0)
            and preflight['process_session'] == preflight['console_session']
            and preflight['thread_matches_input_desktop_name'] and preflight['input_desktop_readable'],
            'expected_hosted_console_desktop_unavailable')
    expected_name = 'RustDive.exe' if args.verified_preview else 'deskdive.exe'
    require(args.exe.is_absolute() and args.exe.is_file() and args.exe.name == expected_name, 'invalid_rustdive_binary')
    require(args.cua.is_absolute() and args.cua.is_file() and args.cua.name == 'cua-driver.exe', 'invalid_cua_binary')
    head = os.environ.get('GITHUB_SHA', '')
    require(re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'missing_exact_source_head')
    binary_sha = digest(args.exe)
    if args.verified_preview:
        require(binary_sha == PREVIEW['exe_sha256'], 'wrong_verified_preview_binary')
    smoke = runpy.run_path(str(HERE / 'rustdive_windows_smoke.py'))
    # os.environ is case-insensitive on Windows; a plain copied dict is not.
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in {'SYSTEMROOT', 'WINDIR', 'PATH'}}
    tasklist = Path(env['SYSTEMROOT']) / 'System32' / 'tasklist.exe'
    for name in ('deskdive.exe', 'rustdive.exe', 'cua-driver.exe'):
        result = subprocess.check_output([str(tasklist), '/fi', 'imagename eq ' + name, '/nh', '/fo', 'csv'],
                                         env=env, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
        rows = csv.reader(result.decode('ascii', 'replace').splitlines())
        require(not any(row and row[0].lower() == name for row in rows), 'preexisting_rustdive_or_driver')
    report['environment'] = {'windows_build': preflight['windows_build'], 'runner_label': 'windows-2022',
                             'architecture': 'x64', 'head': PREVIEW['source'] if args.verified_preview else head,
                             'harness_head': head, 'exe_sha256': binary_sha,
                             'driver_sha256': digest(args.cua),
                             'profile': 'unsigned optimized Parakeet preview' if args.verified_preview else 'dev, debug symbols disabled',
                             'driver_version': subprocess.check_output([str(args.cua), '--version'],
                                env=env | {'DO_NOT_TRACK': '1'}, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
                                text=True, encoding='ascii').strip()}
    require(report['environment']['driver_version'] == 'cua-driver 0.84.0', 'wrong_driver_version')
    if args.verified_preview:
        report['environment'].update(preview_run=PREVIEW['run'], preview_archive_sha256=PREVIEW['archive_sha256'])

    def trial(index, goal, measure):
        try:
            with tempfile.TemporaryDirectory(prefix='rustdive-owner-trial-', dir=args.scratch) as tmp, smoke['fixture_http']() as (url, events):
                root = Path(tmp)
                scoped = env.copy()
                for key, child in {'HOME': 'home', 'USERPROFILE': 'home', 'APPDATA': 'appdata',
                                   'LOCALAPPDATA': 'local', 'TEMP': 'tmp', 'TMP': 'tmp'}.items():
                    personal = root / child
                    personal.mkdir(exist_ok=True)
                    scoped[key] = str(personal)
                row = smoke['direct_native_miss'](args, root, scoped, url, events, goal=goal, measure=measure)
            return dict(row, ordinal=index, status='passed')
        except (RuntimeError, OSError, ValueError, KeyError, queue.Empty, subprocess.SubprocessError) as error:
            known = ('Windows did not grant the fixture foreground', 'production observer did not see the owned HWND',
                     'Fallback action refused', 'Independent Win32 click receipt mismatch', 'no matching bounded chooser request',
                     'expected one production fallback receipt', 'unplanned', 'independent event outside')
            # Keep input data, working directories and raw stderr out of the public artifact.
            reason = next((item for item in known if str(error).startswith(item)), type(error).__name__)
            return {'ordinal': index, 'goal': goal, 'status': 'failed', 'reason': reason}

    acceptance = report['acceptance']
    for i, goal in enumerate(GOALS, 1):
        row = trial(i, goal, False)
        acceptance.append(row)
        if row['status'] != 'passed':
            return False
    report['acceptance_complete'] = True
    schedule = [goal for i in range(args.pairs) for goal in (GOALS if i % 2 == 0 else GOALS[::-1])]
    for i, goal in enumerate(schedule, 1):
        row = trial(i, goal, True)
        report['timed'].append(row)
        if row['status'] != 'passed':
            break  # An uncertain or failed input is never retried or timed as a pass.
    report['statistics'] = {'overall': summarize(report['timed']),
                            **{goal: summarize([r for r in report['timed'] if r['goal'] == goal]) for goal in GOALS}}
    report['timed_complete'] = len(report['timed']) == len(schedule) and all(r['status'] == 'passed' for r in report['timed'])
    return report['timed_complete']


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exe', required=True, type=Path)
    p.add_argument('--cua', required=True, type=Path)
    p.add_argument('--scratch', required=True, type=Path)
    p.add_argument('--pairs', type=int, default=10, choices=range(1, 21))
    p.add_argument('--verified-preview', action='store_true', help='Refuse all binaries except the pinned Windows x64 preview')
    args = p.parse_args()
    report = {'schema': 'rustdive.owner-fixture.v1', 'chooser': 'deterministic-loopback',
              'real_app_benchmark': False, 'acceptance': [], 'timed': [], 'acceptance_complete': False,
              'planned_timed': args.pairs * len(GOALS), 'method': 'nearest-rank', 'timed_complete': False}
    artifact = None
    try:
        require_host(os.name, os.environ)
        require(args.scratch.is_absolute() and args.scratch.resolve(strict=True) == Path(os.environ['RUNNER_TEMP']).resolve(strict=True),
                'scratch_must_be_runner_temp')
        artifact = args.scratch / 'rustdive-owner-fixture-bench.json'
        with artifact.open('x', encoding='utf-8') as output:
            try:
                success = run(args, report)
            except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
                report['error'] = type(error).__name__
                success = False
            json.dump(report, output, indent=2, allow_nan=False)
            output.write('\n')
    except (RuntimeError, OSError, KeyError) as error:
        report['error'] = 'test_scratch_unavailable' if isinstance(error, OSError) else str(error)
        success = False
    print(json.dumps(report, allow_nan=False), flush=True)
    return 0 if success else 1


if __name__ == '__main__':
    sys.exit(main())
