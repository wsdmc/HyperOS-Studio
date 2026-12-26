"""Revalidate owned hooks in the current decoded carrier before reusing them."""
import re

INITIALIZE = 'Lcom/android/internal/tristate/TristatePolicy;->initialize(Ljava/lang/Object;)V'
ENSURE = 'Lcom/android/internal/tristate/TristateEntry;->ensure(Landroid/content/Context;Ljava/util/List;)V'
MOVE = re.compile(r'move-object(?:/from16|/16)? ([vp]\d+), ([vp]\d+)')


def _registers(body, native):
    layout = native.register_layout(body)

    def physical(reg):
        value = int(reg[1:]) + (layout['locals'] if reg.startswith('p') else 0)
        if value >= layout['total']:
            raise RuntimeError('Owned hook uses a register outside the current method')
        return value

    return layout, physical


def _arguments(row, call, physical):
    match = re.fullmatch(r'invoke-static(/range)? \{([^}]+)\}, ' + re.escape(call), row)
    if not match:
        raise RuntimeError('Owned hook has an unsupported invocation')
    if match[1]:
        bounds = re.fullmatch(r'([vp]\d+) \.\. ([vp]\d+)', match[2])
        if not bounds:
            raise RuntimeError('Owned hook range is malformed')
        first, last = physical(bounds[1]), physical(bounds[2])
        return list(range(first, last + 1))
    values = match[2].split(', ')
    if any(not re.fullmatch(r'[vp]\d+', reg) for reg in values):
        raise RuntimeError('Owned hook arguments are malformed')
    return [physical(reg) for reg in values]


def _origins(rows, layout, physical):
    origins = {layout['locals'] + i: i for i in range(layout['parameter_words'])}
    for row in rows:
        move = MOVE.fullmatch(row)
        if not move:
            raise RuntimeError('Owned initialization is behind executable policy logic')
        destination, source = physical(move[1]), physical(move[2])
        origin = origins.get(source)
        origins.pop(destination, None)
        if origin is not None:
            origins[destination] = origin
    return origins


def initialization(body, native):
    rows = [row for _, _, row in native.semantic_rows(body)]
    calls = [i for i, row in enumerate(rows) if INITIALIZE in row]
    if not calls:
        return False
    index = native.one(calls, 'owned systemReady initialization')
    layout, physical = _registers(body, native)
    origins = _origins(rows[:index], layout, physical)
    arguments = _arguments(rows[index], INITIALIZE, physical)
    if [origins.get(reg) for reg in arguments] != [0]:
        raise RuntimeError('Owned initialization no longer receives original policy instance')
    return True


def settings_parameters(body, native):
    layout, physical = _registers(body, native)
    incoming = {layout['locals'], layout['locals'] + 1}
    writes = ('move', 'const', 'new-', 'iget', 'sget', 'aget', 'array-length', 'instance-of',
              'add-', 'sub-', 'mul-', 'div-', 'rem-', 'and-', 'or-', 'xor-', 'shl-', 'shr-',
              'ushr-', 'neg-', 'not-')
    for _, _, row in native.semantic_rows(body):
        instruction = re.match(r'(\S+)\s+([vp]\d+)', row)
        if instruction and instruction[1].startswith(writes) and physical(instruction[2]) in incoming:
            raise RuntimeError('Settings filter overwrites incoming Context/List; needs updated exit adapter')


def settings_exits(body, native):
    rows = [row for _, _, row in native.semantic_rows(body)]
    calls = [i for i, row in enumerate(rows) if ENSURE in row]
    if not calls:
        return False
    settings_parameters(body, native)
    layout, physical = _registers(body, native)
    exits = [i for i, row in enumerate(rows) if row == 'return-void']
    if not exits or calls != [i - 1 for i in exits]:
        raise RuntimeError('Owned Settings entry hook must immediately precede every normal exit')
    for index in calls:
        start = index
        while start and MOVE.fullmatch(rows[start - 1]):
            start -= 1
        origins = _origins(rows[start:index], layout, physical)
        arguments = _arguments(rows[index], ENSURE, physical)
        if [origins.get(reg) for reg in arguments] != [0, 1]:
            raise RuntimeError('Owned Settings hook no longer receives original Context/List')
    return True
