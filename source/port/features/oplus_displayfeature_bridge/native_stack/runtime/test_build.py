"""Input guard tests; these do not invoke the compiler or modify a ROM tree."""
from pathlib import Path
import struct
import tempfile
import unittest

import build
from generate_inputs import generate_luts, generate_profile, read_json


class InputGuards(unittest.TestCase):
    def test_unknown_profile_setting_rejected(self):
        contract = read_json(build.ROOT / "capability_contract.json")
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "model.json"
            source.write_text('{"CommonConfig": {"Project": "unknown"}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported CWB model"):
                generate_profile(source, contract)

    def test_duplicate_json_key_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "model.json"
            source.write_text('{"a":1,"a":2}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate JSON"):
                read_json(source)

    def test_incomplete_lut_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Game_Vivid_Fliter.txt").write_text("0 0 0 0 0 0\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported factory LUT"):
                generate_luts(Path(tmp))

    def test_unknown_hal_rejected_and_missing_hal_can_be_added(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            self.assertFalse(build.check_hal(project))
            path = project / "odm/lib64/hw/displayfeature.default.so"
            path.parent.mkdir(parents=True)
            data = bytearray(64)
            data[:6] = b"\x7fELF\x02\x01"
            struct.pack_into("<HH", data, 16, 3, 183)
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "unknown displayfeature HAL"):
                build.check_hal(project)

    def test_markers_do_not_make_a_truncated_elf_owned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "odm/lib64/hw/displayfeature.default.so"
            path.parent.mkdir(parents=True)
            data = bytearray(64)
            data[:6] = b"\x7fELF\x02\x01"
            struct.pack_into("<HH", data, 16, 3, 183)
            data += (b"DNA HyperOS DisplayFeature bridge\0DisplayFeatureBridge\0display.qservice\0"
                     b"vendor.oplus.hardware.displaypanelfeature.IDisplayPanelFeature/default\0")
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "unknown displayfeature HAL"):
                build.check_hal(root)

    def test_current_bridge_export_contract_and_unknown_variants(self):
        import os
        source = Path(os.environ.get("DISPLAY_HAL_TEST_FILE",
                      str(build.ROOT.parents[3] / "project/odm/lib64/hw/displayfeature.default.so")))
        if not source.is_file():
            self.skipTest("current bridge input unavailable")
        data = source.read_bytes()
        import importlib.util
        spec = importlib.util.spec_from_file_location("test_hal_elf", build.ROOT.parent / "elf/patch.py")
        parser = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(parser)
        elf = parser.ELF(data)
        dynsym = elf.section(".dynsym")
        hmi = next(item for item in elf.symbol_tables[dynsym["index"]] if item["name"] == "HMI")
        hmi_pos = next(off for off in range(dynsym["offset"], dynsym["offset"] + dynsym["size"], 24)
                       if elf.unpack("<Q", off + 8)[0] == hmi["addr"]
                       and elf.unpack("<Q", off + 16)[0] == hmi["size"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp);target = root / "odm/lib64/hw/displayfeature.default.so"
            target.parent.mkdir(parents=True);target.write_bytes(data)
            self.assertTrue(build.check_hal(root))
            for change in ("missing", "undefined", "function", "size", "tag", "backend", "identity-pointer", "method-pointer"):
                variant = bytearray(data)
                if change == "missing": struct.pack_into("<I", variant, hmi_pos, 0)
                elif change == "undefined": struct.pack_into("<H", variant, hmi_pos + 6, 0)
                elif change == "function": variant[hmi_pos + 4] = 0x12
                elif change == "size": struct.pack_into("<Q", variant, hmi_pos + 16, hmi["size"] + 8)
                elif change == "tag": variant[elf.offset(hmi["addr"], 4)] ^= 1
                elif change == "backend":
                    variant[:] = variant.replace(b"disp_api_init\0", b"zzzz_api_init\0")
                else:
                    slot = hmi["addr"] + (8 if change == "identity-pointer" else 32)
                    relocation = next(off for section in elf.sections if section["type"] == 4
                                      for off in range(section["offset"], section["offset"] + section["size"], 24)
                                      if elf.unpack("<Q", off)[0] == slot)
                    struct.pack_into("<q", variant, relocation + 16, hmi["addr"])
                target.write_bytes(variant)
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, "unknown displayfeature HAL"):
                    build.check_hal(root)

    def test_unsafe_source_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "target"
            target.write_text("input", encoding="utf-8")
            link = root / "link"
            link.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "unsafe input"):
                build.safe_file(root, "link")

    def test_abi_guard_requires_executable_segment(self):
        data = bytearray(128)
        struct.pack_into("<Q", data, 32, 64)
        struct.pack_into("<HH", data, 54, 56, 1)
        struct.pack_into("<IIQQQQQQ", data, 64, 1, 4, 120, 0x1000, 0, 8, 8, 0x4000)
        with self.assertRaisesRegex(ValueError, "missing executable ABI"):
            build.virtual_bytes(data, 0x1000, 4)
        struct.pack_into("<I", data, 68, 5)
        self.assertEqual(build.virtual_bytes(data, 0x1000, 4), b"\0" * 4)

    def test_qsh_contract_is_symbol_relative_and_keeps_time_event_methods(self):
        vendor = read_json(build.ROOT / "vendor_abi_contract.json")
        methods = read_json(build.ROOT.parent / "native_fusion/hardware_input_contract.json")["qsh"]
        self.assertEqual(vendor["qsh_path"], "vendor/lib64/sensors.qsh.so")
        self.assertFalse(any("sensors.qsh.so" in row["path"] for row in vendor["guards"]))
        self.assertEqual(set(methods["strict_memory_methods"]), {
            "_ZN16sensors_timeutil12get_instanceEv",
            "_ZN16sensors_timeutil32update_qtimer_to_realtime_offsetElb",
            "_ZN10qsh_sensor23create_sensor_hal_eventEm",
            "_ZN20oplus_high_pwm_light27handle_sns_std_sensor_eventERK37sns_client_event_msg_sns_client_event",
        })
        self.assertTrue(set(methods["strict_memory_methods"]) <= set(methods["methods"]))


if __name__ == "__main__":
    unittest.main()
