"""Contract tests for visible slots and reviewed, no-submit pane staging."""
from dataclasses import replace
import unittest

from rustdive_agent_panes import (Blocked, Cell, GridSnapshot, Rect, StageObservation,
                                  lemonade_projection, resolve, stage_reviewed)


WINDOW = Rect(-1600, 60, 1000, 720)
CELLS = (
    Cell('tl', Rect(-1586, 118, 472, 297), True),
    Cell('tr', Rect(-1100, 113, 478, 302), False),
    Cell('bl', Rect(-1586, 468, 472, 280), True),
    Cell('br', Rect(-1100, 468, 478, 280), True),
)


def grid(cells=CELLS, *, rev='session-a'):
    return GridSnapshot(('executable', 91, 601, 100), rev, WINDOW, tuple(cells))


class GridTests(unittest.TestCase):
    def test_agent_three_is_bottom_left_even_if_top_right_is_not_a_terminal(self):
        for cells in (CELLS, CELLS[::-1], (CELLS[1], CELLS[3], CELLS[0], CELLS[2])):
            self.assertEqual(resolve(grid(cells), 'agent 3', (2, 2)).key, 'bl')
            self.assertEqual(resolve(grid(cells), 'Agent 4', (2, 2)).key, 'br')
            with self.assertRaisesRegex(Blocked, 'not_a_terminal_slot'):
                resolve(grid(cells), 'agent 2', (2, 2))

    def test_moved_cells_are_reordered_visually_not_by_creation(self):
        moved = (replace(CELLS[0], rect=CELLS[3].rect), CELLS[1], CELLS[2],
                 replace(CELLS[3], rect=CELLS[0].rect))
        self.assertEqual(resolve(grid(moved), 'agent 1', (2, 2)).key, 'br')

    def test_missing_duplicate_overlapping_or_outside_refuse(self):
        for cells in (CELLS[:3], CELLS + (CELLS[0],),
                      (CELLS[0], replace(CELLS[1], key='tl'), *CELLS[2:]),
                      (CELLS[0], replace(CELLS[1], rect=CELLS[0].rect), *CELLS[2:]),
                      (CELLS[0], replace(CELLS[1], rect=Rect(-2000, 113, 90, 300)), *CELLS[2:])):
            with self.subTest(cells=cells), self.assertRaises(Blocked):
                resolve(grid(cells), 'agent 3', (2, 2))

    def test_unambiguous_whole_selector_only(self):
        self.assertEqual(resolve(grid(), 'agent three', (2, 2)).key, 'bl')
        for selector in ['agent 0', 'agent 03', 'agent 17', 'agent 3 and 2', 'agent 3\n',
                         'agent -3', 'agent ３', 'agent ５', 'agent 3 click send', 'agent three then five',
                         True, 'agent 5']:
            with self.subTest(selector=selector), self.assertRaises(Blocked):
                resolve(grid(), selector, (2, 2))


def lemonade_tree():
    def row(i, parent, role, area, label=''):
        x, y, w, h = area
        return {'element_index': i, 'parent_index': parent, 'role': role, 'label': label,
                'enabled': True, 'in_web_content': True, 'frame': {'x':x, 'y':y, 'w':w, 'h':h}}
    renderer = (0, 0, 1921, 1025)
    elements = [row(0, None, 'Document', (966, 87, 948, 452)),
                row(2, None, 'Document', renderer), row(3, 2, 'Group', renderer)]
    for document_root in elements[:2]:
        del document_root['in_web_content']  # CUA marks the descendants, not these roots.
    for i, x, y, h in [(10, 13, 99, 441), (20, 13, 596, 381), (30, 971, 596, 381)]:
        elements += [row(i, 3, 'Group', (x, y, 937, h)), row(i+1, i, 'Group', (x, y, 928, h)),
                     row(i+2, i+1, 'Edit', (x+10, y+h-32, 11, 21), 'Terminal input')]
    elements.append(row(50, 3, 'Edit', (1149, 54, 298, 27)))  # Not a terminal proxy.
    return {'elements': elements, 'pid': 91, 'window_id': 601, 'elements_complete': True,
            'returned_element_count': len(elements), 'truncated': False, 'snapshot_id': 's00000001',
            'window_bounds': {'x': 0, 'y': 0, 'width': 1920, 'height': 1024}}


class LemonadeProjectionTests(unittest.TestCase):
    def test_distinct_cua_rect_schemas_and_embedded_document_slot(self):
        view = lemonade_projection(lemonade_tree(), grid().window, (2, 2))
        self.assertEqual(resolve(view, 'agent 3', (2, 2)).rect, Rect(13, 596, 937, 381))
        with self.assertRaisesRegex(Blocked, 'not_a_terminal_slot'):
            resolve(view, 'agent 2', (2, 2))

    def test_rejects_truncation_forged_bounds_wrong_window_or_hidden_proxy(self):
        for change in ('truncated', 'wrong_window', 'offscreen', 'bad_bounds', 'partial'):
            with self.subTest(change=change), self.assertRaises(Blocked):
                raw = lemonade_tree()
                if change == 'truncated': raw['truncated'] = True
                if change == 'wrong_window': raw['window_id'] = 602
                if change == 'offscreen': raw['elements'][5]['offscreen'] = True
                if change == 'bad_bounds': raw['window_bounds']['width'] = 1900
                if change == 'partial': raw['elements'].pop(0); raw['returned_element_count'] -= 1
                lemonade_projection(raw, grid().window, (2, 2))


class Witness:
    """A host adapter seam; the desktop proof uses the real owner and controls."""
    def __init__(self):
        self.current = grid()
        self.focused = 'tl'
        self.drafts = {c.key: '' for c in CELLS if c.terminal}
        self.events = []
        self.after_click = lambda: None
        self.after_type = lambda: None
        self.writable = True
        self.submissions = 0

    def inspect(self):
        return StageObservation(self.current, True, self.focused,
                                self.writable, self.drafts.get(self.focused), self.submissions)

    def click(self, expected, cell):
        self.events.append(('click', cell.key))
        self.focused = cell.key
        self.after_click()

    def type_literal(self, expected, cell, text):
        self.events.append(('type', cell.key, text))
        self.drafts[cell.key] = text
        self.after_type()


class StageTests(unittest.TestCase):
    def test_exact_reviewed_text_goes_only_to_clicked_agent_with_no_send(self):
        host = Witness()
        text = '  Add one parser regression test.  '
        receipt = stage_reviewed(host, host.current, 'agent 3', (2, 2), text)
        self.assertEqual(host.events, [('click', 'bl'), ('type', 'bl', text)])
        self.assertEqual(host.drafts, {'tl':'', 'bl':text, 'br':''})
        self.assertEqual(receipt, {'state':'staged', 'ordinal':3, 'submitted':False})

    def test_wrong_same_window_focus_no_type(self):
        host = Witness(); host.after_click = lambda: setattr(host, 'focused', 'br')
        with self.assertRaisesRegex(Blocked, 'destination_not_verified'):
            stage_reviewed(host, host.current, 'agent 3', (2, 2), 'reviewed draft')
        self.assertEqual(host.events, [('click', 'bl')])

    def test_stale_layout_identity_and_nonempty_editor_never_type(self):
        for mutation in ('reorder', 'reattach', 'nonempty', 'unsupported'):
            with self.subTest(mutation=mutation):
                host = Witness()
                host.after_click = {
                    'reorder': lambda: setattr(host, 'current', grid((CELLS[0], CELLS[1],
                                replace(CELLS[2], key='new'), CELLS[3]))),
                    'reattach': lambda: setattr(host, 'current', grid(rev='session-b')),
                    'nonempty': lambda: host.drafts.update(bl='existing'),
                    'unsupported': lambda: setattr(host, 'writable', False),
                }[mutation]
                with self.assertRaises(Blocked):
                    stage_reviewed(host, host.current, 'agent 3', (2, 2), 'reviewed draft')
                self.assertEqual(host.events, [('click', 'bl')])

    def test_bad_literal_never_clicks_and_wrong_readback_never_replays(self):
        host = Witness()
        for invalid in ('send\n', 'send\r', '\t', '\x1b', ' ', 'e\u2028', 'x' * 4097):
            with self.subTest(invalid=len(invalid)), self.assertRaises(Blocked):
                stage_reviewed(host, host.current, 'agent 3', (2, 2), invalid)
        self.assertEqual(host.events, [])
        host.after_type = lambda: host.drafts.update(bl='partial')
        with self.assertRaisesRegex(Blocked, 'dispatch_not_verified'):
            stage_reviewed(host, host.current, 'agent 3', (2, 2), 'reviewed draft')
        self.assertEqual(len(host.events), 2)


class NativeClickWitnessTests(unittest.TestCase):
    def test_click_readback_waits_for_a_pending_effect_but_not_a_wrong_receiver(self):
        from rustdive_agent_panes_smoke import observe_native_click

        cells = tuple(replace(cell, key=str(i)) for i, cell in enumerate(CELLS, 1))
        initial = StageObservation(grid(cells), True, '2', True, '', 0)
        before = [dict(hwnd=i, clicks=0, chars=0, enters=0, value='') for i in range(1, 5)]
        def state(receiver):
            return (replace(initial, focused_editor=str(receiver)),
                    [dict(row, clicks=1) if row['hwnd'] == receiver else row for row in before])

        pending_then_correct = iter([(initial, before), state(3)])
        self.assertEqual(observe_native_click(initial, before, cells[2],
                                              lambda: next(pending_then_correct)), (True, True))
        wrong_then_correct = iter([state(4), state(3)])
        self.assertEqual(observe_native_click(initial, before, cells[2],
                                              lambda: next(wrong_then_correct)), (False, False))
        self.assertEqual(next(wrong_then_correct), state(3))

    def test_only_one_click_on_the_requested_native_child_counts(self):
        from rustdive_agent_panes_smoke import native_click_witness

        before = [dict(hwnd=i, clicks=0, chars=0, enters=0, value='') for i in (4, 1, 3, 2)]
        def changed(hwnd, **changes):
            return [dict(row, **changes) if row['hwnd'] == hwnd else dict(row) for row in before]

        self.assertTrue(native_click_witness(before, changed(3, clicks=1)[::-1], 3))
        for rows in (before, changed(2, clicks=1), changed(3, clicks=2),
                     changed(3, clicks=1, chars=1, value='x'),
                     changed(3, clicks=1, enters=1), changed(3, clicks=1)[:-1],
                     [*changed(3, clicks=1), changed(3, clicks=1)[0]]):
            with self.subTest(rows=rows):
                self.assertFalse(native_click_witness(before, rows, 3))

    def test_client_managed_click_requires_exact_complete_dispatch(self):
        from rustdive_agent_panes_smoke import client_click_receipt

        good = {'status': 'executed', 'timings': {'execution_ms': 0}}
        self.assertTrue(client_click_receipt(good, {'isError': False}))
        for meta in (dict(good, status='applied_unverified', retryable=False, reason='No confirmed target change'),
                     dict(good, executed=False), dict(good, status='nack'),
                     dict(good, observation_error='protection_changed')):
            self.assertFalse(client_click_receipt(meta, {'isError': False}))
        self.assertFalse(client_click_receipt(good, {'isError': True}))

    def test_owned_text_requires_complete_dispatch_and_exact_target_readback(self):
        from rustdive_agent_panes_smoke import owned_literal_receipt, native_literal_witness

        draft = 'Review the parser once.'
        before = [dict(hwnd=i, clicks=1, chars=0, enters=0, value='') for i in (4, 1, 3, 2)]
        def after(hwnd=3, text=draft, **changes):
            update = dict(value=text, chars=len(text)) | changes
            return [dict(row, **update) if row['hwnd'] == hwnd else dict(row) for row in before]

        meta = {'status': 'applied_unverified', 'reason': 'Target pixels changed. The requested effect is unverified',
                'retryable': False, 'timings': {'execution_ms': 4}}
        packet = {'isError': False}
        verified = native_literal_witness(before, after()[::-1], 3, draft)
        self.assertTrue(owned_literal_receipt(meta, packet, verified))
        for invalid in (before, after(4), after(text=draft[:-1]), after(enters=1),
                        after(chars=2*len(draft)), after()[:-1], [*after(), after()[0]]):
            self.assertFalse(owned_literal_receipt(meta, packet, native_literal_witness(before, invalid, 3, draft)))
        for bad in (dict(meta, reason='Input delivery uncertain'),
                    dict(meta, reason='Action executed. Capture failed: lost focus'),
                    dict(meta, retryable=True), dict(meta, observation_error='protected entry'),
                    dict(meta, verdict={'uncertain': {}}), dict(meta, executed=False)):
            self.assertFalse(owned_literal_receipt(bad, packet, verified))
        self.assertFalse(owned_literal_receipt(meta, {'isError': True}, verified))

    def test_literal_failure_reports_a_prefix_without_reporting_content(self):
        from rustdive_agent_panes_smoke import literal_observation, redact_literal_reason

        before = [dict(hwnd=i, clicks=0, chars=0, enters=0, value='') for i in range(1, 5)]
        after = [dict(row, chars=2, value='fi') if row['hwnd'] == 3 else dict(row) for row in before]
        self.assertEqual(literal_observation(before, after, 3, 'fixture'), {
            'identical_child_set': True, 'expected_characters': 7, 'value_state': 'prefix',
            'target_character_events': 2, 'other_panes_unchanged': True,
            'click_counts_unchanged': True, 'enter_events': 0})
        self.assertEqual(redact_literal_reason('Action executed. Capture failed: private details'), 'post_capture_failed')
        self.assertEqual(redact_literal_reason('arbitrary private contents'), 'other')
        self.assertEqual(redact_literal_reason('preflight_unavailable'), 'preflight_unavailable')
