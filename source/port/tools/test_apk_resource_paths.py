"""Resource-path identity, string-pool preservation and fail-closed checks."""
import struct
import unittest

from apk_resource_paths import encoded_length, path_mapping, resources, rewrite_paths


def table(strings, utf8=True):
    encoded = []
    for text in strings:
        data = text.encode("utf-8" if utf8 else "utf-16le")
        encoded.append(encoded_length(len(text.encode("utf-16le")) // 2, utf8)
                       + (encoded_length(len(data), True) if utf8 else b"")
                       + data + (b"\0" if utf8 else b"\0\0"))
    offsets, data = [], b""
    for value in encoded:
        offsets.append(len(data))
        data += value
    data += b"\0" * (-len(data) % 4)
    start = 28 + len(strings) * 4
    pool = struct.pack("<HHIIIIII", 1, 28, start + len(data), len(strings), 0,
                       0x100 if utf8 else 0, start, 0)
    pool += struct.pack("<" + "I" * len(offsets), *offsets) + data
    package = struct.pack("<HHI", 0x200, 8, 16) + b"KEEPDATA"
    return struct.pack("<HHII", 2, 12, 12 + len(pool) + len(package), 1) + pool + package


class ResourcePathsTest(unittest.TestCase):
    def test_semantic_config_matches_not_directory_spelling(self):
        base = "Package name=p id=7f\n    resource 0x7f010000 drawable/frame\n      (440dpi) (file) "
        current = resources(base + "res/drawable-440dpi/f.webp\n")
        source = resources(base + "res/drawable-nxhdpi-v4/f.webp\n")
        mapping, rows = path_mapping(current, source, set(source.values()), set(source.values()))
        self.assertEqual(mapping, {"res/drawable-440dpi/f.webp": "res/drawable-nxhdpi-v4/f.webp"})
        self.assertEqual(rows[0]["configuration"], "440dpi")

    def test_unknown_or_changed_resource_id_rejected(self):
        key = ("p", "drawable/frame", 0x7f010000, "440dpi")
        source_key = (*key[:2], 0x7f010001, key[3])
        with self.assertRaisesRegex(ValueError, "exact reference"):
            path_mapping({key: "res/new"}, {source_key: "res/old"}, {"res/old"}, {"res/old"})

    def test_ambiguous_shared_path_rejected(self):
        k1 = ("p", "drawable/a", 1, "")
        k2 = ("p", "drawable/b", 2, "")
        with self.assertRaisesRegex(ValueError, "different source"):
            path_mapping({k1: "res/new", k2: "res/new"},
                         {k1: "res/a", k2: "res/b"}, {"res/a", "res/b"}, {"res/a", "res/b"})

    def test_reference_entry_must_exist(self):
        key = ("p", "drawable/a", 1, "")
        with self.assertRaisesRegex(ValueError, "absent"):
            path_mapping({key: "res/new"}, {key: "res/old"}, set(), {"res/old"})

    def test_string_pool_update_preserves_package_chunks_and_is_idempotent(self):
        for utf8 in (True, False):
            before = table(["未修改", "res/new/f.webp", "x" * 180], utf8)
            after = rewrite_paths(before, {"res/new/f.webp": "res/drawable-nxhdpi-v4/f.webp"})
            self.assertEqual(after[-16:], before[-16:])
            self.assertEqual(struct.unpack_from("<I", after, 4)[0], len(after))
            self.assertEqual(rewrite_paths(after, {}), after)
            self.assertEqual(rewrite_paths(after, {"res/drawable-nxhdpi-v4/f.webp": "res/new/f.webp"}), before)

    def test_unmatched_pool_path_rejected(self):
        with self.assertRaisesRegex(ValueError, "absent from global"):
            rewrite_paths(table(["res/a"]), {"res/not-there": "res/b"})

    def test_duplicate_and_unsafe_dump_paths_rejected(self):
        row = "Package name=p id=7f\n    resource 0x7f010000 drawable/a\n      () (file) res/a\n"
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            resources(row + "      () (file) res/b\n")
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            resources(row.replace("res/a", "res/../../bad"))


if __name__ == "__main__":
    unittest.main()
