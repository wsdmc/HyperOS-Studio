"""Prove the small supported SystemProperties getter control/data-flow contract.

Every reachable instruction and return is checked using symbolic original key,
default and native result values. Unknown opcodes, loops, dead instructions,
unresolved reflection provenance and malformed exception edges fail closed.
"""
import re

NATIVE = 'Landroid/os/SystemProperties;->get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;'
REFLECT = 'Ljava/lang/reflect/Method;->invoke(Ljava/lang/Object;[Ljava/lang/Object;)Ljava/lang/Object;'
KEY, DEFAULT, RESULT = ('key',), ('default',), ('native-result',)
NULL = ('number', 0)


def validate(body, class_owner, h):
    layout = h.register_layout(body)
    if layout['parameter_types'] != ['L', 'L'] or layout['parameter_words'] != 2:
        raise RuntimeError('SystemProperties getter descriptor/frame changed')
    rows, labels, catches = [], {}, []
    for _, _, row in h.semantic_rows(body):
        if row.startswith(':'):
            if row in labels or not re.fullmatch(r':[\w.$-]+', row):
                raise RuntimeError('SystemProperties getter duplicate/invalid label')
            labels[row] = len(rows)
        elif row.startswith('.catch '):
            match = re.fullmatch(r'\.catch (L[^;]+;) \{(\S+) \.\. (\S+)\} (\S+)', row)
            allowed = {'Ljava/lang/IllegalArgumentException;', 'Ljava/lang/Exception;',
                       'Ljava/lang/ReflectiveOperationException;', 'Ljava/lang/ClassNotFoundException;',
                       'Ljava/lang/NoSuchMethodException;', 'Ljava/lang/IllegalAccessException;',
                       'Ljava/lang/reflect/InvocationTargetException;'}
            if not match or match[1] not in allowed:
                raise RuntimeError('SystemProperties getter unknown exception handler')
            catches.append((match[2], match[3], match[4], match[1]))
        elif row.startswith('.'):
            raise RuntimeError('SystemProperties getter unknown payload/control flow')
        elif row != 'nop':
            rows.append(row.replace('const-string/jumbo ', 'const-string '))
    if not rows:
        raise RuntimeError('SystemProperties getter empty body')
    ranges = []
    for start, end, target, exception_type in catches:
        if any(label not in labels for label in (start, end, target)):
            raise RuntimeError('SystemProperties getter undefined catch edge')
        span = labels[start], labels[end], labels[target]
        if not (0 <= span[0] < span[1] <= len(rows) and 0 <= span[2] < len(rows)) or span[0] <= span[2] < span[1]:
            raise RuntimeError('SystemProperties getter malformed catch range')
        ranges.append((*span, exception_type))

    def register(name):
        match = re.fullmatch(r'([vp])(\d+)', name)
        if not match:
            raise RuntimeError('SystemProperties getter unknown register')
        offset = int(match[2])
        if match[1] == 'p' and offset >= 2:
            raise RuntimeError('SystemProperties getter invalid parameter alias')
        value = offset + (layout['locals'] if match[1] == 'p' else 0)
        if value >= layout['total']:
            raise RuntimeError('SystemProperties getter register outside frame')
        return value

    def edge(label):
        if label not in labels or labels[label] >= len(rows):
            raise RuntimeError('SystemProperties getter undefined branch edge')
        return labels[label]

    def operands(values, is_range):
        if is_range:
            match = re.fullmatch(r'([vp]\d+) \.\. ([vp]\d+)', values)
            if not match:
                raise RuntimeError('SystemProperties getter invalid invoke range')
            start, end = register(match[1]), register(match[2])
            if end < start or end - start > 5:
                raise RuntimeError('SystemProperties getter invalid invoke extent')
            return list(range(start, end + 1))
        result = [register(value.strip()) for value in values.split(',') if value.strip()]
        if len(result) > 5 or any(value > 15 for value in result):
            raise RuntimeError('SystemProperties getter invalid invoke encoding')
        return result

    # State holds immutable symbolic values and array payloads. Branches and
    # every applicable catch are explored with independent copies of the frame.
    work = [(0, {layout['locals']: KEY, layout['locals'] + 1: DEFAULT}, {}, None, None, 'unattempted', 0, frozenset())]
    reached, returns, native_calls = set(), 0, set()
    states = 0
    while work:
        pc, regs, heap, pending, exception, phase, calls, history = work.pop()
        states += 1
        if states > 4096 or pc in history or not 0 <= pc < len(rows):
            raise RuntimeError('SystemProperties getter cyclic/unknown control flow')
        history = history | {pc}
        reached.add(pc)
        row = rows[pc]

        def read(name):
            physical = register(name)
            if physical not in regs:
                raise RuntimeError('SystemProperties getter reads uninitialized register')
            return regs[physical]

        def values(indices):
            if any(index not in regs for index in indices):
                raise RuntimeError('SystemProperties getter reads uninitialized call argument')
            return [regs[index] for index in indices]

        def write(name, value):
            regs[register(name)] = value

        def enqueue(destination, result=pending, error=exception, mode=phase, count=calls):
            work.append((destination, dict(regs), dict(heap), result, error, mode, count, history))

        def throwing_call(thrown_types, count=calls):
            for thrown_type in thrown_types:
                handled = False
                for start, end, target, catch_type in ranges:
                    parent_match = catch_type == 'Ljava/lang/Exception;' or (
                        catch_type == 'Ljava/lang/ReflectiveOperationException;' and thrown_type != 'Ljava/lang/IllegalArgumentException;')
                    if start <= pc < end and (catch_type == thrown_type or parent_match):
                        handled = True
                        enqueue(target, None, ('exception',), 'failure', count)
                if not handled:
                    raise RuntimeError('SystemProperties getter native/reflection exception type has no fallback')

        def array(value, kind):
            if not value or value[0] != 'array' or value[1] not in heap or heap[value[1]][0] != kind:
                raise RuntimeError('SystemProperties getter unknown reflection array')
            return heap[value[1]][1]

        if exception is not None and not row.startswith('move-exception '):
            raise RuntimeError('SystemProperties getter handler must receive original exception')
        if pending is not None and not row.startswith('move-result'):
            # Diagnostic append/Log return values may be discarded. The native
            # property result must be consumed immediately and returned intact.
            if pending[1] == RESULT:
                raise RuntimeError('SystemProperties getter discards native result')
            pending = None
        if match := re.fullmatch(r'sget-boolean ([vp]\d+), ' + re.escape(class_owner) + r'->isSupportGet:Z', row):
            write(match[1], ('support-flag',))
        elif match := re.fullmatch(r'const-string ([vp]\d+), "((?:\\.|[^"\\])*)"', row):
            write(match[1], ('literal', match[2]))
        elif match := re.fullmatch(r'const(?:/4|/16)? ([vp]\d+), (-?(?:0x[0-9a-f]+|\d+))', row):
            write(match[1], ('number', int(match[2], 0)))
        elif match := re.fullmatch(r'const-class ([vp]\d+), (L[^;]+;)', row):
            write(match[1], ('class', match[2]))
        elif match := re.fullmatch(r'move-object(?:/from16|/16)? ([vp]\d+), ([vp]\d+)', row):
            write(match[1], read(match[2]))
        elif match := re.fullmatch(r'move-result(-object)? ([vp]\d+)', row):
            if pending is None or bool(match[1]) != (pending[0] == 'object'):
                raise RuntimeError('SystemProperties getter malformed result flow')
            write(match[2], pending[1])
            pending = None
        elif match := re.fullmatch(r'move-exception ([vp]\d+)', row):
            if exception is None:
                raise RuntimeError('SystemProperties getter invalid exception entry')
            write(match[1], exception)
            exception = None
        elif match := re.fullmatch(r'check-cast ([vp]\d+), Ljava/lang/String;', row):
            if read(match[1]) != RESULT:
                raise RuntimeError('SystemProperties getter unknown cast result')
        elif match := re.fullmatch(r'if-(eqz|nez) ([vp]\d+), (\S+)', row):
            condition = read(match[2])
            destination = edge(match[3])
            if condition != ('support-flag',):
                raise RuntimeError('SystemProperties getter unknown branch condition')
            if phase != 'unattempted':
                raise RuntimeError('SystemProperties getter repeated/late support condition')
            enqueue(destination, mode='disabled' if match[1] == 'eqz' else 'enabled')
            enqueue(pc + 1, mode='enabled' if match[1] == 'eqz' else 'disabled')
            continue
        elif match := re.fullmatch(r'goto(?:/16|/32)? (\S+)', row):
            enqueue(edge(match[1]))
            continue
        elif match := re.fullmatch(r'new-instance ([vp]\d+), Ljava/lang/StringBuilder;', row):
            if phase != 'failure':
                raise RuntimeError('SystemProperties getter unexpected diagnostic path')
            write(match[1], ('builder', pc))
        elif match := re.fullmatch(r'new-array ([vp]\d+), ([vp]\d+), (\[Ljava/lang/(?:Class|Object);)', row):
            length = read(match[2])
            if length != ('number', 2):
                raise RuntimeError('SystemProperties getter reflection array length changed')
            heap[pc] = (match[3], (NULL, NULL))
            write(match[1], ('array', pc))
        elif match := re.fullmatch(r'aput-object ([vp]\d+), ([vp]\d+), ([vp]\d+)', row):
            value, reference, position = read(match[1]), read(match[2]), read(match[3])
            if reference[0] != 'array' or reference[1] not in heap or position not in (('number', 0), ('number', 1)):
                raise RuntimeError('SystemProperties getter unknown array write')
            kind, data = heap[reference[1]]
            data = list(data)
            data[position[1]] = value
            heap[reference[1]] = (kind, tuple(data))
        elif match := re.fullmatch(r'filled-new-array(/range)? \{([^}]*)\}, (\[Ljava/lang/(?:Class|Object);)', row):
            data = values(operands(match[2], match[1]))
            if len(data) != 2:
                raise RuntimeError('SystemProperties getter reflection array arguments changed')
            heap[pc] = (match[3], tuple(data))
            pending = ('object', ('array', pc))
        elif match := re.fullmatch(r'invoke-(static|virtual|direct)(/range)? \{([^}]*)\}, (\S+)', row):
            args = values(operands(match[3], match[2]))
            member, opcode = match[4], match[1]
            if member == NATIVE and opcode == 'static':
                if args != [KEY, DEFAULT] or calls or phase != 'enabled':
                    raise RuntimeError('SystemProperties getter must forward original key/default once')
                native_calls.add(pc)
                calls += 1
                throwing_call(['Ljava/lang/IllegalArgumentException;'], count=calls)
                phase, pending = 'native-success', ('object', RESULT)
            elif member == 'Ljava/lang/Class;->forName(Ljava/lang/String;)Ljava/lang/Class;' and opcode == 'static':
                if args != [('literal', 'android.os.SystemProperties')]:
                    raise RuntimeError('SystemProperties getter reflected class changed')
                throwing_call(['Ljava/lang/ClassNotFoundException;'])
                pending = ('object', ('class', 'Landroid/os/SystemProperties;'))
            elif member in ('Ljava/lang/Class;->getMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;',
                            'Ljava/lang/Class;->getDeclaredMethod(Ljava/lang/String;[Ljava/lang/Class;)Ljava/lang/reflect/Method;') and opcode == 'virtual':
                if len(args) != 3 or args[:2] != [('class', 'Landroid/os/SystemProperties;'), ('literal', 'get')]:
                    raise RuntimeError('SystemProperties getter reflected method changed')
                if array(args[2], '[Ljava/lang/Class;') != (('class', 'Ljava/lang/String;'),) * 2:
                    raise RuntimeError('SystemProperties getter reflected signature changed')
                throwing_call(['Ljava/lang/NoSuchMethodException;'])
                pending = ('object', ('method', 'system-get'))
            elif member == REFLECT and opcode == 'virtual':
                if len(args) != 3 or args[:2] != [('method', 'system-get'), NULL] or calls or phase != 'enabled':
                    raise RuntimeError('SystemProperties getter reflected target/receiver changed')
                if array(args[2], '[Ljava/lang/Object;') != (KEY, DEFAULT):
                    raise RuntimeError('SystemProperties getter reflected key/default changed')
                native_calls.add(pc)
                calls += 1
                throwing_call(['Ljava/lang/IllegalAccessException;', 'Ljava/lang/IllegalArgumentException;',
                               'Ljava/lang/reflect/InvocationTargetException;'], count=calls)
                phase, pending = 'native-success', ('object', RESULT)
            elif member == 'Ljava/lang/StringBuilder;-><init>()V' and opcode == 'direct':
                if phase != 'failure' or len(args) != 1 or args[0][0] != 'builder':
                    raise RuntimeError('SystemProperties getter unknown diagnostic constructor')
            elif member in ('Ljava/lang/StringBuilder;->append(Ljava/lang/String;)Ljava/lang/StringBuilder;',
                            'Ljava/lang/StringBuilder;->append(Ljava/lang/Object;)Ljava/lang/StringBuilder;') and opcode == 'virtual':
                if phase != 'failure' or len(args) != 2 or args[0][0] != 'builder':
                    raise RuntimeError('SystemProperties getter unknown diagnostic append')
                pending = ('object', args[0])
            elif member == 'Ljava/lang/Object;->toString()Ljava/lang/String;' and opcode == 'virtual':
                if phase != 'failure' or args != [('exception',)]:
                    raise RuntimeError('SystemProperties getter unknown exception formatting')
                pending = ('object', ('diagnostic',))
            elif member == 'Ljava/lang/StringBuilder;->toString()Ljava/lang/String;' and opcode == 'virtual':
                if phase != 'failure' or len(args) != 1 or args[0][0] != 'builder':
                    raise RuntimeError('SystemProperties getter unknown diagnostic result')
                pending = ('object', ('diagnostic',))
            elif member == 'Landroid/util/Log;->e(Ljava/lang/String;Ljava/lang/String;)I' and opcode == 'static':
                if phase != 'failure' or len(args) != 2 or args[0][0] != 'literal' or args[1] != ('diagnostic',):
                    raise RuntimeError('SystemProperties getter unknown diagnostic logging')
                pending = ('scalar', ('number', 0))
            else:
                raise RuntimeError('SystemProperties getter unknown invocation/provenance: ' + member)
        elif match := re.fullmatch(r'return-object ([vp]\d+)', row):
            value = read(match[1])
            if phase not in ('native-success', 'disabled', 'failure'):
                raise RuntimeError('SystemProperties getter bypasses supported native call')
            if value != (RESULT if phase == 'native-success' else DEFAULT):
                raise RuntimeError('SystemProperties getter return must preserve native result or original default')
            if phase == 'native-success' and calls != 1:
                raise RuntimeError('SystemProperties getter inconsistent successful call')
            returns += 1
            continue
        else:
            raise RuntimeError('SystemProperties getter unknown instruction/control flow: ' + row)
        enqueue(pc + 1, pending, exception, phase, calls)
    if reached != set(range(len(rows))) or not returns or len(native_calls) != 1:
        raise RuntimeError('SystemProperties getter dead/incomplete/ambiguous flow')
    return {'original_arguments_forwarded': True, 'native_result_preserved': True,
            'fallback_original_default': True, 'reflection_provenance_checked': True}
