"""Check that Opera GX evidence cannot change the release denominator."""
from pathlib import Path
import unittest
from unittest.mock import patch

from rustdive_opera_gx_parity import CORPUS, PRODUCT, RESULT_SCHEMA, derive_plan, digest, evaluate, load_corpus


class OperaParityTest(unittest.TestCase):
    def setUp(self):
        self.canonical = load_corpus(CORPUS)
        self.plan = derive_plan(self.canonical)

    def test_browser_cases_match_canonical_actions_but_have_separate_ids(self):
        self.assertEqual(len(self.canonical['cases']), 100)
        edge = {c['id']: c for c in self.canonical['cases'] if c['app'] == 'Microsoft Edge'}
        self.assertEqual({row['derived_from'] for row in self.plan['cases']}, set(edge))
        for row in self.plan['cases']:
            previous = edge[row['derived_from']]
            self.assertEqual(row['app'], PRODUCT)
            self.assertNotEqual(row['id'], previous['id'])
            self.assertEqual({k: row[k] for k in ('start', 'route', 'action', 'discriminator', 'cleanup')},
                             {k: previous[k] for k in ('start', 'route', 'action', 'discriminator', 'cleanup')})
        self.assertEqual(self.plan['canonical_corpus_sha256'], digest(self.canonical))

    def test_unrun_does_not_count(self):
        report = evaluate(self.plan)
        self.assertEqual(report['accepted'], 0)
        self.assertEqual({c['status'] for c in report['cases']}, {'unrun'})
        self.assertFalse(report['counts_toward_release'])
        self.assertFalse(report['complete'])

    def test_edge_or_unsupported_version_cannot_count(self):
        def envelope(row):
            return {'schema': RESULT_SCHEMA, 'parity_sha256': digest(self.plan),
                    'environment': 'Test Windows', 'acceptance': [row]}

        case = self.plan['cases'][0]
        row = {'id': case['id'], 'status': 'accepted', 'app_version': '1.2.3.4', 'app': 'Microsoft Edge'}
        with patch('rustdive_opera_gx_parity.success_row', side_effect=AssertionError('must refuse first')):
            self.assertEqual(evaluate(self.plan, envelope(row), Path('.'))['cases'][0]['status'], 'blocked')
            row.update(app=PRODUCT, app_version='unknown')
            self.assertEqual(evaluate(self.plan, envelope(row), Path('.'))['cases'][0]['status'], 'blocked')
            row['id'] = case['derived_from']
            with self.assertRaises(ValueError):
                evaluate(self.plan, envelope(row), Path('.'))

    def test_nominal_browser_without_independent_evidence_stays_blocked(self):
        row = {'id': self.plan['cases'][0]['id'], 'status': 'accepted',
               'app': PRODUCT, 'app_version': '1.2.3.4', 'route': 'native', 'real_desktop': True}
        results = {'schema': RESULT_SCHEMA, 'parity_sha256': digest(self.plan), 'environment': 'Test Windows',
                   'acceptance': [row]}
        report = evaluate(self.plan, results, Path('.'))
        self.assertEqual(report['cases'][0]['status'], 'blocked')
        self.assertEqual(report['accepted'], 0)
