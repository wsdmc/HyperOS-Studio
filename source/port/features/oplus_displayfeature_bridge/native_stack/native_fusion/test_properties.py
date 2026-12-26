"""Protect existing HDR/FOD policy when selecting official Fusion inputs."""
from pathlib import Path
import tempfile
import unittest

import config_payload


class ReadOnlyStage:
    system = 'system/system'

    def __init__(self, project):
        self.project = project
        self.files = {}
        self.warnings = []

    def target(self, relative):
        return self.project / relative

    def observe_external(self, path):
        return path

    def file(self, *args):
        raise AssertionError('The Fusion default must retain current properties')


class PropertyPolicy(unittest.TestCase):
    def test_default_does_not_enable_missing_flags_or_change_hdr_and_fod(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, payload = root / 'project', root / 'payload'
            existing = project / 'odm/build.prop'
            existing.parent.mkdir(parents=True)
            current = ('ro.vendor.oplus.sensor.high_pwm_rgb=true\n'
                       'vendor.manualbrightness_ltm_disable=1\n'
                       'ro.vendor.localhbm.enable=false\n'
                       'ro.display.brightness.dobly.exit.rate=1500\n'
                       'vendor.display.force_tonemapping=0\n'
                       'other.plugin.property=kept\n')
            existing.write_text(current)
            payload.mkdir()
            fragment = ''.join(key + '=true\n' for key in sorted(config_payload.BRIGHTNESS_KEYS))
            fragment += 'vendor.display.force_tonemapping=1\n'
            (payload / 'system.prop').write_text(fragment)
            stage = ReadOnlyStage(project)
            report = {'properties': []}
            config_payload.stage_properties(stage, payload, report)
            self.assertFalse(stage.files)
            self.assertEqual(existing.read_text(), current)
            self.assertEqual(len(report['properties']), 14)
            self.assertTrue(all(row['decision'] == 'current' for row in report['properties']))
            self.assertTrue(all(row['status'] == 'retained-current' for row in report['properties']
                                if not row['current']))

    def test_duplicate_managed_current_property_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, payload = root / 'project', root / 'payload'
            existing = project / 'odm/build.prop'
            existing.parent.mkdir(parents=True)
            existing.write_text('ro.vendor.localhbm.enable=false\nro.vendor.localhbm.enable=true\n')
            payload.mkdir()
            (payload / 'system.prop').write_text('ro.vendor.localhbm.enable=true\n')
            with self.assertRaisesRegex(ValueError, 'Duplicate/empty property'):
                config_payload.stage_properties(ReadOnlyStage(project), payload, {'properties': []})


if __name__ == '__main__':
    unittest.main()
