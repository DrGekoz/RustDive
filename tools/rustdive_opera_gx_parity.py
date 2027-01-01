#!/usr/bin/env python3
"""Generate and check Opera GX browser parity separately from the release corpus.

This is an evidence gate, not an input driver. Missing and unproven cases stay
unrun or blocked. An Edge record cannot qualify a GX case or vice versa.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

if str(Path(__file__).resolve().parent) not in sys.path:
    # Isolated mode deliberately omits the script directory. Only use the
    # release verifier from this same checked-out tools directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from rustdive_desktop_gate import digest, load_corpus, read_json, row_map, success_row, text

CORPUS = Path(__file__).with_name('rustdive_desktop_cases.json')
SCHEMA = 'rustdive-opera-gx-parity-v1'
RESULT_SCHEMA = 'rustdive-opera-gx-results-v1'
PRODUCT = 'Opera GX Internet Browser'
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+\Z', re.ASCII)


def derive_plan(corpus):
    browser_cases = [case for case in corpus['cases'] if case['app'] == 'Microsoft Edge']
    if not browser_cases:
        raise ValueError('canonical browser scenarios are missing')
    cases = [{**case, 'id': 'GX-' + case['id'].removeprefix('RD-'), 'derived_from': case['id'],
              'app': PRODUCT, 'version': 'Installed Opera GX, verified from the executable version resource'}
             for case in browser_cases]
    return {'schema': SCHEMA, 'canonical_corpus_sha256': digest(corpus), 'cases': cases}


def evaluate(plan, results=None, root=None):
    cases = {case['id']: case for case in plan['cases']}
    report = {'schema': SCHEMA, 'parity_sha256': digest(plan), 'counts_toward_release': False,
              'accepted': 0, 'total': len(cases), 'complete': False, 'cases': []}
    rows = {}
    if results is not None:
        if (not isinstance(results, dict) or results.get('schema') != RESULT_SCHEMA
                or results.get('parity_sha256') != report['parity_sha256']
                or not text(results.get('environment')) or root is None):
            raise ValueError('invalid Opera GX result envelope, environment or evidence root')
        rows = row_map(results.get('acceptance'), cases)
    used_evidence = set()
    for ident, case in cases.items():
        row = rows.get(ident)
        if row is None:
            status, reason = 'unrun', 'no Opera GX evidence supplied'
        elif row.get('status') == 'accepted':
            valid = (row.get('app') == PRODUCT and isinstance(row.get('app_version'), str)
                     and VERSION.fullmatch(row['app_version']) and success_row(row, case, root))
            status, reason = ('accepted', 'evidence valid') if valid else ('blocked', 'incomplete or invalid Opera GX evidence')
            if valid:
                hashes = {ref['sha256'] for ref in row['evidence']}
                if used_evidence & hashes:
                    raise ValueError('evidence reused across Opera GX cases: ' + ident)
                used_evidence.update(hashes)
                report['accepted'] += 1
        elif row.get('status') in ('unrun', 'blocked', 'failed') and text(row.get('reason')):
            status, reason = row['status'], row['reason']
        else:
            raise ValueError('invalid Opera GX result: ' + ident)
        report['cases'].append({'id': ident, 'equivalent_edge_case': case['derived_from'],
                                'status': status, 'reason': reason})
    report['complete'] = report['accepted'] == report['total']
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', action='store_true', help='emit test starting states, actions and witnesses, not results')
    parser.add_argument('--results', type=Path)
    parser.add_argument('--evidence-root', type=Path)
    args = parser.parse_args()
    if args.plan and (args.results or args.evidence_root) or bool(args.results) != bool(args.evidence_root):
        parser.error('use --plan by itself, or pass --results and --evidence-root together')
    try:
        plan = derive_plan(load_corpus(CORPUS))
        if args.plan:
            print(json.dumps(plan, indent=2))
            return 0
        report = evaluate(plan, read_json(args.results) if args.results else None, args.evidence_root)
        print(json.dumps(report, indent=2))
        return 0 if report['complete'] else 1
    except (ValueError, OSError) as exc:
        print(f'Opera GX parity: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
