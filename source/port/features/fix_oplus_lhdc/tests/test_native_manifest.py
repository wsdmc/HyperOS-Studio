"""APEX JNI exports must make the lifecycle bridge reachable to app loaders."""
import importlib.util
from pathlib import Path
import sys
import unittest

MODULE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_native_apex", MODULE / "build_native_apex.py")
builder = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = builder
spec.loader.exec_module(builder)
storage = builder.module()

def string_field(number, value):
    data = value.encode("ascii")
    return bytes((number << 3 | 2, len(data))) + data

class NativeManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = (string_field(1, "com.android.bt") + b"\x10\x01"
                         + string_field(8, "libc.so") + string_field(9, "libbluetooth_jni.so"))

    def test_adds_jni_export_without_altering_unknown_fields(self):
        source = self.manifest + b"\xa0\x06\x07"
        patched, exports = builder.declare_bridge_jni(source, storage.read_varint)
        self.assertEqual(exports, ["libbluetooth_jni.so", "librom_lhdc.so"])
        self.assertEqual(patched, source + string_field(9, "librom_lhdc.so"))
        self.assertEqual(builder.declare_bridge_jni(patched, storage.read_varint)[0], patched)

    def test_rejects_missing_or_duplicate_bluetooth_export(self):
        for data in (string_field(1, "com.android.bt"),
                     self.manifest + string_field(9, "libbluetooth_jni.so")):
            with self.assertRaises(ValueError):
                builder.declare_bridge_jni(data, storage.read_varint)

    def test_rejects_malformed_protobuf_before_write(self):
        for tail in (b"\x4a\x7f", b"\x48\x01", b"\x01", b"\x4b"):
            with self.assertRaises(ValueError):
                builder.declare_bridge_jni(self.manifest + tail, storage.read_varint)

    def test_package_name_is_unique_and_has_string_wire_type(self):
        for data in (self.manifest + string_field(1, 'com.android.bt'),
                     self.manifest + string_field(1, 'other.apex'),
                     self.manifest + b'\x08\x01'):
            with self.assertRaises(ValueError):
                builder.declare_bridge_jni(data, storage.read_varint)

    def test_inode_metadata_preserves_current_values_and_rejects_unknown_state(self):
        stat = ('Inode: 15 Type: regular Mode: 0640 Flags: 0x80000\n'
                'User: 1234 Group: 2345 Links: 1\nExtended attributes:\n'
                '  security.selinux (26) = "u:object_r:system_file:s0\\000"\n')
        self.assertEqual(builder.original_inode(stat),
                         {'mode': 0o640, 'uid': 1234, 'gid': 2345,
                          'links': 1, 'context': 'u:object_r:system_file:s0'})
        for unknown in (stat.replace('Links: 1', 'Links: 2'),
                        stat.replace('0x80000', '0x80100'),
                        stat + '  user.unknown (3) = "abc"\n',
                        stat.replace('Type: regular', 'Type: symlink')):
            with self.assertRaises(ValueError):
                builder.original_inode(unknown)

if __name__ == "__main__":
    unittest.main()
