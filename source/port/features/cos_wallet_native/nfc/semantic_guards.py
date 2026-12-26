"""Strict semantic recognition of generated NFC callsites, including roundtrips."""
import re
from native_smali import METHOD, one, semantic_rows, register_layout

R = 'Llocal/mio/coloroswalletcompat/NfcRuntime;'
APDU = 'Landroid/nfc/cardemulation/ApduServiceInfo;'
NFC_ROOT = 'com/android/nfc/'
SERVICE_AID_INFO_FIELD = 'Lcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;->service:Landroid/nfc/cardemulation/ApduServiceInfo;'


def calls(body, name):
    return [(i, row) for i, row in enumerate(semantic_rows(body)) if row[2].startswith('invoke-') and R + '->' + name + '(' in row[2]]


def single_register(line, opcode, target):
    m = re.fullmatch(re.escape(opcode) + r'(?:/range)? \{([vp]\d+)(?: \.\. \1)?\}, ' + re.escape(target), line)
    if not m:
        raise RuntimeError('Invalid helper opcode/prototype/registers: ' + line)
    return m[1]


def invoke1(reg, target):
    return f'    invoke-static/range {{{reg} .. {reg}}}, {R}->{target}\n'


def inline_aid(body):
    rows = semantic_rows(body)
    candidates = []
    owned = calls(body, 'aidReady')
    for i, row in enumerate(rows):
        field = re.fullmatch(r'iget-object ([vp]\d+), [vp]\d+, Lcom/android/nfc/cardemulation/RegisteredAidCache;->mRoutingManager:Lcom/android/nfc/cardemulation/AidRoutingManager;', row[2])
        if not field:
            continue
        j = i + 1
        patched = False
        if j < len(rows) and R + '->aidReady(' in rows[j][2]:
            arg = single_register(rows[j][2], 'invoke-static', R + '->aidReady(Ljava/lang/Object;)V')
            if arg != field[1]:
                raise RuntimeError('aidReady register differs from live manager')
            j += 1
            patched = True
        expected = 'invoke-virtual {' + field[1] + '}, Ljava/lang/Object;->getClass()Ljava/lang/Class;'
        if j < len(rows) and rows[j][2] == expected:
            candidates.append((row, field[1], patched, i + 1))
    row, reg, patched, index = one(candidates, 'inlined configureRouting adjacent manager guard')
    if len(owned) != (1 if patched else 0) or (patched and owned[0][0] != index):
        raise RuntimeError('Unexpected/misplaced aidReady call')
    if patched:
        return body
    return body[:row[1]] + '\n' + invoke1(reg, 'aidReady(Ljava/lang/Object;)V') + body[row[1]:]


# Current supported constructor ABI; new/ambiguous layouts are rejected.
CONSTRUCTORS = {
    ('cardemulation/RegisteredServicesCache', 'getInstalledServices(ILjava/lang/String;)Ljava/util/ArrayList;'): '(Landroid/content/pm/ResolveInfo;ZLjava/lang/String;Ljava/util/List;Ljava/util/List;ZIILjava/lang/String;Ljava/lang/String;Ljava/lang/String;)V',
    ('cardemulation/RegisteredServicesCache$RealServiceParser', 'parseApduService(Landroid/content/pm/PackageManager;Landroid/content/pm/ResolveInfo;Z)Landroid/nfc/cardemulation/ApduServiceInfo;'): '(Landroid/content/pm/PackageManager;Landroid/content/pm/ResolveInfo;Z)V',
}


def parsed_apdu(body, expected):
    rows = semantic_rows(body)
    constructors = [(i, r) for i, r in enumerate(rows) if r[2].startswith('invoke-') and APDU + '-><init>(' in r[2]]
    i, row = one(constructors, 'supported ApduServiceInfo constructor')
    match = re.fullmatch(r'invoke-direct(?:/range)? \{([vp]\d+)(?:[^}]*)\}, ' + re.escape(APDU + '-><init>' + expected), row[2])
    if not match:
        raise RuntimeError('ApduServiceInfo constructor ABI changed')
    reg = match[1]
    owned = calls(body, 'parsedApdu')
    j = i + 1
    if owned:
        if len(owned) != 1 or owned[0][0] != j:
            raise RuntimeError('Misplaced/duplicate parsedApdu')
        arg = single_register(rows[j][2], 'invoke-static', R + '->parsedApdu(Ljava/lang/Object;)V')
        if arg != reg:
            raise RuntimeError('parsedApdu argument is not constructed service')
        return body
    return body[:row[1]] + '\n' + invoke1(reg, 'parsedApdu(Ljava/lang/Object;)V') + body[row[1]:]


STATIC_GETTERS = {
    ('cardemulation/RegisteredAidCache', 'nonDefaultResolution(ZLcom/android/nfc/cardemulation/RegisteredAidCache$ServiceAidInfo;Lcom/android/nfc/cardemulation/RegisteredAidCache$AidResolveInfo;)V'): 1,
    ('cardemulation/RegisteredAidCache', 'generateServiceMapLocked(Ljava/util/List;)V'): 1,
    ('cardemulation/RegisteredAidCache', 'updateRoutingLocked(ZZ)I'): 5,
    ('cardemulation/CardEmulationManager$CardEmulationInterface', 'unsetOffHostForService(ILandroid/content/ComponentName;)Z'): 1,
}

# Retained default table for unit tests that inspect static metadata without a decoded tree.
GETTERS = {
    **STATIC_GETTERS,
    ('cardemulation/RegisteredAidCache$$ExternalSyntheticLambda1', 'test(Ljava/lang/Object;)Z'): 1,
}


def _is_offhost_sim_predicate_body(body):
    sem = '\n'.join(row[2] for row in semantic_rows(body))
    has_offhost = (APDU + '->getOffHostSecureElement()Ljava/lang/String;' in sem) or (R + '->offHost(Ljava/lang/Object;)Ljava/lang/String;' in sem)
    return (
        SERVICE_AID_INFO_FIELD in sem
        and APDU + '->isOnHost()Z' in sem
        and '"SIM"' in sem
        and 'Ljava/lang/String;->startsWith(Ljava/lang/String;)Z' in sem
        and has_offhost
    )


def locate_aid_filter_lambda(decoded):
    """Locate RegisteredAidCache's off-host SIM filter lambda via invoke-custom bootstrap handle or D8 synthetic class."""
    rac_path = one(decoded.glob('smali*/' + NFC_ROOT + 'cardemulation/RegisteredAidCache.smali'), 'RegisteredAidCache')
    rac_text = rac_path.read_text(encoding='utf-8')
    found = set()

    for m in METHOD.finditer(rac_text):
        rows = [row[2] for row in semantic_rows(m.group())]
        for idx, line in enumerate(rows):
            if 'Ljava/util/stream/Stream;->filter(Ljava/util/function/Predicate;)Ljava/util/stream/Stream;' not in line:
                continue
            args_m = re.search(r'\{([^}]*)\}', line)
            if not args_m:
                continue
            raw_args = args_m.group(1).strip()
            if '..' in raw_args:
                pred_reg = raw_args.split('..', 1)[1].strip()
            else:
                parts = [x.strip() for x in raw_args.split(',') if x.strip()]
                if len(parts) != 2:
                    continue
                pred_reg = parts[1]

            # Trace pred_reg backwards to either `invoke-custom` (LambdaMetafactory) or D8 desugared synthetic lambda class.
            for j in range(idx - 1, max(-1, idx - 16), -1):
                prev = rows[j]
                if prev == f'move-result-object {pred_reg}' and j > 0 and rows[j - 1].startswith('invoke-custom'):
                    ic = rows[j - 1]
                    # Extract target method handle `@Lcom/android/nfc/<owner>;-><sig>`
                    handles = re.findall(r'@L' + re.escape(NFC_ROOT) + r'([^;]+);->([^\s,"]+\([^\s,"]*\)[^\s,)\}]+)', ic)
                    for owner, sig in handles:
                        target_file = one(decoded.glob('smali*/' + NFC_ROOT + owner + '.smali'), owner)
                        t_text = target_file.read_text(encoding='utf-8')
                        t_methods = [tm.group() for tm in METHOD.finditer(t_text) if tm.group().splitlines()[0].split()[-1] == sig]
                        if len(t_methods) == 1 and _is_offhost_sim_predicate_body(t_methods[0]):
                            found.add((owner, sig))
                    break
                inst_m = re.match(
                    rf'^(?:new-instance|sget-object) {re.escape(pred_reg)}, L{re.escape(NFC_ROOT)}(cardemulation/RegisteredAidCache\$\$[A-Za-z0-9_$]*Lambda[A-Za-z0-9_$]*);',
                    prev,
                )
                if inst_m:
                    owner = inst_m.group(1)
                    lam_file = one(decoded.glob('smali*/' + NFC_ROOT + owner + '.smali'), owner)
                    lam_text = lam_file.read_text(encoding='utf-8')
                    if '.implements Ljava/util/function/Predicate;' not in lam_text:
                        raise RuntimeError('Synthetic filter target does not implement Predicate: ' + owner)
                    test_methods = [
                        tm.group() for tm in METHOD.finditer(lam_text)
                        if tm.group().splitlines()[0].split()[-1] == 'test(Ljava/lang/Object;)Z'
                    ]
                    t_body = one(test_methods, owner + ' test(Object)Z')
                    if _is_offhost_sim_predicate_body(t_body):
                        found.add((owner, 'test(Ljava/lang/Object;)Z'))
                    break
                if re.match(rf'^\S+\s+{re.escape(pred_reg)}(?:,|$)', prev) and not prev.startswith(('invoke-', 'if-', 'iput', 'sput', 'aput', 'check-cast')):
                    break

    return one(found, 'RegisteredAidCache off-host SIM filter lambda')


def resolve_getters(decoded):
    lambda_site = locate_aid_filter_lambda(decoded)
    if lambda_site in STATIC_GETTERS:
        raise RuntimeError('Dynamic lambda site collides with static getter contract: ' + repr(lambda_site))
    return {**STATIC_GETTERS, lambda_site: 1}


def apdu_origin(rows, index, reg, visited=None):
    """Trace the current receiver's nearest local definition, rejecting drift."""
    visited = set() if visited is None else visited
    if (index, reg) in visited:
        raise RuntimeError('Cyclic service receiver provenance')
    visited.add((index, reg))
    for j in range(index - 1, -1, -1):
        row = rows[j][2]
        m = re.match(r'(\S+) ' + re.escape(reg) + r'(?:,|$)', row)
        if not m:
            continue
        op = m[1]
        if op.startswith(('invoke', 'if-', 'return', 'iput', 'sput', 'aput', 'monitor', 'packed-switch', 'sparse-switch')):
            continue
        if op == 'check-cast' and row == 'check-cast ' + reg + ', ' + APDU:
            return
        if op == 'iget-object' and row.endswith(':' + APDU):
            return
        if op == 'move-result-object' and j > 0 and rows[j - 1][2].startswith('invoke-') and rows[j - 1][2].endswith(')' + APDU):
            return
        if op.startswith('move-object'):
            src = one(re.findall(r', ([vp]\d+)$', row), 'object move source')
            return apdu_origin(rows, j, src, visited)
        raise RuntimeError('Getter receiver lacks proven ApduServiceInfo source: ' + row)
    raise RuntimeError('Getter receiver has no supported local source: ' + reg)


def offhost(body, expected_count):
    rows = semantic_rows(body)
    found = [(i, r) for i, r in enumerate(rows) if r[2].startswith('invoke-') and (APDU + '->getOffHostSecureElement(' in r[2] or R + '->offHost(' in r[2])]
    if len(found) != expected_count:
        raise RuntimeError(f'Expected {expected_count} supported original+patched off-host getters, got {len(found)}')
    changes = []
    original = patched = 0
    for i, row in found:
        ours = R + '->offHost(' in row[2]
        target = R + '->offHost(Ljava/lang/Object;)Ljava/lang/String;' if ours else APDU + '->getOffHostSecureElement()Ljava/lang/String;'
        reg = single_register(row[2], 'invoke-static' if ours else 'invoke-virtual', target)
        if i + 1 >= len(rows) or not re.fullmatch(r'move-result-object [vp]\d+', rows[i + 1][2]):
            raise RuntimeError('Off-host getter result adjacency changed')
        apdu_origin(rows, i, reg)
        if ours:
            patched += 1
        else:
            original += 1
            code = row[2].replace('invoke-virtual', 'invoke-static', 1).replace(target, R + '->offHost(Ljava/lang/Object;)Ljava/lang/String;')
            changes.append((row[0], row[1], '    ' + code + '\n'))
    for start, end, text in reversed(changes):
        body = body[:start] + text + body[end:]
    return body, original, patched
