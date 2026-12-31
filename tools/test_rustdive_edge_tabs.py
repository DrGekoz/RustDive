"""Check the tab pilot's request boundary without starting any desktop app."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

PILOT = runpy.run_path(str(Path(__file__).with_name('rustdive_edge_tabs.py')))
TOKEN = 'RD086-' + 'a' * 24
TITLE = TOKEN + '-P1-U1V1H1F1N0-Q3 - Microsoft Edge'
OWNED = {'hwnd': 291, 'pid': 42, 'title': TITLE}


class TabBindingTests(unittest.TestCase):
    def setUp(self):
        self.binding = PILOT['Binding'](SimpleNamespace(pid=42, poll=lambda: None), TOKEN, {})
        self.binding.hwnd = 291
        self.binding.suffix = ' - Microsoft Edge'
        self.sample = Mock(return_value=(OWNED, self.binding.suffix, PILOT['decode_title'](TITLE, TOKEN)[1]))
        self.binding.sample = self.sample
        self.client = Mock()
        self.actions = []

    def configure(self, hwnd='0x123', pid=42, receipt='executed', content=()):
        # A valid RustDive semantic window may not have a title-bearing root.
        self.client.tool.side_effect = [
            ({'semantic': {'window': {'id': hwnd, 'process_id': pid}, 'truncated': True, 'nodes': []}},
             {'content': list(content)}),
            ({'status': receipt}, {'isError': False}),
        ]

    def act(self):
        self.binding.act(self.client, TITLE, ['Enter'], 'open_second_tab', self.actions)

    def test_requires_exact_title_twice_and_uses_the_window_not_the_uia_name(self):
        self.configure()
        self.act()
        self.assertEqual(self.sample.call_count, 2)
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe', 'desktop_act'])
        self.assertTrue(self.actions[0]['reply_accepted'])

    def test_wrong_window_wrong_pid_or_image_never_dispatches(self):
        for kwargs, reason in (({'hwnd': '0x124'}, 'product_observer_not_bound_to_edge'),
                               ({'pid': 43}, 'product_observer_not_bound_to_edge'),
                               ({'content': ({'type': 'image'},)}, 'unexpected_image')):
            with self.subTest(kwargs=kwargs):
                self.client.reset_mock()
                self.configure(**kwargs)
                with self.assertRaisesRegex(PILOT['Refusal'], reason):
                    self.act()
                self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
                self.assertEqual(self.actions, [])

    def test_focus_change_after_semantic_read_never_dispatches(self):
        self.configure()
        self.sample.side_effect = [self.sample.return_value, None]
        with self.assertRaisesRegex(PILOT['Refusal'], 'exact_foreground_page_changed_before_input'):
            self.act()
        self.assertEqual([c.args[0] for c in self.client.tool.call_args_list], ['desktop_observe'])
        self.assertEqual(self.actions, [])

    def test_success_envelope_without_execution_status_is_not_applied(self):
        self.configure(receipt='planned')
        with self.assertRaisesRegex(PILOT['Refusal'], 'rustdive_action_refused'):
            self.act()
        self.assertFalse(self.actions[0]['reply_accepted'])


if __name__ == '__main__':
    unittest.main()
