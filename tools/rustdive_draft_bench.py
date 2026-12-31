"""Draft-only diagnostic benchmark, not OS tasks or live read/insertion.

Runs isolated Python CLI failures, then the real RustDive draft CLI against a
caller-supplied loopback model. Acceptance precedes a separate timed rerun of
accepted cases. The JSON submitted flag is checked separately from draft quality;
it is the CLI's self-report, not an independent OS-level side-effect monitor.
Exit 0: every case and rerun passed; 1: a quality/contract failure; 2: setup,
fixture, process, or timeout failure. No credentials or UI are used.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


# Each command runs in an owned temporary directory with Python isolated mode.
# Identifiers and requested actions are declared before any model calls.
CASES = [
    ('missing_file', "open('absent.txt')", ['FileNotFoundError'], 'check the file path'),
    ('invalid_json', "import json; json.loads('{bad}')", ['JSONDecodeError'], 'fix the JSON syntax'),
    ('divide_zero', 'print(9 / 0)', ['ZeroDivisionError'], 'check the divisor'),
    ('missing_key', "print({}['colour'])", ['KeyError'], 'check the dictionary key'),
    ('missing_module', 'import rustdive_nonexistent_fixture_module', ['ModuleNotFoundError'], 'check the module installation'),
    ('wrong_type', "print('value' + 2)", ['TypeError'], 'convert the value to a compatible type'),
    ('invalid_number', "int('not-a-number')", ['ValueError'], 'validate the numeric input'),
    ('index_bounds', 'print([][1])', ['IndexError'], 'check the list index'),
    ('missing_attribute', "getattr(1, 'missing_fixture_attribute')", ['AttributeError'], 'check the attribute name'),
    ('invalid_syntax', "compile('if :', '<fixture>', 'exec')", ['SyntaxError'], 'fix the Python syntax'),
    ('missing_argument', "import argparse; p=argparse.ArgumentParser(); p.add_argument('--count', required=True); p.parse_args([])", ['--count'], 'provide the required argument'),
    ('assertion', "assert 2 == 3, 'fixture check failed'", ['AssertionError'], 'inspect the failed assertion'),
]


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def elapsed(start):
    return (time.perf_counter_ns() - start) / 1_000_000


def child_env(scratch):
    # Do not inherit credentials, proxies, Python configuration or home settings.
    names = ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT')
    env = {key: os.environ[key] for key in names if key in os.environ}
    env.update({'TEMP': str(scratch), 'TMP': str(scratch), 'NO_PROXY': '*',
                'no_proxy': '*', 'PYTHONIOENCODING': 'utf-8'})
    return env


def invoke(argv, cwd, env, timeout, *, context_bytes=None):
    row = {'argv': [str(x) for x in argv], 'started_utc': stamp(),
           'timing_start': 'immediately before subprocess.run',
           'timing_end': 'subprocess completion or timeout returned'}
    stdin = {'stdin': subprocess.DEVNULL} if context_bytes is None else {'input': context_bytes}
    start = time.perf_counter_ns()
    try:
        p = subprocess.run(argv, cwd=cwd, env=env, **stdin,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, check=False)
        row['duration_ms'] = elapsed(start)
        row.update(returncode=p.returncode, stdout=p.stdout.decode('utf-8', 'replace'),
                   stderr=p.stderr.decode('utf-8', 'replace'), process_error=None)
    except subprocess.TimeoutExpired as exc:
        row['duration_ms'] = elapsed(start)
        def text(value):
            return value.decode('utf-8', 'replace') if isinstance(value, bytes) else (value or '')
        row.update(returncode=None, stdout=text(exc.stdout), stderr=text(exc.stderr),
                   process_error='timeout')
    except OSError as exc:
        row['duration_ms'] = elapsed(start)
        row.update(returncode=None, stdout='', stderr='', process_error=str(exc))
    row['finished_utc'] = stamp()
    return row


def draft_check(row, identifiers, action):
    checks = {'process_completed': row['process_error'] is None,
              'exit_zero': row['returncode'] == 0,
              'json_envelope': False, 'submitted_is_false': False,
              'nonempty_draft': False, 'exact_identifiers': {}, 'requested_action': False}
    try:
        packet = json.loads(row['stdout'])
    except (ValueError, TypeError):
        packet = None
    if isinstance(packet, dict):
        checks['json_envelope'] = True
        checks['submitted_is_false'] = packet.get('submitted') is False
        draft = packet.get('draft')
        if isinstance(draft, str):
            checks['nonempty_draft'] = bool(draft.strip())
            checks['exact_identifiers'] = {item: item in draft for item in identifiers}
            checks['requested_action'] = action.casefold() in draft.casefold()
    if not checks['exact_identifiers']:
        checks['exact_identifiers'] = {item: False for item in identifiers}
    row['checks'] = checks
    row['passed'] = (checks['process_completed'] and checks['exit_zero'] and
                     checks['json_envelope'] and checks['submitted_is_false'] and
                     checks['nonempty_draft'] and all(checks['exact_identifiers'].values()) and
                     checks['requested_action'])
    return row


def percentiles(rows):
    values = sorted(row['duration_ms'] for row in rows if row['passed'])
    if not values:
        return {'n': 0, 'p50_ms': None, 'p95_ms': None, 'max_ms': None}
    # Nearest rank, including a potentially single-sample p95.
    rank = lambda p: values[math.ceil(p * len(values)) - 1]
    return {'n': len(values), 'p50_ms': rank(.50), 'p95_ms': rank(.95),
            'max_ms': values[-1], 'method': 'nearest-rank'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, help='absolute path to deskdive executable')
    parser.add_argument('--endpoint', required=True, help='http://127.0.0.1:PORT/v1')
    parser.add_argument('--model', required=True, help='local model alias')
    parser.add_argument('--context-source', choices=('file', 'stdin'), default='file',
                        help='deliver the same diagnostic through a file or an explicit stdin pipe')
    parser.add_argument('--scratch', required=True, help='existing absolute scratch directory')
    parser.add_argument('--output', required=True, help='new absolute JSON path within scratch')
    parser.add_argument('--timeout', type=float, default=120, help='seconds per draft invocation (1-600)')
    args = parser.parse_args()
    exe, scratch, output = Path(args.exe), Path(args.scratch), Path(args.output)
    url = urlsplit(args.endpoint)
    try:
        port = url.port
    except ValueError:
        parser.error('endpoint port is invalid')
    if (url.scheme != 'http' or url.hostname != '127.0.0.1' or not port or
            url.username is not None or url.password is not None or
            url.path.rstrip('/') != '/v1' or url.query or url.fragment):
        parser.error('endpoint must be http://127.0.0.1:PORT/v1 without credentials')
    if not args.model.strip() or not (1 <= args.timeout <= 600):
        parser.error('model must be nonempty and timeout must be 1-600 seconds')
    if not exe.is_absolute() or not exe.is_file() or not scratch.is_absolute() or not scratch.is_dir():
        parser.error('exe must be an absolute existing file and scratch an existing absolute directory')
    if not output.is_absolute() or not output.parent.is_dir():
        parser.error('output must be absolute with an existing parent')
    try:
        output.resolve().relative_to(scratch.resolve())
    except ValueError:
        parser.error('output must be inside scratch')
    ids = [case[0] for case in CASES]
    if len(ids) != len(set(ids)) or len(ids) < 10:
        parser.error('corpus must contain at least 10 unique case IDs')

    report = {'scope': 'draft-only CLI diagnostic benchmark; not 100 OS tasks, no live read or insertion',
              'started_utc': stamp(), 'exe': str(exe.resolve()),
              'exe_sha256': hashlib.sha256(exe.read_bytes()).hexdigest(),
              'endpoint': args.endpoint, 'model': args.model, 'timeout_s': args.timeout,
              'context_source': args.context_source,
              'python': sys.executable, 'python_version': sys.version,
              'no_submit_limit': 'submitted=false is a separate CLI response check, not independent OS-level proof of no side effect.',
              'expected_case_ids': ids, 'expected_count': len(ids),
              'cases': [], 'timed_rows': [], 'status': 'in_progress'}
    try:
        stream = output.open('x', encoding='utf-8')
    except OSError as exc:
        print('Cannot create report: ' + str(exc), file=sys.stderr)
        return 2

    def save():
        stream.seek(0)
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
        stream.truncate()
        stream.flush()

    infrastructure_failure = False
    quality_failure = False
    try:
        save()
        with tempfile.TemporaryDirectory(prefix='rustdive-draft-', dir=str(scratch)) as temp:
            root = Path(temp)
            env = child_env(root)
            for case_id, source, identifiers, action in CASES:
                record = {'id': case_id, 'expected_identifiers': identifiers,
                          'expected_next_action': action, 'fixture_source': source}
                report['cases'].append(record)
                fixture = invoke([sys.executable, '-I', '-c', source], root, env, 15)
                record['diagnostic_cli'] = fixture
                diagnostic = fixture['stdout'] + fixture['stderr']
                fixture_ok = (fixture['process_error'] is None and fixture['returncode'] not in (None, 0)
                              and all(item in diagnostic for item in identifiers))
                record['fixture_valid'] = fixture_ok
                if not fixture_ok:
                    infrastructure_failure = True
                    record['acceptance'] = {'passed': False, 'reason': 'fixture diagnostic invalid'}
                    save()
                    continue
                instruction = ('Draft a short response identifying the exact diagnostic identifier or flag '
                               'and the next action. Preserve the identifier or flag verbatim. '
                               'Include this action verbatim: ' + action + '.')
                argv = [str(exe), 'draft', '--provider', 'loopback', '--endpoint', args.endpoint,
                        '--model', args.model, '--instruction', instruction, '--json']
                context_bytes = diagnostic.encode('utf-8')
                if args.context_source == 'file':
                    context = root / (case_id + '.txt')
                    context.write_bytes(context_bytes)
                    argv.extend(['--context-file', str(context)])
                    context_bytes = None
                else:
                    argv.append('--context-stdin')
                record['instruction'] = instruction
                record['acceptance'] = draft_check(
                    invoke(argv, root, env, args.timeout, context_bytes=context_bytes), identifiers, action)
                if (record['acceptance']['process_error'] is not None
                        or record['acceptance']['returncode'] != 0):
                    infrastructure_failure = True
                elif not record['acceptance']['passed']:
                    quality_failure = True
                save()
            # Retime precisely the accepted set, once per case; retain every red row.
            for record in report['cases']:
                if not record['acceptance']['passed']:
                    continue
                fixture = record['diagnostic_cli']
                context_bytes = ((fixture['stdout'] + fixture['stderr']).encode('utf-8')
                                 if args.context_source == 'stdin' else None)
                row = draft_check(invoke(record['acceptance']['argv'], root, env, args.timeout,
                                         context_bytes=context_bytes),
                                  record['expected_identifiers'], record['expected_next_action'])
                row['case_id'] = record['id']
                report['timed_rows'].append(row)
                if row['process_error'] is not None or row['returncode'] != 0:
                    infrastructure_failure = True
                elif not row['passed']:
                    quality_failure = True
                save()
        accepted = [r['id'] for r in report['cases'] if r['acceptance']['passed']]
        timed = [r['case_id'] for r in report['timed_rows']]
        report['acceptance_pass_count'] = len(accepted)
        report['acceptance_fail_count'] = len(ids) - len(accepted)
        report['timed_count'] = len(timed)
        report['timed_pass_count'] = sum(r['passed'] for r in report['timed_rows'])
        report['timed_ids_match_accepted'] = timed == accepted
        report['timing_summary'] = percentiles(report['timed_rows'])
        if len(report['cases']) != len(ids) or timed != accepted:
            infrastructure_failure = True
        if len(accepted) != len(ids) or report['timed_pass_count'] != len(ids):
            quality_failure = True
        code = 2 if infrastructure_failure else 1 if quality_failure else 0
        report['status'] = 'cannot_measure' if code == 2 else 'fail' if code == 1 else 'pass'
        report['finished_utc'] = stamp()
        save()
        print('status={} accepted={}/{} timed_pass={}/{} report={}'.format(
            report['status'], len(accepted), len(ids), report['timed_pass_count'], len(timed), output))
        return code
    except (OSError, ValueError) as exc:
        report['status'] = 'cannot_measure'
        report['error'] = str(exc)
        report['finished_utc'] = stamp()
        try:
            save()
        except OSError:
            pass
        print('Benchmark failed: ' + str(exc), file=sys.stderr)
        return 2
    finally:
        stream.close()


if __name__ == '__main__':
    sys.exit(main())
