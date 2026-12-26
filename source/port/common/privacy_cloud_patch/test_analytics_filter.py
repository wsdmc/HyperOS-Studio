"""Actual three SQL queue methods, supplied by bundled original method evidence."""
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from patch_profiles import Method, Plan, PatchError, QUERY, _filter_queue


class AnalyticsFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(__file__).parent
        state = json.loads((cls.root / 'evidence/analytics/states/.privacy-analytics-state.json').read_text(encoding='utf-8'))
        cls.cases = [c for c in state['changes'] if c['rule'] in
                     ('event_queue', 'message_queue', 'message_compat_queue')]
        assert len(cls.cases) == 3

    def method(self, case, text):
        m = Method(self.root / case['file'], case['identity'].split('->')[0],
                   'Ljava/lang/Object;', 0, len(text), text)
        m.refresh()
        return m

    def apply_filter(self, case, text):
        plan = Plan(SimpleNamespace(root=self.root))
        _filter_queue(None, plan, case['rule'], self.method(case, text),
                      'events' if case['rule'] == 'event_queue' else 'messages')
        return plan.changes[0]['after']

    def query(self, text):
        return re.search(r'invoke-virtual/range \{v(\d+) \.\. v(\d+)\}, ' + re.escape(QUERY), text)

    def test_01_original_three_queue_outputs_remain_exact(self):
        for case in self.cases:
            with self.subTest(rule=case['rule']):
                self.assertEqual(self.apply_filter(case, case['before']), case['after'])

    def test_02_result_field_and_wide_overwrites_are_refused(self):
        for case in self.cases:
            text = case['before']; call = self.query(text)
            first = int(call[1]); select = first + 3
            for offset in (1, 3, 4):
                register = first + offset
                code = ('invoke-static {}, Lreview/Predicate;->get()Ljava/lang/String;\n\n'
                        f'    move-result-object v{register}\n\n    ')
                modified = text[:call.start()] + code + text[call.start():]
                with self.subTest(rule=case['rule'], register=register, kind='result'):
                    with self.assertRaisesRegex(PatchError, 'query argument overwritten'):
                        self.apply_filter(case, modified)
            for code in (f'iget-object v{select}, p0, Lreview/Source;->predicate:Ljava/lang/String;',
                         f'const-wide/16 v{select - 1}, 0x0',
                         f'move-wide v{select - 1}, v0',
                         f'add-long v{select - 1}, v0, v2'):
                modified = text[:call.start()] + code + '\n\n    ' + text[call.start():]
                with self.subTest(rule=case['rule'], overwrite=code):
                    with self.assertRaisesRegex(PatchError, 'query argument overwritten'):
                        self.apply_filter(case, modified)

    def test_03_branch_dependent_argument_is_refused(self):
        for case in self.cases:
            text = case['before'];call = self.query(text)
            modified = text[:call.start()] + 'if-eqz v0, :try_start_1\n\n    ' + text[call.start():]
            with self.subTest(rule=case['rule']):
                with self.assertRaisesRegex(PatchError, 'branch-dependent'):
                    self.apply_filter(case, modified)

    def test_04_argument_from_previous_block_is_refused(self):
        for case in self.cases:
            text = case['before'];call = self.query(text)
            modified = text[:call.start()] + ':review_join\n\n    ' + text[call.start():]
            with self.subTest(rule=case['rule']):
                with self.assertRaisesRegex(PatchError, 'outside its basic block'):
                    self.apply_filter(case, modified)

    def test_05_parameter_alias_register_layout_is_refused(self):
        for case in self.cases:
            text = case['before'];call = self.query(text)
            modified = re.sub(r'\.locals \d+', '.locals ' + call[2], text)
            with self.subTest(rule=case['rule']):
                with self.assertRaisesRegex(PatchError, 'without parameter aliases'):
                    self.apply_filter(case, modified)

    def test_06_duplicate_query_is_refused(self):
        for case in self.cases:
            text = case['before'];call = self.query(text)
            modified = text[:call.start()] + call[0] + '\n\n    ' + text[call.start():]
            with self.subTest(rule=case['rule']):
                with self.assertRaisesRegex(PatchError, 'exactly one reviewed SQLite query'):
                    self.apply_filter(case, modified)

    def test_07_commented_result_and_wide_overwrites_are_refused(self):
        for case in self.cases:
            text = case['before']; call = self.query(text)
            first = int(call[1])
            for offset in (1, 3, 4):
                register = first + offset
                for code in (
                    'invoke-static {}, Lreview/Predicate;->get()Ljava/lang/String;\n\n'
                    f'    move-result-object v{register} # incoming predicate',
                    f'move-result-wide v{register - 1} # incoming wide value',
                    f'const-wide/16 v{register - 1}, 0x0 # incoming wide value',
                    f'add-long v{register - 1}, v0, v2 # incoming wide value',
                ):
                    modified = text[:call.start()] + code + '\n\n    ' + text[call.start():]
                    with self.subTest(rule=case['rule'], register=register, code=code):
                        with self.assertRaisesRegex(PatchError, 'query argument overwritten'):
                            self.apply_filter(case, modified)

    def test_08_dollar_join_with_optional_comment_is_refused(self):
        for case in self.cases:
            text = case['before']; call = self.query(text)
            for label in (':review$join', ':review$join # incoming edge'):
                modified = text[:call.start()] + label + '\n\n    ' + text[call.start():]
                with self.subTest(rule=case['rule'], label=label):
                    with self.assertRaisesRegex(PatchError, 'outside its basic block'):
                        self.apply_filter(case, modified)

    def test_09_dollar_join_with_initialized_incoming_edge_is_refused(self):
        for case in self.cases:
            text = case['before']; call = self.query(text)
            label = re.search(r'^[ \t]*:try_start_1[ \t]*$', text[:call.start()], re.M)
            # An alternate predecessor initializes all query arguments and then
            # skips the assignment the patch would otherwise replace.
            setup = text[label.end():call.start()]
            predecessor = setup + 'goto :review$join\n\n'
            modified = (text[:label.start()] + predecessor + text[label.start():call.start()]
                        + ':review$join\n\n    ' + text[call.start():])
            with self.subTest(rule=case['rule']):
                with self.assertRaisesRegex(PatchError, 'outside its basic block'):
                    self.apply_filter(case, modified)

    def test_10_dollar_setup_label_is_supported(self):
        for case in self.cases:
            with self.subTest(rule=case['rule']):
                changed = case['before'].replace(':try_start_1', ':review$setup')
                expected = case['after'].replace(':try_start_1', ':review$setup')
                self.assertEqual(self.apply_filter(case, changed), expected)

    def test_11_unknown_label_shape_is_refused(self):
        for case in self.cases:
            text = case['before']; call = self.query(text)
            modified = text[:call.start()] + ':review?join\n\n    ' + text[call.start():]
            with self.subTest(rule=case['rule']):
                with self.assertRaisesRegex(PatchError, 'unsupported query prefix label'):
                    self.apply_filter(case, modified)

    def test_12_hash_inside_unrelated_string_remains_intact(self):
        for case in self.cases:
            text = case['before']; call = self.query(text)
            insertion = 'const-string v0, "literal # payload" # actual comment\n\n    '
            modified = text[:call.start()] + insertion + text[call.start():]
            expected = case['after']
            filtered_call = self.query(expected)
            expected = expected[:filtered_call.start()] + insertion + expected[filtered_call.start():]
            with self.subTest(rule=case['rule']):
                self.assertEqual(self.apply_filter(case, modified), expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
