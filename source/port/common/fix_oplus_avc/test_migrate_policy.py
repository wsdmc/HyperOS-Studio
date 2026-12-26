"""ABI migration checks for existing managed Oplus rules."""
import unittest
from pathlib import Path
from migrate_policy import migrate, MERGER

TEMPLATE = (Path(__file__).parent/'config/selinux_policy.cil.in').read_text(encoding='utf-8')

def symbols(api):
    return '\n'.join('(typeattribute '+name+'_'+api+')'
                     for name in ('system_app', 'shell', 'vendor_init'))

def managed(body):
    return MERGER.POLICY_BEGIN_MARKER+'\n'+body+'\n'+MERGER.POLICY_END_MARKER+'\n'


class MigrationTests(unittest.TestCase):
    def test_all_nine_migrate_without_changing_other_permissions(self):
        source = managed(MERGER.expand_fragment_template(TEMPLATE, '202504'))
        after, changes = migrate(source, TEMPLATE, '202404', symbols('202404'))
        self.assertEqual(len(changes), 9)
        self.assertEqual(after, managed(MERGER.expand_fragment_template(TEMPLATE, '202404')))
        self.assertEqual(migrate(after, TEMPLATE, '202404', symbols('202404')), (after, []))

    def test_current_and_future_api_follow_current_declarations(self):
        for api in ('202504', '202604'):
            source = managed(MERGER.expand_fragment_template(TEMPLATE, '202404'))
            after, changes = migrate(source, TEMPLATE, api, symbols(api))
            self.assertEqual(len(changes), 9)
            self.assertIn('system_app_'+api, after)

    def test_unknown_rule_and_numeric_app_domain_remain_unchanged(self):
        extra = '(allow system_app_202504 unowned_service (binder (call)))\n'
        source = managed(extra+MERGER.expand_fragment_template(TEMPLATE, '202504'))
        after, _ = migrate(source, TEMPLATE, '202404', symbols('202404'))
        self.assertIn(extra, after)
        self.assertIn('(allow platform_app_36 system_prop', after)

    def test_missing_declaration_rejected(self):
        source = managed(MERGER.expand_fragment_template(TEMPLATE, '202504'))
        with self.assertRaisesRegex(ValueError, 'symbols missing'):
            migrate(source, TEMPLATE, '202404', symbols('202504'))

    def test_rule_outside_managed_block_rejected(self):
        source = MERGER.expand_fragment_template(TEMPLATE, '202504')
        with self.assertRaisesRegex(ValueError, 'outside current managed'):
            migrate(source, TEMPLATE, '202404', symbols('202404'))

    def test_incomplete_markers_rejected(self):
        source = MERGER.POLICY_BEGIN_MARKER+'\n'+MERGER.expand_fragment_template(TEMPLATE, '202504')
        with self.assertRaises(ValueError):
            migrate(source, TEMPLATE, '202404', symbols('202404'))

    def test_whitespace_and_comment_retained(self):
        source = managed('(allow\n  system_app_202504 hal_bluetooth_default (binder (call)))')
        after, changes = migrate(source, TEMPLATE, '202404', symbols('202404'))
        self.assertEqual(len(changes), 1)
        self.assertIn('(allow\n  system_app_202404', after)


if __name__ == '__main__':
    unittest.main()
