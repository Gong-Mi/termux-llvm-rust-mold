#!/data/data/com.termux/files/usr/bin/python3
from __future__ import annotations
import unittest
from ndk_libc_personality import ABIS, classify_nm_lines


class NdkLibcPersonalityTests(unittest.TestCase):
    def test_roster_covers_all_five_packaged_android_abis(self) -> None:
        self.assertEqual(
            ABIS,
            ('aarch64-linux-android', 'arm-linux-androideabi', 'i686-linux-android',
             'x86_64-linux-android', 'riscv64-linux-android'),
        )

    def test_strong_function_definition_is_detected(self) -> None:
        rows = ['libc.a:member.o: 00000000 T rust_eh_personality']
        self.assertEqual(classify_nm_lines(rows)['strong'], 1)

    def test_weak_definition_is_not_misclassified_as_strong(self) -> None:
        rows = ['libc.a:member.o: 00000000 W rust_eh_personality']
        counts = classify_nm_lines(rows)
        self.assertEqual(counts['strong'], 0)
        self.assertEqual(counts['weak'], 1)

    def test_local_switch_table_with_similar_name_is_not_the_function(self) -> None:
        rows = ['libc.a:member.o: 00000000 r .Lswitch.table.rust_eh_personality']
        self.assertEqual(classify_nm_lines(rows)['strong'], 0)
        self.assertEqual(classify_nm_lines(rows)['weak'], 0)

    def test_other_global_definition_type_is_fail_closed_as_strong(self) -> None:
        rows = ['libc.a:member.o: 00000000 D rust_eh_personality']
        self.assertEqual(classify_nm_lines(rows)['strong'], 1)

    def test_no_definition_is_distinct_from_weak_definition(self) -> None:
        counts = classify_nm_lines(['libc.a:member.o: 00000000 T unrelated_symbol'])
        self.assertEqual(counts['strong'], 0)
        self.assertEqual(counts['weak'], 0)


if __name__ == '__main__':
    unittest.main()
