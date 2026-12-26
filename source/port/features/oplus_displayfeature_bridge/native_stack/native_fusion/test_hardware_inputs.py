"""Finite hardware-input compatibility checks across ROM compiler/layout updates."""
import unittest

from hardware_inputs import instruction_contract_mismatch


def reviewed_method():
    return [
        ('adrp', 'x9, <linked-address>'),
        ('add', 'x9, x9, #0x405'),
        ('ldr', 'x8, [x19, #0x10]'),
        ('sub', 'x8, x8, #0x10'),
        ('ror', 'x8, x8, #5'),
        ('cmp', 'x8, #0x1b3'),
        ('b.hi', 'local+40'),
        ('adr', 'x10, <linked-address>'),
        ('ldrb', 'w8, [x10, x8]'),
        ('tbz', 'w8, #2, local+40'),
        ('mov', 'w3, #0x52'),
        ('bl', 'function:_ZNKSt3__16vectorIa20__throw_length_errorEv'),
    ]


class HardwareInputContractTests(unittest.TestCase):
    def test_ota_link_layout_and_libcxx_alias_variation_is_accepted(self):
        expected = reviewed_method()
        current = list(expected)
        current[1] = ('add', 'x9, x9, #0x7b1')
        current[2] = ('ldr', 'x8, [x19, #0x88]')
        current[5] = ('cmp', 'x8, #0x1bd')
        current[11] = (
            'bl',
            'function:_ZNKSt3__16vectorIa20__throw_length_errorEv'
            '|_ZNKSt3__16vectorIb20__throw_length_errorEv',
        )
        self.assertIsNone(instruction_contract_mismatch(expected, current))

    def test_sensor_event_constant_change_is_rejected(self):
        expected = reviewed_method()
        current = list(expected)
        current[10] = ('mov', 'w3, #0x53')
        self.assertIsNotNone(instruction_contract_mismatch(expected, current))

    def test_branch_condition_or_target_change_is_rejected(self):
        expected = reviewed_method()
        for changed in (('b.ls', 'local+40'), ('b.hi', 'local+44')):
            current = list(expected)
            current[6] = changed
            self.assertIsNotNone(instruction_contract_mismatch(expected, current))

    def test_unrelated_compare_immediate_is_not_normalized(self):
        expected = [('cmp', 'x8, #0x1b8'), ('b.hi', 'local+4')]
        current = [('cmp', 'x8, #0x1c2'), ('b.hi', 'local+4')]
        self.assertIsNotNone(instruction_contract_mismatch(expected, current))

    def test_memory_base_and_addressing_mode_remain_checked(self):
        expected = [('ldr', 'x8, [x19, #0x10]')]
        self.assertIsNotNone(instruction_contract_mismatch(
            expected, [('ldr', 'x8, [x20, #0x30]')]))
        self.assertIsNotNone(instruction_contract_mismatch(
            expected, [('ldr', 'x8, [x19, x2, lsl #3]')]))

    def test_strict_method_contract_preserves_structure_field_offsets(self):
        expected = [('ldr', 'x8, [x19, #0x10]')]
        moved_field = [('ldr', 'x8, [x19, #0x18]')]
        self.assertIsNone(instruction_contract_mismatch(expected, moved_field))
        self.assertIsNotNone(instruction_contract_mismatch(
            expected, moved_field, normalize_layout_offsets=False))

    def test_strict_method_contract_adapts_linked_object_location_only(self):
        expected = [
            ('adrp', 'x22, <linked-address>'),
            ('ldr', 'x22, [x22, #0xd78]'),
            ('ldp', 'd1, d0, [x22, #0x10]'),
        ]
        moved_global = list(expected)
        moved_global[1] = ('ldr', 'x22, [x22, #0xec8]')
        self.assertIsNone(instruction_contract_mismatch(
            expected, moved_global, normalize_layout_offsets=False))
        moved_field = list(moved_global)
        moved_field[2] = ('ldp', 'd1, d0, [x22, #0x18]')
        self.assertIsNotNone(instruction_contract_mismatch(
            expected, moved_field, normalize_layout_offsets=False))

    def test_unreviewed_call_target_is_rejected(self):
        expected = [('bl', 'function:approved_target')]
        self.assertIsNotNone(instruction_contract_mismatch(
            expected, [('bl', 'function:unreviewed_target')]))

    def test_unlinked_add_immediate_remains_checked(self):
        expected = [('add', 'x8, x9, #0x10')]
        self.assertIsNotNone(instruction_contract_mismatch(
            expected, [('add', 'x8, x9, #0x20')]))


if __name__ == '__main__':
    unittest.main()
