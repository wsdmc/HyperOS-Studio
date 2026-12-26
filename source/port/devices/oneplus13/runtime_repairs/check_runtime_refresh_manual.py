#!/usr/bin/env python3
"""Execute the patched smali decision branches with offline Android-service fixtures.

This is a constrained instruction probe, not an ART verifier or a phone test.
Unknown instructions/calls fail rather than silently passing.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True
from runtime_refresh_manual_patch import CLASS, DESC, HELPER_NAME, METHODS, get_method


class Probe:
    def __init__(self, source, *, smart=0, rate=120.0, screen=2, locked=0.0,
                 external=False, multi=False, enabled=True, scene_rate=60.0,
                 limits=None, force_skip=False, protections=None):
        self.source = source
        self.settings = {'is_smart_fps': smart, 'user_refresh_rate': rate}
        self.screen = screen
        self.scene_rate = scene_rate
        self.force_skip = force_skip
        self.votes = dict(protections or {})
        self.display_votes = {}
        # Seed both stale votes to exercise removal and mode transitions.
        self.votes.setdefault(24, {'render': [0.0, 60.0]})
        self.votes.setdefault(11, {'render': [120.0, 120.0]})
        self.fields = {
            'mMiuiRefreshRateEnable': enabled,
            'mMultiDisplaysLimit': multi,
            'mExternalDisplayActuallyEnabled': external,
            'mLockedMaxRefreshRate': locked,
            'mContext': 'context',
            'mRefreshRateLimits': limits,
            'mIsInOverMode': False,
            'mIsGameMode': False,
            'mVotesStorage': 'votes',
            'mBrightnessObserver': 'brightness',
        }
        self.calls = []

    def call(self, target, args):
        owner, method = target.split('->', 1)
        self.calls.append(method)
        if owner == DESC:
            if method in (HELPER_NAME, 'clearAospSettingVote()V', 'clearMiuiSettingVote()V') or method.startswith('op13'):
                return self.run(method, arguments=args)
            if method == 'getMiuiRefreshRateRange()Landroid/view/SurfaceControl$RefreshRateRange;':
                return {'min': 0.0, 'max': self.scene_rate}
            if method == 'isForceSkip90hzScenario()Z':
                return self.force_skip
            if method == 'updateThermalVote()Landroid/view/SurfaceControl$RefreshRateRange;':
                vote = self.votes.get(26)
                return {'min': vote['render'][0], 'max': vote['render'][1]} if vote else None
            if method in ('setFpsSwitchReason(I)V', 'updateSystemRequestVote(Z)V'):
                return None
        if method == 'getInstance()Lcom/android/server/display/DisplayManagerServiceImpl;':
            return 'dms'
        if method == 'getCurrentScreenState()I':
            return self.screen
        if method == 'getContentResolver()Landroid/content/ContentResolver;':
            return 'resolver'
        if owner in ('Landroid/provider/Settings$System;', 'Landroid/provider/Settings$Secure;'):
            if method.startswith(('getInt(', 'getFloat(')):
                return self.settings.get(args[1], args[2])
            if method.startswith('getUriFor('):
                return owner + args[0]
        if method == 'equals(Ljava/lang/Object;)Z':
            return args[0] == args[1]
        if owner == 'Landroid/view/SurfaceControl$RefreshRateRange;' and method == '<init>(FF)V':
            args[0].update(min=args[1], max=args[2])
            return None
        if owner == 'Lcom/android/server/display/mode/Vote;':
            if method == 'forRenderFrameRates(FF)Lcom/android/server/display/mode/Vote;':
                return {'render': [args[0], args[1]]}
            if method == 'forPhysicalRefreshRates(FF)Lcom/android/server/display/mode/Vote;':
                return {'physical': [args[0], args[1]], 'disable_switching': args[0] == args[1]}
        if owner == 'Ljava/util/List;' and method == 'of(Ljava/lang/Object;Ljava/lang/Object;)Ljava/util/List;':
            return list(args)
        if owner == 'Lcom/android/server/display/mode/CombinedVote;' and method == '<init>(Ljava/util/List;)V':
            args[0].pop('class', None)
            for vote in args[1]:
                args[0].update(vote)
            return None
        if owner == 'Lcom/android/server/display/mode/VotesStorage;':
            if method == 'updateGlobalVote(ILcom/android/server/display/mode/Vote;)V':
                if args[2] is None or args[2] == 0:
                    self.votes.pop(args[1], None)
                else:
                    self.votes[args[1]] = args[2]
                return None
            if method == 'updateVote(IILcom/android/server/display/mode/Vote;)V':
                display_id, priority, vote = args[1], args[2], args[3]
                if display_id == -1:
                    if vote is None or vote == 0:
                        self.votes.pop(priority, None)
                    else:
                        self.votes[priority] = vote
                else:
                    if vote is None or vote == 0:
                        self.display_votes.pop((display_id, priority), None)
                    else:
                        self.display_votes[(display_id, priority)] = vote
                return None
            if method == 'removeAllVotesForPriority(I)V':
                self.votes.pop(args[1], None)
                for key in [k for k in self.display_votes if k[1] == args[1]]:
                    self.display_votes.pop(key, None)
                return None
        if owner == 'Ljava/lang/Math;' and method == 'min(FF)F':
            return min(args)
        if method == 'onRefreshRateSettingChangedLocked(FF)V':
            return None
        raise ValueError(f'Unsupported call: {target}')

    @staticmethod
    def zero(value):
        return value is None or value == 0 or value is False

    def run(self, signature, p1=0.0, arguments=None):
        block = get_method(self.source, signature)
        code = []
        labels = {}
        for raw in block.splitlines():
            line = raw.strip().split('    #', 1)[0]
            if not line or line.startswith(('.', '#')):
                continue
            if line.startswith(':'):
                labels[line] = len(code)
            else:
                code.append(line)
        regs = {'p0': self.fields, 'p1': p1}
        if arguments is not None:
            regs.update({'p' + str(i): value for i, value in enumerate(arguments)})
        result = None
        pc = 0
        for _ in range(1000):
            line = code[pc]
            pc += 1
            op, _, tail = line.partition(' ')
            items = [item.strip() for item in tail.split(',')]
            if op.startswith('const-string'):
                regs[items[0]] = json.loads(tail.split(',', 1)[1].strip())
            elif op.startswith('const'):
                literal = items[1].split()[0]
                value = int(literal, 0)
                if op == 'const/high16':
                    value = struct.unpack('<f', struct.pack('<I', value & 0xffffffff))[0]
                regs[items[0]] = value
            elif op.startswith('move-result'):
                regs[items[0]] = result
            elif op.startswith('move'):
                regs[items[0]] = regs[items[1]]
            elif op.startswith('iget'):
                name = items[2].split('->')[1].split(':')[0]
                regs[items[0]] = regs[items[1]][name]
            elif op.startswith('iput'):
                name = items[2].split('->')[1].split(':')[0]
                regs[items[1]][name] = regs[items[0]]
            elif op == 'new-instance':
                regs[items[0]] = {'class': items[1]}
            elif op == 'instance-of':
                regs[items[0]] = self.instance_of(regs[items[1]], items[2])
            elif op == 'check-cast':
                if not self.instance_of(regs[items[0]], items[1]):
                    raise ValueError('Fixture failed cast: ' + line)
            elif op.startswith('sget'):
                regs[items[0]] = self.static_field(items[1])
            elif op.startswith('invoke'):
                match = re.fullmatch(r'\{([^}]*)\}, (.+)', tail)
                if not match:
                    raise ValueError(f'Unsupported invoke: {line}')
                if ' .. ' in match[1]:
                    first, last = match[1].split(' .. ')
                    names = [first[0] + str(i) for i in range(int(first[1:]), int(last[1:]) + 1)]
                else:
                    names = [x.strip() for x in match[1].split(',') if x.strip()]
                args = [regs[x] for x in names]
                result = self.call(match[2], args)
            elif op in ('cmpl-float', 'cmpg-float'):
                a, b = regs[items[1]], regs[items[2]]
                regs[items[0]] = (1 if op == 'cmpl-float' else -1) if math.isnan(a) or math.isnan(b) else (a > b) - (a < b)
            elif op == 'int-to-float':
                regs[items[0]] = float(regs[items[1]])
            elif op == 'array-length':
                regs[items[0]] = len(regs[items[1]])
            elif op == 'aget':
                regs[items[0]] = regs[items[1]][regs[items[2]]]
            elif op.startswith('if-'):
                label = items[-1]
                a = regs[items[0]]
                b = 0 if op.endswith('z') else regs[items[1]]
                kind = op[3:].rstrip('z')
                if kind == 'eq':
                    yes = self.zero(a) if op.endswith('z') else a == b
                elif kind == 'ne':
                    yes = not self.zero(a) if op.endswith('z') else a != b
                elif kind == 'le':
                    yes = a <= b
                elif kind == 'gt':
                    yes = a > b
                elif kind == 'lt':
                    yes = a < b
                elif kind == 'ge':
                    yes = a >= b
                else:
                    raise ValueError(line)
                if yes:
                    pc = labels[label]
            elif op.startswith('goto'):
                pc = labels[tail]
            elif op == 'return-void':
                return None
            elif op in ('return', 'return-object'):
                return regs[items[0]]
            elif op == 'nop':
                pass
            else:
                raise ValueError(f'Unsupported instruction: {line}')
        raise ValueError(f'Probe exceeded instruction budget: {signature}')


def check_source(source):
    results = []
    for rate in (60.0, 90.0, 120.0):
        probe = Probe(source, rate=rate, limits=[90, 60], force_skip=True)
        assert probe.run(METHODS[0]) == 1
        assert probe.votes[11] == {'physical': [rate, rate], 'render': [rate, rate], 'disable_switching': True}
        assert 24 not in probe.votes
        results.append({'case': f'manual_{int(rate)}_scene60_skip90_enabled', 'result': 'pass', 'votes': probe.votes})

    for case, overrides in (
        ('smart', {'smart': 1}),
        ('missing_smart', {'smart': None}),
        ('invalid_144', {'rate': 144.0}),
        ('invalid_negative', {'rate': -1.0}),
        ('invalid_nan', {'rate': float('nan')}),
        ('invalid_fractional', {'rate': 90.5}),
        ('screen_off', {'screen': 1}),
        ('screen_doze', {'screen': 3}),
        ('keyguard_locked', {'locked': 120.0}),
        ('external_display', {'external': True}),
        ('multi_display', {'multi': True}),
        ('miui_disabled', {'enabled': False}),
    ):
        probe = Probe(source, **overrides)
        if overrides.get('smart', 0) is None:
            probe.settings.pop('is_smart_fps')
        expected = probe.run(HELPER_NAME)
        assert expected == 0.0, (case, expected)
        probe.run(METHODS[0])
        assert 11 not in probe.votes, (case, probe.votes)
        if not overrides.get('enabled') is False:
            assert probe.votes[24] == {'render': [0.0, 60.0]}
        results.append({'case': case, 'result': 'pass', 'user_vote_released': True})

    protection_votes = {
        19: {'physical': [0.0, 60.0]},
        20: {'render': [0.0, 60.0]},
        21: {'physical': [60.0, 60.0]},
        22: {'physical': [0.0, 60.0]},
        23: {'physical': [0.0, 60.0]},
        25: {'physical': [120.0, 120.0]},
        26: {'render': [0.0, 60.0]},
        27: {'render': [0.0, 90.0]},
        28: {'physical': [0.0, 120.0]},
    }
    probe = Probe(source, protections=protection_votes)
    probe.run(METHODS[0])
    assert all(probe.votes[priority] == vote for priority, vote in protection_votes.items())
    assert 11 < min(protection_votes)
    results.append({'case': 'independent_protection_votes_unchanged', 'result': 'pass', 'priorities': list(protection_votes)})

    probe = Probe(source)
    probe.run(METHODS[0])
    assert 11 in probe.votes and 24 not in probe.votes
    probe.settings['is_smart_fps'] = 1
    probe.run(METHODS[0])
    assert 11 not in probe.votes and 24 in probe.votes
    results.append({'case': 'manual_to_smart_no_stale_user_vote', 'result': 'pass'})

    probe = Probe(source)
    assert probe.run('shouldUseCoreScenarioPolicy()Z') == 0
    results.append({'case': 'manual_rejects_smart_display_bypass', 'result': 'pass'})
    for owner, name in (('Landroid/provider/Settings$System;', 'is_smart_fps'), ('Landroid/provider/Settings$Secure;', 'user_refresh_rate')):
        probe = Probe(source)
        assert probe.run(METHODS[2], p1=owner + name) == 1
        results.append({'case': name + '_observer_recomputes', 'result': 'pass'})

    data = {
        'status': 'offline_smali_branch_checks_passed',
        'cases': results,
        'method': 'Execute actual candidate smali branches with a constrained instruction probe; Android services/votes represented by fixtures.',
        'limits': 'Not ART verification, real Settings provider callbacks, screen transition timing, display HAL mode acceptance, or a game FPS test.',
    }
    return data


def main():
    decoded, records = map(Path, sys.argv[1:])
    target = next(decoded.glob(f'smali*/{CLASS}.smali'))
    data = check_source(target.read_text())
    (records / 'branch-checks.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    print(f"Offline smali branch probe: {len(data['cases'])} cases passed; no phone or project writes.")


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, AssertionError, KeyError, IndexError) as error:
        print(f'manual refresh branch check failed: {error}', file=sys.stderr)
        raise SystemExit(1)
