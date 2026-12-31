import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

import rustdive_desktop_gate as gate


class GateTests(unittest.TestCase):
    def setUp(self):
        self.corpus = gate.load_corpus(Path(__file__).with_name('rustdive_desktop_cases.json'))

    def test_initial_report_lists_every_case(self):
        result = gate.evaluate(self.corpus, None, Path('.'))
        self.assertEqual(result['accepted'], 0)
        self.assertFalse(result['acceptance_complete'])
        self.assertEqual(len(result['cases']), 100)
        self.assertFalse(result['timings_verified'])

    def test_duplicate_id_and_task_rejected(self):
        for field in ('id', 'task_key'):
            corpus = copy.deepcopy(self.corpus)
            corpus['cases'][1][field] = corpus['cases'][0][field]
            with self.assertRaises(ValueError):
                gate.validate_corpus(corpus)

    def test_missing_and_duplicate_rows_fail_closed(self):
        record = {'schema': gate.RESULT_SCHEMA, 'corpus_sha256': gate.digest(self.corpus),
                  'benchmark_id': 'test-run', 'environment': 'Windows disposable session', 'acceptance': []}
        self.assertFalse(gate.evaluate(self.corpus, record, Path('.'))['timings_verified'])
        record['acceptance'] = [{'id': self.corpus['cases'][0]['id']}] * 2
        with self.assertRaises(ValueError):
            gate.evaluate(self.corpus, record, Path('.'))

    def test_evidence_must_be_contained_regular_file_and_hash_match(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'witness.txt').write_bytes(b'real evidence')
            ref = {'path': 'witness.txt', 'sha256': hashlib.sha256(b'real evidence').hexdigest()}
            self.assertTrue(gate.verify_ref(root, ref))
            ref['sha256'] = '0' * 64
            self.assertFalse(gate.verify_ref(root, ref))
            ref['path'] = '../witness.txt'
            self.assertFalse(gate.verify_ref(root, ref))

    def test_timing_cannot_precede_complete_acceptance(self):
        record = {'schema': gate.RESULT_SCHEMA, 'corpus_sha256': gate.digest(self.corpus),
                  'benchmark_id': 'test-run', 'environment': 'Windows disposable session', 'acceptance': []}
        with self.assertRaises(ValueError):
            gate.evaluate(self.corpus, record, Path('.'), {'timings': [{'id': self.corpus['cases'][0]['id']}]})

    def test_fixture_cannot_be_accepted_even_with_integral_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            refs = []
            for name, data in [('execution.txt', b'execution'), ('witness.txt', b'witness')]:
                (root / name).write_bytes(data)
                refs.append({'path': name, 'sha256': hashlib.sha256(data).hexdigest()})
            case = self.corpus['cases'][0]
            row = {'id': case['id'], 'status': 'accepted', 'route': case['route'],
                   'app_version': 'test', 'outcome': 'asserted', 'independent_check': 'asserted',
                   'started_at': '2026-01-01T00:00:00Z', 'finished_at': '2026-01-01T00:00:01Z',
                   'real_desktop': False, 'evidence': refs}
            record = {'schema': gate.RESULT_SCHEMA, 'corpus_sha256': gate.digest(self.corpus),
                      'benchmark_id': 'test-run', 'environment': 'fixture', 'acceptance': [row]}
            result = gate.evaluate(self.corpus, record, root)
            self.assertEqual(result['accepted'], 0)
            self.assertEqual(result['cases'][0]['status'], 'blocked')

    def test_substitute_unknown_id_rejected(self):
        record = {'schema': gate.RESULT_SCHEMA, 'corpus_sha256': gate.digest(self.corpus),
                  'benchmark_id': 'test-run', 'environment': 'Windows disposable session',
                  'acceptance': [{'id': 'substitute'}]}
        with self.assertRaises(ValueError):
            gate.evaluate(self.corpus, record, Path('.'))


    def test_timing_requires_completed_acceptance_and_separate_later_evidence(self):
        # These are generated record-validation inputs, not benchmark observations.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def test_refs(case_id, phase):
                items = []
                for role in ('execution', 'witness'):
                    name = f'{case_id}-{phase}-{role}.txt'
                    data = f'synthetic validator input: {name}'.encode('ascii')
                    (root / name).write_bytes(data)
                    items.append({'path': name, 'sha256': hashlib.sha256(data).hexdigest()})
                return items

            results = {'schema': gate.RESULT_SCHEMA, 'corpus_sha256': gate.digest(self.corpus),
                       'benchmark_id': 'unit-test', 'environment': 'Synthetic gate validation only', 'acceptance': []}
            timings = {'schema': gate.TIMING_SCHEMA, 'corpus_sha256': results['corpus_sha256'],
                       'benchmark_id': 'unit-test', 'timings': []}
            for case in self.corpus['cases']:
                identity = {'id': case['id'], 'route': case['route'],
                            'outcome': 'test data only', 'independent_check': 'test data only'}
                results['acceptance'].append(dict(identity, status='accepted', real_desktop=True,
                    app_version='test', started_at='2026-01-01T00:00:00Z', finished_at='2026-01-01T00:00:01Z',
                    evidence=test_refs(case['id'], 'acceptance')))
                timings['timings'].append(dict(identity, status='passed', milliseconds=250,
                    started_at='2026-01-01T00:00:02Z', finished_at='2026-01-01T00:00:03Z',
                    evidence=test_refs(case['id'], 'timing')))
            timings['acceptance_sha256'] = gate.digest(results)
            eligible = gate.evaluate(self.corpus, results, root)
            self.assertTrue(eligible['acceptance_complete'])
            self.assertFalse(eligible['timings_verified'])
            self.assertNotIn('timings_ms', eligible)
            checked = gate.evaluate(self.corpus, results, root, timings)
            self.assertTrue(checked['timings_verified'])
            self.assertEqual(checked['timings_ms'], {'count': 100, 'min': 250, 'max': 250, 'mean': 250.0})

            missing = copy.deepcopy(timings)
            missing['timings'].pop()
            with self.assertRaisesRegex(ValueError, 'task set'):
                gate.evaluate(self.corpus, results, root, missing)
            early = copy.deepcopy(timings)
            early['timings'][0]['started_at'] = results['acceptance'][0]['finished_at']
            with self.assertRaisesRegex(ValueError, 'invalid timed execution'):
                gate.evaluate(self.corpus, results, root, early)
            reused = copy.deepcopy(timings)
            reused['timings'][0]['evidence'] = results['acceptance'][0]['evidence']
            with self.assertRaisesRegex(ValueError, 'reused evidence'):
                gate.evaluate(self.corpus, results, root, reused)


if __name__ == '__main__':
    unittest.main()
