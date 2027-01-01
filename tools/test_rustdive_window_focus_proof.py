"""Offline receipt checks; importing this file does not load user32 or spawn children."""

import copy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
import unittest

# Supports both unittest discovery and `python -I -B tools/test_...py`.
spec = spec_from_file_location('rustdive_window_focus_proof', Path(__file__).with_name('rustdive_window_focus_proof.py'))
proof = module_from_spec(spec)
sys.modules[spec.name] = proof
spec.loader.exec_module(proof)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        nonce = '1234567890abcdef' * 2
        self.a = proof.OwnedWindow('A', nonce, proof.fixture_title('A', nonce), 101, 0x10408)
        self.b = proof.OwnedWindow('B', nonce, proof.fixture_title('B', nonce), 102, 0x10409)
        self.a_data = self.snapshot(self.a, 0)
        self.b_data = self.snapshot(self.b, 1)
        self.b_data['first_marker'] = dict(vars(self.b), event='marker', message=proof.WM_KEYDOWN,
                                          vk=proof.VK_F6, foreground=True, lparam=1, at_ns=110)

    @staticmethod
    def snapshot(window, count):
        return dict(vars(window), event='snapshot', sample=4, marker_downs=count,
                    activations=1, first_marker=None)

    def validate(self, a_data=None, b_data=None):
        proof.validate_marker_receipts(self.a, self.b,
                                       self.a_data if a_data is None else a_data,
                                       self.b_data if b_data is None else b_data,
                                       4, 100, 120)

    def test_exact_target_marker_and_no_source_marker_pass(self):
        self.validate()

    def test_source_marker_and_missing_or_duplicate_target_fail(self):
        for role, count, reason in [('A', 1, 'source_received_marker'),
                                    ('B', 0, 'target_marker_count_mismatch'),
                                    ('B', 2, 'target_marker_count_mismatch'),
                                    ('B', True, 'invalid_fixture_count')]:
            with self.subTest(role=role, count=count), self.assertRaisesRegex(proof.ProofError, reason):
                self.validate(dict(self.a_data, marker_downs=count) if role == 'A' else None,
                              dict(self.b_data, marker_downs=count) if role == 'B' else None)

    def test_exact_window_and_message_are_required(self):
        for field, value in [('hwnd', self.a.hwnd), ('pid', self.a.pid), ('title', self.a.title),
                             ('role', 'A'), ('nonce', 'other'), ('message', 0x101),
                             ('vk', proof.VK_F6 + 1), ('foreground', False)]:
            with self.subTest(field=field):
                b_data = copy.deepcopy(self.b_data)
                b_data['first_marker'][field] = value
                with self.assertRaisesRegex(proof.ProofError, 'target_marker_identity_mismatch'):
                    self.validate(b_data=b_data)

    def test_repeat_and_out_of_interval_marker_fail(self):
        for name, value, reason in [('lparam', (1 << 30) | 1, 'target_marker_is_repeat'),
                                    ('lparam', 2, 'target_marker_is_repeat'),
                                    ('at_ns', 99, 'target_marker_outside_dispatch'),
                                    ('at_ns', 121, 'target_marker_outside_dispatch')]:
            with self.subTest(name=name, value=value):
                b_data = copy.deepcopy(self.b_data)
                b_data['first_marker'][name] = value
                with self.assertRaisesRegex(proof.ProofError, reason):
                    self.validate(b_data=b_data)

    def test_stale_and_crossed_snapshots_fail(self):
        for a_data, b_data in ((self.b_data, self.a_data), (self.a_data, dict(self.b_data, sample=3))):
            with self.subTest(a=a_data['role'], b_sample=b_data['sample']):
                with self.assertRaisesRegex(proof.ProofError, 'snapshot_identity_mismatch'):
                    self.validate(a_data, b_data)

    def test_ready_must_match_spawned_pid_and_nonce_title(self):
        data = dict(vars(self.b), event='ready')
        self.assertEqual(proof.window_from_ready(data, 'B', self.b.nonce, self.b.pid), self.b)
        for field, value in [('pid', self.a.pid), ('title', self.a.title), ('hwnd', 0), ('nonce', 'wrong')]:
            with self.subTest(field=field), self.assertRaisesRegex(proof.ProofError, 'fixture_identity_mismatch'):
                proof.window_from_ready(dict(data, **{field: value}), 'B', self.b.nonce, self.b.pid)

    def test_observation_requires_exact_id_title_and_new_envelope(self):
        envelope = {'observation_id': 20}
        good = {'active_window': {'id': f'0x{self.b.hwnd:016x}', 'title': self.b.title},
                'observation_id': 20, 'envelope': envelope}
        self.assertEqual(proof.observation_envelope(good, {'isError': False}, self.b, after=19), envelope)
        for updated, after, reason in [
            ({'active_window': {'id': hex(self.a.hwnd), 'title': self.b.title}}, 19, 'observer_wrong_window'),
            ({'active_window': {'id': hex(self.b.hwnd), 'title': self.a.title}}, 19, 'observer_wrong_window'),
            ({}, 20, 'stale_or_unbound_observation'),
            ({'envelope': {'observation_id': 19}}, 19, 'stale_or_unbound_observation'),
        ]:
            with self.subTest(updated=updated, after=after), self.assertRaisesRegex(proof.ProofError, reason):
                proof.observation_envelope(dict(good, **updated), {}, self.b, after=after)

    def test_ambiguous_refusal_requires_both_owned_windows_and_no_execution_receipt(self):
        def candidate(w):
            return f'"{w.title}" (id: {hex(w.hwnd)})'

        reason = (f'Ambiguous focus_window target "{proof.fixture_class(self.a.nonce)}"; matching windows: '
                  f'{candidate(self.b)}, {candidate(self.a)}. Pass a more exact window title or window ID.')
        good = {'status': 'failed', 'reason': reason}
        failure = {'isError': True}
        self.assertTrue(proof.ambiguity_refused(good, failure, self.a, self.b))
        self.assertFalse(proof.ambiguity_refused(good, {}, self.a, self.b))
        self.assertFalse(proof.ambiguity_refused(dict(good, timings={}), failure, self.a, self.b))
        self.assertFalse(proof.ambiguity_refused(dict(good, reason='stale_target'), failure, self.a, self.b))
        wrong = reason.replace(hex(self.b.hwnd), hex(self.a.hwnd))
        self.assertFalse(proof.ambiguity_refused(dict(good, reason=wrong), failure, self.a, self.b))

    def test_marker_ack_diagnostic_preserves_only_typed_receipt_fields(self):
        packet = {'isError': False, 'content': [{'type': 'text', 'text': 'not evidence'}]}
        good = {'status': 'applied_unverified', 'timings': {'execution_ms': 0},
                'retryable': False, 'reason': 'private text'}
        self.assertEqual(proof.marker_reply_evidence(good, packet), {
            'status': 'applied_unverified', 'is_error': False, 'has_execution_timing': True,
            'retryable': False, 'verdict': None,
        })
        malformed = dict(good, status=['private text'], timings={'execution_ms': True},
                         retryable='false', verdict={'unexpected': 'private text'})
        self.assertEqual(proof.marker_reply_evidence(malformed, {'isError': 0}), {
            'status': 'unrecognized', 'is_error': None, 'has_execution_timing': False,
            'retryable': None, 'verdict': None,
        })
        verified = {'status': 'verified', 'verdict': {'confirmed': 'private text'}}
        self.assertEqual(proof.marker_reply_evidence(verified, packet)['verdict'], 'confirmed')

    def test_marker_dispatch_receipt_rejects_uncertain_or_retryable_delivery(self):
        wire = {'isError': False}
        bare = {'status': 'executed', 'timings': {'execution_ms': 0}}
        inert_key = dict(bare, status='applied_unverified', retryable=False,
                         reason='No confirmed target change')
        self.assertTrue(proof.marker_receipt_valid(bare, wire))
        self.assertTrue(proof.marker_receipt_valid(inert_key, wire))
        for meta, packet in [
            (dict(inert_key, reason='Input delivery uncertain'), wire),
            (dict(inert_key, reason='Action executed. Capture failed: details'), wire),
            (dict(inert_key, retryable=True), wire),
            (dict(inert_key, timings={}), wire),
            (dict(inert_key, timings={'execution_ms': True}), wire),
            (dict(inert_key, timings={'execution_ms': -1}), wire),
            (dict(inert_key, status='planned'), wire),
            (dict(inert_key, verdict={'uncertain': {'reason': 'focus moved'}}), wire),
            (inert_key, {'isError': True}),
            (inert_key, {}),
        ]:
            with self.subTest(meta=meta, packet=packet):
                self.assertFalse(proof.marker_receipt_valid(meta, packet))


if __name__ == '__main__':
    unittest.main()
