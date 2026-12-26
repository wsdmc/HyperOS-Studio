#!/usr/bin/env python3
"""Restore the retired Tango edits, then stage the reference post-fs-data port."""
from __future__ import annotations
import argparse
from dataclasses import dataclass
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import stat
import struct
import sys

class PatchError(ValueError):
    pass

HERE = Path(__file__).resolve().parent
PORT = HERE.parents[1]
FAKE = "ro.vendor.mi_fake_32bit_support"
LAZY = "ro.vendor.mi_support_zygote32_lazyload"
MI_RC = "system_ext/etc/init/mi-32bit-trans.rc"
TRANSLATOR = "system_ext/bin/tango_translator"
HELPER = "system_ext/bin/op13-tango-postfs"
NATIVE_RC = "system_ext/etc/init/op13-tango-postfs.rc"
REGISTER = "/proc/sys/fs/binfmt_misc/register"
ABI_KEY = re.compile(r"ro\.(?:(?:system|system_ext|product|vendor|odm)\.)?product\.cpu\.abilist(32|64)?")
OLD_VALUES = {FAKE: "true", LAZY: "false", "ro.zygote": "zygote64_32"}
ABI = {"": "arm64-v8a,armeabi-v7a,armeabi", "32": "armeabi-v7a,armeabi", "64": "arm64-v8a"}
INIT = """# Reference: 一加13-hyperos-tango转译.zip v1.0 post-fs-data.sh/service.sh
# The synchronous helper never uses the property/ctl socket.
on post-fs-data
    mkdir /data/tango 0755 root root
    mkdir /data/tango/log 0777 root root
    mkdir /data/tango/pretrans_log 0777 root root
    restorecon /data/tango /data/tango/log /data/tango/pretrans_log
    exec_start op13-tango-postfs

service op13-tango-postfs /system_ext/bin/op13-tango-postfs
    disabled
    oneshot
    user root
    group root
    seclabel u:r:init:s0
    timeout_period 10

# Magisk service.sh equivalent: asynchronous late_start, socket existence guard.
service op13-tango-fallback /system_ext/bin/op13-tango-postfs --fallback
    class late_start
    oneshot
    user root
    group root
    seclabel u:r:init:s0
    timeout_period 5
"""

def safe(path: Path, *, kind: str = "file", missing: bool = False) -> Path:
    path = Path(os.path.abspath(path))
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise PatchError(f"拒绝符号链接路径：{path}")
    if any(c in str(path) for c in "\t\r\n\x00"):
        raise PatchError(f"路径含控制字符：{path}")
    if not path.exists() and missing:
        return path
    if (kind == "file" and not path.is_file()) or (kind == "dir" and not path.is_dir()):
        raise PatchError(f"缺少普通{kind}：{path}")
    if kind == "file" and path.stat().st_nlink != 1:
        raise PatchError(f"拒绝多重硬链接：{path}")
    return path


def read_text(path: Path) -> str:
    with safe(path).open(encoding="utf-8", newline="") as stream:
        value = stream.read()
    if "\x00" in value:
        raise PatchError(f"文本含零字节：{path}")
    return value


def read_scanned_rc(path: Path, project: Path) -> str:
    # ROM init ships aliases such as init.boringssl.no_zygote.rc. They are
    # read-only scan inputs, never mutation targets; resolve inside this ROM.
    if not path.is_symlink():
        return read_text(path)
    target = os.readlink(path)
    if target.startswith("/system/"):
        resolved = project / "system/system" / target.removeprefix("/system/")
    elif target.startswith("/"):
        resolved = project / target.lstrip("/")
    else:
        resolved = path.parent / target
    resolved = Path(os.path.abspath(resolved))
    if not resolved.is_relative_to(project):
        raise PatchError(f"init 链接越出当前工程：{path}")
    return read_text(resolved)


def elf_contract(path: Path, *, translator: bool) -> None:
    data = safe(path).read_bytes()
    elf_class, machine, minimum = (2, 183, 64) if translator else (1, 40, 52)
    if len(data) < minimum or data[:7] != b"\x7fELF" + bytes((elf_class, 1, 1)):
        raise PatchError(f"ELF ABI 不支持：{path}")
    e_type, e_machine, e_version = struct.unpack_from("<HHI", data, 16)
    if e_type not in (2, 3) or e_machine != machine or e_version != 1:
        raise PatchError(f"ELF 机器类型不支持：{path}")
    if translator:
        phoff = struct.unpack_from("<Q", data, 32)[0]
        ehsize, phsize, phnum = struct.unpack_from("<HHH", data, 52)
    else:
        phoff = struct.unpack_from("<I", data, 28)[0]
        ehsize, phsize, phnum = struct.unpack_from("<HHH", data, 40)
    expected_phsize = 56 if translator else 32
    if ehsize != minimum or phsize != expected_phsize or not 0 < phnum < 256:
        raise PatchError(f"ELF 程序头结构不支持：{path}")
    if phoff < minimum or phoff + phsize * phnum > len(data):
        raise PatchError(f"ELF 程序头越界：{path}")
    executable = False
    interpreters = []
    for index in range(phnum):
        offset = phoff + phsize * index
        if translator:
            p_type, flags, p_offset, _, _, filesz, memsz, _ = struct.unpack_from("<IIQQQQQQ", data, offset)
        else:
            p_type, p_offset, _, _, filesz, memsz, flags, _ = struct.unpack_from("<IIIIIIII", data, offset)
        if p_offset + filesz > len(data) or (p_type == 1 and filesz > memsz):
            raise PatchError(f"ELF 段越界：{path}")
        executable |= p_type == 1 and bool(flags & 1) and filesz > 0
        if p_type == 3:
            interpreters.append(data[p_offset:p_offset + filesz].rstrip(b"\x00"))
        if translator and p_type == 2:
            if filesz % 16:
                raise PatchError(f"ELF 动态表结构不支持：{path}")
            for at in range(p_offset, p_offset + filesz, 16):
                tag, _ = struct.unpack_from("<QQ", data, at)
                if tag == 0:
                    break
                if tag == 1:
                    raise PatchError(f"translator 新增动态库依赖，需重新审查：{path}")
    if not executable or (translator and interpreters) or (not translator and interpreters != [b"/system/bin/linker"]):
        raise PatchError(f"ELF 启动链不支持：{path}")


@dataclass
class Block:
    start: int
    end: int
    header: str
    commands: list[list[str]]


def rc_blocks(text: str, path: Path) -> list[Block]:
    lines = text.splitlines(keepends=True)
    starts = [n for n, line in enumerate(lines)
              if line.strip() and not line.lstrip().startswith("#") and not line[0].isspace()]
    blocks = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(lines)
        header = lines[start].strip()
        commands = []
        for line in lines[start + 1:end]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            try:
                commands.append(shlex.split(line, comments=True))
            except ValueError as exc:
                raise PatchError(f"init 语法不支持：{path}: {exc}") from exc
        blocks.append(Block(start, end, header, commands))
    return blocks


def check_registration(command: list[str]) -> None:
    if len(command) != 3:
        raise PatchError("Tango binfmt 注册参数数量变化")
    fields = command[2].split(":")
    if len(fields) != 8 or fields[:4] != ["", "tango_translator", "M", ""]:
        raise PatchError("Tango binfmt 注册名称或类型变化")
    if fields[6] != "/system_ext/bin/tango_translator" or sorted(fields[7]) != sorted("POCF"):
        raise PatchError("Tango binfmt 解释器或 flags 变化")
    def decode(value: str) -> bytes:
        try:
            return value.encode("ascii").decode("unicode_escape").encode("latin1")
        except (UnicodeError, ValueError) as exc:
            raise PatchError("Tango binfmt magic/mask 格式不支持") from exc
    magic, mask = decode(fields[4]), decode(fields[5])
    expected_magic = b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00"
    expected_mask = b"\xff" * 7 + bytes(9) + b"\xfe\xff\xff\xff"
    if magic != expected_magic or mask != expected_mask:
        raise PatchError("Tango binfmt 目标 ARM32 ABI 变化")



def relevant(key: str) -> bool:
    return key in OLD_VALUES or ABI_KEY.fullmatch(key) is not None


def focused_props(data: str, path: Path) -> dict[str, str]:
    result = {}
    for line in data.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or '=' not in stripped:
            continue
        key, value = (s.strip() for s in stripped.split('=', 1))
        if not relevant(key):
            continue
        if key in result:
            raise PatchError(f'Tango 属性重复：{path}: {key}')
        result[key] = value
    return result


def restore_props(current: str, original: str, path: Path) -> tuple[str, list[dict]]:
    """Undo only property values owned by the retired module, preserving other bytes."""
    existing = focused_props(current, path)
    baseline = focused_props(original, path)
    changes = []
    lines = []
    for line in current.splitlines(keepends=True):
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or '=' not in stripped:
            lines.append(line)
            continue
        key, value = (s.strip() for s in stripped.split('=', 1))
        if key not in existing or value == baseline.get(key):
            lines.append(line)
            continue
        abi = ABI_KEY.fullmatch(key)
        prior = ABI[abi[1] or ''] if abi else OLD_VALUES[key]
        if value != prior:
            raise PatchError(f'属性已被另一修改改变，不能盲目撤销：{path}: {key}={value}')
        target = baseline.get(key)
        changes.append({'key': key, 'before': value, 'after': target})
        if target is not None:
            end = '\r\n' if line.endswith('\r\n') else ('\n' if line.endswith('\n') else '')
            lines.append(line[:len(line)-len(line.lstrip())] + key + '=' + target + end)
    return ''.join(lines), changes


def restore_rc(current: str, donor: str, path: Path) -> str:
    sources = [(b, c) for b in rc_blocks(donor, path) for c in b.commands
               if c[:2] == ['write', REGISTER]]
    targets = [(b, c) for b in rc_blocks(current, path) for c in b.commands
               if c[:2] == ['write', REGISTER]]
    if len(sources) != 1 or len(targets) != 1:
        raise PatchError('MI 转译注册块不唯一')
    source, command = sources[0]
    target, actual = targets[0]
    check_registration(command)
    if actual != command or source.header != f'on early-init && property:{FAKE}=true':
        raise PatchError('MI 转译注册参数或来源时机变化')
    if target.header not in (source.header, source.header.replace('early-init', 'late-fs')):
        raise PatchError('MI 转译注册块具有未知触发时机')
    lines = current.splitlines(keepends=True)
    lines[target.start] = lines[target.start].replace('on late-fs', 'on early-init', 1)
    return ''.join(lines)


def validate_topology(project: Path, restored: dict[str, str]) -> None:
    text = restored[MI_RC]
    blocks = rc_blocks(text, project / MI_RC)
    owners = [b for b in blocks if b.header.startswith('service zygote_mi_secondary ')]
    if len(owners) != 1 or ['disabled'] not in owners[0].commands:
        raise PatchError('原有 MI secondary Zygote 缺失或不是 disabled 服务')
    if owners[0].header.split()[2] != '/system/bin/app_process32':
        raise PatchError('MI secondary Zygote 启动程序变化')
    expected = {'zygote-start', 'property:ro.zygote=zygote64',
                f'property:{FAKE}=true', f'property:{LAZY}=false'}
    starts = [b for b in blocks if ['start', 'zygote_mi_secondary'] in b.commands]
    if not any(set(s.strip() for s in b.header.removeprefix('on ').split('&&')) == expected for b in starts):
        raise PatchError('MI zygote-start 的参考属性触发链变化')
    primary = read_text(project / 'system/system/etc/init/hw/init.rc')
    before = re.search(r'^\s*trigger\s+post-fs-data\s*$', primary, re.M)
    after = re.search(r'^\s*trigger\s+zygote-start\s*$', primary, re.M)
    if not before or not after or before.start() >= after.start():
        raise PatchError('未确认 post-fs-data 在 zygote-start 之前')
    odm = restored.get('odm/build.prop', read_text(project / 'odm/build.prop'))
    if focused_props(odm, project / 'odm/build.prop').get('ro.zygote') != 'zygote64':
        raise PatchError('底包原生 primary Zygote 不是已审查的 zygote64；拒绝强改模式')
    for part in ('system/system', 'system_ext', 'product', 'vendor', 'odm'):
        root = project / part / 'etc/init'
        if not root.is_dir():
            continue
        for path in root.rglob('*.rc'):
            if path.relative_to(project).as_posix() in (MI_RC, NATIVE_RC):
                continue
            raw = read_scanned_rc(path, project)
            if REGISTER in raw or re.search(r'^\s*service\s+zygote_tango\b', raw, re.M):
                raise PatchError(f'发现其它 Tango 注册器或旧额外服务：{path}')
    elf_contract(project / 'system/system/bin/app_process32', translator=False)


def metadata_module():
    spec = importlib.util.spec_from_file_location('tango_metadata', PORT / 'tools/partition_metadata.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def metadata_row(path: Path, key: str) -> str:
    rows = [line for line in read_text(path).splitlines()
            if line.strip() and not line.lstrip().startswith('#')
            and line.split()[0].replace('\\', '') == key]
    if len(rows) != 1:
        raise PatchError(f'原始 metadata 条目不唯一：{key}: {path}')
    return rows[0]


def prepare(project: Path, base: Path, donor: Path, contexts: Path, fsconfig: Path,
            donor_contexts: Path, donor_fsconfig: Path, stage: Path,
            helper: Path | None = None, rollback_only: bool = False) -> dict:
    project, base, donor, stage = [safe(p, kind='dir') for p in (project, base, donor, stage)]
    for source in (base, donor, stage):
        if source == project or source.is_relative_to(project) or project.is_relative_to(source):
            raise PatchError('工程、来源或暂存目录重叠')
    if any(stage.iterdir()):
        raise PatchError('暂存目录不是空目录')
    paths = [safe(p) for p in (contexts, fsconfig, donor_contexts, donor_fsconfig)]
    contexts, fsconfig, donor_contexts, donor_fsconfig = paths
    if not contexts.is_relative_to(project) or not fsconfig.is_relative_to(project):
        raise PatchError('目标 metadata 不属于当前工程')
    if not donor_contexts.is_relative_to(donor) or not donor_fsconfig.is_relative_to(donor):
        raise PatchError('原始 metadata 不属于当前 Xiaomi 来源')
    if not (project / MI_RC).exists():
        return {'schema': 2, 'status': 'skipped', 'reason': '当前工程缺少 MI 转译 RC'}
    restored = {}
    prop_changes = []
    warnings = []
    for part in ('system/system', 'system_ext', 'product', 'vendor', 'odm'):
        source = base if part in ('vendor', 'odm') else donor
        for suffix in ('build.prop', 'etc/build.prop'):
            relative = f'{part}/{suffix}'
            target = safe(project / relative, missing=True)
            origin = safe(source / relative, missing=True)
            if not target.exists():
                continue
            if not origin.exists():
                warnings.append(f'原始属性文件缺失，仅跳过局部恢复：{relative}')
                continue
            value, changes = restore_props(read_text(target), read_text(origin), target)
            restored[relative] = value
            prop_changes.extend(dict(path=relative, **row) for row in changes)
    restored[MI_RC] = restore_rc(read_text(project / MI_RC), read_text(donor / MI_RC), project / MI_RC)
    source_translator = safe(donor / TRANSLATOR)
    elf_contract(source_translator, translator=True)
    if not rollback_only:
        validate_topology(project, restored)
        if helper is None:
            raise PatchError('缺少从源码构建的原生 helper')
        helper = safe(helper)
        elf_contract(helper, translator=True)
        present = set()
        for relative, text in restored.items():
            if relative.endswith('.prop'):
                present.update(focused_props(text, project / relative))
        # init creates missing flags at this event. The helper only updates
        # already allocated read-only properties, avoiding a second trie allocator.
        initial = ''.join(f'    setprop {key} {OLD_VALUES[key]}\n'
                          for key in (FAKE, LAZY) if key not in present)
        restored[NATIVE_RC] = INIT.replace('on post-fs-data\n', 'on post-fs-data\n' + initial)
    rows_c = [metadata_row(donor_contexts, '/' + TRANSLATOR)]
    rows_f = [metadata_row(donor_fsconfig, TRANSLATOR)]
    if rows_c[0].split()[-1] != 'u:object_r:system_lib_file:s0':
        raise PatchError('原生 Tango 转译器标签变化')
    if not rollback_only:
        rows_c += ['/' + HELPER + ' u:object_r:init_exec:s0',
                   '/' + NATIVE_RC + ' u:object_r:system_file:s0']
        rows_f += [HELPER + ' 0 0 0755', NATIVE_RC + ' 0 0 0644']
    metadata = metadata_module()
    for path, rows, kind in ((contexts, rows_c, 'contexts'), (fsconfig, rows_f, 'fsconfig')):
        merged = metadata.merge_metadata(rows, metadata.read_lines(path), kind)
        metadata.normalize_lines_for_write(path, merged, kind)
    # Runtime contexts must agree with EROFS contexts after future restorecon.
    runtime = safe(project / 'system_ext/etc/selinux/system_ext_file_contexts')
    runtime_rows = metadata.merge_metadata(rows_c, metadata.read_lines(runtime), 'contexts')
    runtime_rows = metadata.normalize_lines_for_write(runtime, runtime_rows, 'contexts')
    restored[runtime.relative_to(project).as_posix()] = '\n'.join(runtime_rows) + '\n'
    copies = []
    files_dir = stage / 'files'
    files_dir.mkdir()
    for i, (relative, content) in enumerate(restored.items()):
        target = safe(project / relative, missing=True)
        output = files_dir / str(i)
        output.write_text(content, encoding='utf-8', newline='')
        if target.exists():
            mode = stat.S_IMODE(target.stat().st_mode)
            output.chmod(mode)
            if hasattr(os, 'chown'):
                os.chown(output, target.stat().st_uid, target.stat().st_gid)
        else:
            output.chmod(0o644)
        copies.append((str(output), str(target), 'preserve'))
    staged_translator = files_dir / 'tango_translator'
    staged_translator.write_bytes(source_translator.read_bytes())
    staged_translator.chmod(0o755)
    if hasattr(os, 'chown'):
        os.chown(staged_translator, int(rows_f[0].split()[1]), int(rows_f[0].split()[2]))
    copies.append((str(staged_translator), str(project / TRANSLATOR), '0755'))
    if not rollback_only:
        copies.append((str(helper), str(project / HELPER), '0755'))
    (stage / 'copies.tsv').write_text(''.join('\t'.join(row) + '\n' for row in copies), encoding='utf-8', newline='\n')
    (stage / 'contexts.patch').write_text('\n'.join(rows_c) + '\n', encoding='utf-8')
    (stage / 'fsconfig.patch').write_text('\n'.join(rows_f) + '\n', encoding='utf-8')
    return {'schema': 2, 'status': 'ready', 'reference': '一加13-hyperos-tango转译.zip v1.0',
            'old_tango_restored': True, 'rollback_only': rollback_only,
            'property_restorations': prop_changes, 'warnings': warnings,
            'translator_source': str(source_translator), 'translator_gid': int(rows_f[0].split()[2]),
            'event': None if rollback_only else 'post-fs-data',
            'fallback': None if rollback_only else 'late_start asynchronous oneshot; socket absence guard',
            'new_static_property_assignments': [], 'copies': [row[1] for row in copies]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('project', 'base', 'donor', 'contexts', 'fsconfig', 'donor-contexts', 'donor-fsconfig', 'stage'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--helper', type=Path)
    parser.add_argument('--rollback-only', action='store_true')
    args = parser.parse_args()
    try:
        result = prepare(**vars(args))
        (args.stage / 'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        for warning in result.get('warnings', []):
            print('! WARN: ' + warning, file=sys.stderr)
        if result['status'] == 'skipped':
            print('! WARN: ' + result['reason'], file=sys.stderr)
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print('! Tango 预检失败：' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
