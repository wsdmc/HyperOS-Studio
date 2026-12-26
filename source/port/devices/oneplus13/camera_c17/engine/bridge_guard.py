from native import Elf, Unsupported

REQUIRED_CLIENT_EXPORTS = (
    '_ZN7android8hardware15BnCameraService10onTransactEjRKNS_6ParcelEPS2_j',
    '_ZNK7android14CameraMetadata10getAndLockEv',
    '_ZNK7android14CameraMetadata6unlockEPK15camera_metadata',
    '_ZN7android14CameraMetadata6updateEjPKhm',
)


def reusable_bridge(current: bytes, reference: bytes | None = None):
    """Verify dynamic .dynsym ABI compatibility of target libcamera_client.so.

    Both libsatbridge.so and libop13tag.so are freshly compiled from C source
    against the renamed target libcamera_hyp.so during build.py, so OTA codegen
    changes inside .text/.rodata are safe as long as the exported C++/Binder
    entry points, SONAME slot, and libbinder dependency remain intact.
    """
    from advanced import replace_dynamic_string

    b = Elf(current)
    if b.elf['e_type'] != 'ET_DYN':
        raise Unsupported('libcamera_client.so 必须是 ET_DYN 共享库')
    if b.soname != 'libcamera_client.so':
        raise Unsupported(f'libcamera_client.so DT_SONAME 异常：{b.soname!r}')
    if 'libbinder.so' not in b.needed:
        raise Unsupported('libcamera_client.so 缺少 libbinder.so 依赖，无法解析 IPCThreadState')

    dynsym = b.elf.get_section_by_name('.dynsym')
    if not dynsym:
        raise Unsupported('libcamera_client.so 缺少 .dynsym 动态符号表')

    exported_funcs = {}
    for sym in dynsym.iter_symbols():
        if not sym.name or sym['st_shndx'] == 'SHN_UNDEF':
            continue
        if (sym['st_info']['type'] == 'STT_FUNC'
                and sym['st_info']['bind'] in ('STB_GLOBAL', 'STB_WEAK')
                and sym['st_other']['visibility'] in ('STV_DEFAULT', 'STV_PROTECTED')
                and sym['st_size'] > 0):
            exported_funcs[sym.name] = (int(sym['st_value']), int(sym['st_size']))

    missing = [name for name in REQUIRED_CLIENT_EXPORTS if name not in exported_funcs]
    if missing:
        raise Unsupported('标准 camera client 缺少桥接所需动态符号 ABI：' + ', '.join(missing))

    for name in REQUIRED_CLIENT_EXPORTS:
        va, sz = exported_funcs[name]
        b.offset(va, sz, executable=True)

    # Confirm in-place SONAME rewrite to libcamera_hyp.so is conflict-free.
    renamed = replace_dynamic_string(current, 'libcamera_client.so', 'libcamera_hyp.so', 'DT_SONAME')
    if Elf(renamed).soname != 'libcamera_hyp.so':
        raise Unsupported('libcamera_hyp.so SONAME 预校验失败')

    byte_identical = None
    if reference is not None:
        a = Elf(reference)
        byte_identical = True
        for sec_name in ('.text', '.rodata', '.dynsym', '.dynstr', '.data.rel.ro'):
            x = a.elf.get_section_by_name(sec_name)
            y = b.elf.get_section_by_name(sec_name)
            if not x or not y or x.data() != y.data():
                byte_identical = False
                break

    return dict(
        reused=True,
        byte_identical=byte_identical,
        soname=b.soname,
        verified_exports=list(REQUIRED_CLIENT_EXPORTS),
        needed_binder=True,
        reason='标准 client 动态符号表、可执行映射、SONAME 重写及 libbinder 依赖 ABI 核验通过',
    )


