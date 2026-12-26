"""Unit tests for dynamic multidex spillover rebalancing."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from dex_rebalance import rebalance_dex


def _make_class(owner, methods=(), extra_body='', flags='public', super_cls='Ljava/lang/Object;'):
    lines = [
        f'.class {flags} {owner}'.replace('  ', ' '),
        f'.super {super_cls}',
    ]
    for m_flags, sig, body in methods:
        lines.append(f'.method {m_flags} {sig}'.replace('  ', ' '))
        lines.append('    .locals 1')
        if body:
            lines.append(body)
        lines.append('    return-void')
        lines.append('.end method')
    if extra_body:
        lines.append(extra_body)
    return '\n'.join(lines) + '\n'


class DexRebalanceTests(unittest.TestCase):
    def _write_smali(self, root, owner, content, rel_override=None):
        rel = rel_override or (owner[1:-1] + '.smali')
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding='utf-8', newline='\n')
        return p

    def test_spills_clean_packages_and_preserves_protected_and_pkg_private(self):
        with tempfile.TemporaryDirectory(prefix='dex-rebalance-test-') as tmp:
            session = Path(tmp)
            decoded = session / 'decoded'
            dex1 = decoded / 'smali'
            dex2 = decoded / 'smali_classes2'
            dex3 = decoded / 'smali_classes3'
            dex1.mkdir(parents=True)
            dex2.mkdir(parents=True)
            dex3.mkdir(parents=True)

            # Fill dex1 moderately so dex3 is chosen as the lowest-count target.
            for idx in range(6):
                self._write_smali(
                    dex1,
                    f'Lcom/base/B{idx};',
                    _make_class(f'Lcom/base/B{idx};', [('public', f'm{j}()V', '') for j in range(3)]),
                )
            # dex3 has 1 class, plus uppercase dir G2/Existing.smali to test case-collision avoidance.
            self._write_smali(
                dex3,
                'LG2/Existing;',
                _make_class('LG2/Existing;', [('public', 'keep()V', '')]),
            )

            # Manifest mentions com.app.ManifestService -> must NOT move.
            (decoded / 'AndroidManifest.xml').write_bytes(b'manifest com.app.ManifestService end')
            self._write_smali(
                dex2,
                'Lcom/app/ManifestService;',
                _make_class('Lcom/app/ManifestService;', [('public', f'ms{i}()V', '') for i in range(6)]),
            )

            # Protected patched anchor -> must NOT move.
            self._write_smali(
                dex2,
                'Lcom/app/Anchor;',
                _make_class('Lcom/app/Anchor;', [('public', f'an{i}()V', '') for i in range(5)]),
            )

            # Package-private coupled pair in com/coupled -> Caller calls PkgTarget.secret()V (non-public).
            # Anchor also references Caller so the whole com/coupled package has external incoming refs to non-public!
            self._write_smali(
                dex2,
                'Lcom/coupled/PkgTarget;',
                _make_class('Lcom/coupled/PkgTarget;', [('', 'secret()V', '')], flags=''),
            )
            self._write_smali(
                dex2,
                'Lcom/coupled/Caller;',
                _make_class(
                    'Lcom/coupled/Caller;',
                    [('public', 'run(Lcom/coupled/PkgTarget;)V', '    invoke-virtual {p1}, Lcom/coupled/PkgTarget;->secret()V')],
                ),
            )
            self._write_smali(
                dex2,
                'Lcom/app/AnchorPeer;',
                _make_class(
                    'Lcom/app/AnchorPeer;',
                    [('public', 'use(Lcom/coupled/Caller;Lcom/coupled/PkgTarget;)V',
                      '    invoke-virtual {p1, p2}, Lcom/coupled/Caller;->run(Lcom/coupled/PkgTarget;)V')],
                ),
            )

            # Case-colliding package g2/Collide -> must NOT move into dex3 (which has G2/).
            self._write_smali(
                dex2,
                'Lg2/Collide;',
                _make_class('Lg2/Collide;', [('public', f'c{i}()V', '') for i in range(6)]),
            )

            # Clean self-contained leaf package com/leaf/alpha with Outer + Outer$Inner -> SHOULD move together!
            self._write_smali(
                dex2,
                'Lcom/leaf/alpha/Widget;',
                _make_class(
                    'Lcom/leaf/alpha/Widget;',
                    [('public', f'w{i}()V', '    invoke-static {}, Lcom/leaf/alpha/Widget$Inner;->go()V') for i in range(8)],
                ),
            )
            self._write_smali(
                dex2,
                'Lcom/leaf/alpha/Widget$Inner;',
                _make_class('Lcom/leaf/alpha/Widget$Inner;', [('static', 'go()V', '')], flags='final'),
            )

            # Another clean family in com/app (same package as Anchor, zero incoming & zero same-pkg outbound).
            self._write_smali(
                dex2,
                'Lcom/app/IsolatedHelper;',
                _make_class('Lcom/app/IsolatedHelper;', [('public', f'h{i}()V', '') for i in range(6)]),
            )

            (session / 'changed.entries').write_text('classes2.dex\n', encoding='utf-8', newline='\n')
            report = session / 'report'
            actions = rebalance_dex(
                session,
                report,
                protected={'Lcom/app/Anchor;', 'Lcom/app/AnchorPeer;'},
                safe_ceiling=28,
                target_headroom=22,
            )
            self.assertEqual(len(actions), 1)
            act = actions[0]
            self.assertEqual(act['from_dex'], 'classes2.dex')
            self.assertLessEqual(act['after']['methods'], 22)
            self.assertIn('classes3.dex', act['destinations'])

            # Clean leaf package moved together to dex3, and removed from dex2.
            self.assertTrue((dex3 / 'com/leaf/alpha/Widget.smali').is_file())
            self.assertTrue((dex3 / 'com/leaf/alpha/Widget$Inner.smali').is_file())
            self.assertFalse((dex2 / 'com/leaf/alpha/Widget.smali').exists())
            self.assertFalse((dex2 / 'com/leaf/alpha/Widget$Inner.smali').exists())

            # Protected, manifest, case-colliding, and pkg-private classes remained in dex2.
            self.assertTrue((dex2 / 'Lcom/app/ManifestService;'[1:-1] + '.smali') if False else (dex2 / 'com/app/ManifestService.smali').is_file())
            self.assertTrue((dex2 / 'com/app/Anchor.smali').is_file())
            self.assertTrue((dex2 / 'com/coupled/PkgTarget.smali').is_file())
            self.assertTrue((dex2 / 'Lg2/Collide;'[1:-1] + '.smali') if False else (dex2 / 'g2/Collide.smali').is_file())

            # changed.entries records both classes2.dex and classes3.dex.
            entries = (session / 'changed.entries').read_text(encoding='utf-8').splitlines()
            self.assertEqual(entries, ['classes2.dex', 'classes3.dex'])
            self.assertTrue((report / 'dex-rebalance.json').is_file())

            # Second run is strictly idempotent (zero moves).
            actions2 = rebalance_dex(
                session,
                report / 'second',
                protected={'Lcom/app/Anchor;', 'Lcom/app/AnchorPeer;'},
                safe_ceiling=28,
                target_headroom=22,
            )
            self.assertEqual(actions2, [])
            self.assertFalse((report / 'second/dex-rebalance.json').exists())


if __name__ == '__main__':
    unittest.main()
