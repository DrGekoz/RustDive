"""Read-only integrity gate for the RustDive real-desktop acceptance corpus.

Usage: py -3 tools/rustdive_desktop_gate.py [--results acceptance.json]
       [--timings timings.json] [--evidence-root DIRECTORY]

Results schema rustdive-desktop-results-v1: corpus_sha256 (canonical JSON),
benchmark_id, environment (nonempty detailed Windows/app/version/method text),
acceptance (list). A row has id, status (accepted/failed/blocked/unrun), reason,
started_at, finished_at (UTC ISO 8601), route, app_version, outcome,
real_desktop=true, independent_check, and evidence: at least two distinct
{path, sha256} refs, one RustDive execution record and one independent witness.
Accepted rows need all fields, explicit real_desktop, valid evidence and exact
selected route. Other statuses require a reason and never count as acceptance.

Timing schema rustdive-desktop-timings-v1: corpus_sha256, benchmark_id,
acceptance_sha256 (canonical JSON of the complete results), timings list with
exactly one row per accepted ID: id, started_at, finished_at, milliseconds,
status='passed', route, outcome, independent_check, evidence (same rules).
Timing starts only after every acceptance finished and has its own evidence.
Records are supplied externally: this tool never executes tasks or creates data.
``acceptance_complete`` means all 100 acceptance records passed validation;
``timings_verified`` is separate and requires a complete measured rerun. The
CLI exits 0 only for verified timings, 1 for incomplete evidence, or 2 for error.
Hash validation establishes integrity of local records, not whether a screenshot
or any human assertion is true. Inputs/evidence must be trusted human-produced
records of actual work, not fixtures, tests, simulations, or rehearsals.
"""
import argparse
import hashlib
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

RESULT_SCHEMA = 'rustdive-desktop-results-v1'
TIMING_SCHEMA = 'rustdive-desktop-timings-v1'
CORPUS_SCHEMA = 'rustdive-desktop-cases-v1'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key: ' + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique,
                      parse_constant=lambda x: (_ for _ in ()).throw(ValueError('non-finite JSON')))


def text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_corpus(corpus):
    if not isinstance(corpus, dict) or corpus.get('schema') != CORPUS_SCHEMA:
        raise ValueError('unknown corpus schema')
    cases = corpus.get('cases')
    if not isinstance(cases, list) or len(cases) != 100:
        raise ValueError('corpus must contain exactly 100 tasks')
    ids, keys, definitions = set(), set(), set()
    fields = ('id', 'task_key', 'app', 'version', 'start', 'action', 'route', 'discriminator', 'cleanup')
    for case in cases:
        if not isinstance(case, dict) or any(not text(case.get(k)) for k in fields):
            raise ValueError('incomplete corpus case')
        if not re.fullmatch(r'RD-[0-9]{3}', case['id']):
            raise ValueError('invalid ID')
        # task_key names the application operation, not a file or input value.
        key = case['task_key'].casefold().strip()
        definition = tuple(' '.join(case[k].casefold().split()) for k in ('app', 'action', 'discriminator'))
        if case['id'] in ids or key in keys or definition in definitions:
            raise ValueError('duplicate case ID or semantic definition')
        if case['route'] not in ('native', 'cua-fallback', 'draft-stage', 'annotation-only'):
            raise ValueError('unknown selected route')
        ids.add(case['id']); keys.add(key); definitions.add(definition)
    return corpus


def load_corpus(path):
    return validate_corpus(read_json(path))


def stamp(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('timestamps must be UTC ISO 8601 ending Z')
    try:
        dt = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError as exc:
        raise ValueError('invalid timestamp') from exc
    return dt.astimezone(timezone.utc)


def verify_ref(root, ref):
    if not isinstance(ref, dict) or set(ref) != {'path', 'sha256'}:
        return False
    name, expected = ref['path'], ref['sha256']
    if not isinstance(name, str) or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
        return False
    p = PurePosixPath(name)
    if not name or '\\' in name or ':' in name or p.is_absolute() or any(x in ('.', '..') for x in name.split('/')):
        return False
    try:
        root = Path(root).resolve(strict=True)
        path = root.joinpath(*p.parts)
        # Refuse symlinks/junctions, including intermediate components.
        for parent in [path, *path.parents]:
            if parent == root:
                break
            if parent.is_symlink() or (hasattr(parent, 'is_junction') and parent.is_junction()):
                return False
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root) or not resolved.is_file():
            return False
        with resolved.open('rb') as f:
            h = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
        return h.hexdigest() == expected
    except (OSError, ValueError):
        return False


def refs_ok(root, refs):
    return (isinstance(refs, list) and len(refs) >= 2
            and all(verify_ref(root, r) for r in refs)
            and len({r['path'] for r in refs}) == len(refs)
            and len({r['sha256'] for r in refs}) == len(refs))


def row_map(rows, allowed):
    if not isinstance(rows, list):
        raise ValueError('rows must be a list')
    mapped = {}
    for row in rows:
        if not isinstance(row, dict) or row.get('id') not in allowed or row['id'] in mapped:
            raise ValueError('unknown or duplicate task row')
        mapped[row['id']] = row
    return mapped


def success_row(row, case, root, timed=False):
    if row.get('route') != case['route'] or not all(text(row.get(k)) for k in ('outcome', 'independent_check')):
        return False
    if not refs_ok(root, row.get('evidence')):
        return False
    if not timed and (row.get('real_desktop') is not True or not text(row.get('app_version'))):
        return False
    try:
        if stamp(row.get('finished_at')) <= stamp(row.get('started_at')):
            return False
    except ValueError:
        return False
    return True


def evaluate(corpus, results, root, timings=None):
    validate_corpus(corpus)
    cases = {c['id']: c for c in corpus['cases']}
    report = {'corpus_sha256': digest(corpus), 'accepted': 0,
              'acceptance_complete': False, 'timings_verified': False,
              'cases': [], 'limitation': 'Evidence hashes establish local record integrity, not semantic truth.'}
    if results is None:
        if timings is not None:
            raise ValueError('timing without completed acceptance')
        report['cases'] = [{'id': c['id'], 'status': 'unrun', 'reason': 'no results supplied'} for c in corpus['cases']]
        return report
    if not isinstance(results, dict) or results.get('schema') != RESULT_SCHEMA or results.get('corpus_sha256') != digest(corpus):
        raise ValueError('results schema or corpus mismatch')
    if not text(results.get('benchmark_id')) or not text(results.get('environment')):
        raise ValueError('missing benchmark ID or environment')
    rows = row_map(results.get('acceptance'), cases)
    used_evidence = set()
    for ident, case in cases.items():
        row = rows.get(ident)
        if row is None:
            report['cases'].append({'id': ident, 'status': 'unrun', 'reason': 'missing result'})
            continue
        status = row.get('status')
        if status not in ('accepted', 'failed', 'blocked', 'unrun'):
            raise ValueError('invalid status for ' + ident)
        if status == 'accepted':
            valid = success_row(row, case, root)
            if valid:
                hashes = {ref['sha256'] for ref in row['evidence']}
                if used_evidence.intersection(hashes):
                    raise ValueError('acceptance evidence reused across tasks: ' + ident)
                used_evidence.update(hashes)
            report['cases'].append({'id': ident, 'status': 'accepted' if valid else 'blocked',
                                    'reason': 'evidence valid' if valid else 'incomplete or invalid acceptance evidence'})
            report['accepted'] += int(valid)
        else:
            if not text(row.get('reason')):
                raise ValueError('non-accepted row requires reason: ' + ident)
            report['cases'].append({'id': ident, 'status': status, 'reason': row['reason']})
    report['acceptance_complete'] = len(rows) == len(cases) == report['accepted']
    if timings is None:
        return report
    if not report['acceptance_complete']:
        raise ValueError('timings forbidden before exact complete acceptance')
    if (not isinstance(timings, dict) or timings.get('schema') != TIMING_SCHEMA
            or timings.get('benchmark_id') != results['benchmark_id']
            or timings.get('corpus_sha256') != digest(corpus)
            or timings.get('acceptance_sha256') != digest(results)):
        raise ValueError('timing record does not bind the accepted corpus and results')
    timed_rows = row_map(timings.get('timings'), cases)
    if set(timed_rows) != set(cases):
        raise ValueError('timing task set must equal accepted task set')
    last_acceptance = max(stamp(row['finished_at']) for row in rows.values())
    values = []
    for ident, case in cases.items():
        row = timed_rows[ident]
        ms = row.get('milliseconds')
        if (row.get('status') != 'passed' or not success_row(row, case, root, timed=True)
                or type(ms) not in (int, float) or not math.isfinite(ms) or ms <= 0
                or stamp(row['started_at']) <= last_acceptance):
            raise ValueError('invalid timed execution: ' + ident)
        hashes = {ref['sha256'] for ref in row['evidence']}
        if used_evidence.intersection(hashes):
            raise ValueError('timed execution reused evidence: ' + ident)
        used_evidence.update(hashes)
        duration = (stamp(row['finished_at']) - stamp(row['started_at'])).total_seconds() * 1000
        if ms > duration + 1:
            raise ValueError('measured interval exceeds timed execution: ' + ident)
        values.append(ms)
    report['timings_verified'] = True
    report['timings_ms'] = {'count': len(values), 'min': min(values), 'max': max(values), 'mean': sum(values) / len(values)}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--results', type=Path)
    parser.add_argument('--timings', type=Path)
    parser.add_argument('--evidence-root', type=Path, default=Path('.'))
    args = parser.parse_args(argv)
    try:
        corpus = load_corpus(Path(__file__).with_name('rustdive_desktop_cases.json'))
        results = read_json(args.results) if args.results else None
        timings = read_json(args.timings) if args.timings else None
        report = evaluate(corpus, results, args.evidence_root, timings)
        print(json.dumps(report, indent=2, ensure_ascii=True))
        return 0 if report['timings_verified'] else 1
    except (ValueError, OSError, TypeError, KeyError, OverflowError) as exc:
        print('gate error: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
