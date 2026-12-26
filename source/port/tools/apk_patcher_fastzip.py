#!/usr/bin/env python3
"""Fast streaming raw-copy ZIP patcher, inline zipalign, contract verifier, and Win32 tree ops.

Eliminates redundant decompression/recompression, external zip/zipalign/unzip passes,
and slow MSYS2 cp/find tree operations while preserving exact ZIP entry ordering,
zipalign -P 16 4 alignment, and byte-identical APK Signing Blocks.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import ctypes
import json
import mmap
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

try:
    from apk_signing_block import (
        SIGNING_BLOCK_MAGIC,
        SigningBlockError,
        read_signing_block_file,
        validate_signing_block,
    )
except ImportError:
    import importlib.util

    _sb_path = Path(__file__).resolve().with_name("apk_signing_block.py")
    _sb_spec = importlib.util.spec_from_file_location("apk_signing_block", _sb_path)
    _sb_mod = importlib.util.module_from_spec(_sb_spec)
    assert _sb_spec and _sb_spec.loader
    _sb_spec.loader.exec_module(_sb_mod)
    SIGNING_BLOCK_MAGIC = _sb_mod.SIGNING_BLOCK_MAGIC
    SigningBlockError = _sb_mod.SigningBlockError
    read_signing_block_file = _sb_mod.read_signing_block_file
    validate_signing_block = _sb_mod.validate_signing_block


LFH_SIGNATURE = 0x04034B50
CD_SIGNATURE = 0x02014B50
ZIP64_EOCD_SIGNATURE = 0x06064B50
ZIP64_LOCATOR_SIGNATURE = 0x07064B50
EOCD_SIGNATURE = 0x06054B50

FLAG_DATA_DESCRIPTOR = 0x0008
FLAG_UTF8 = 0x0800
ZIP64_LIMIT_32 = 0xFFFFFFFF
ZIP64_LIMIT_16 = 0xFFFF

EXTRA_TAG_ZIP64 = 0x0001
EXTRA_TAG_ANDROID_ALIGN = 0xD935

CHUNK_SIZE = 1024 * 1024


class FastZipError(ValueError):
    pass


def _validate_entry_name(name: str) -> str:
    if not name or "\x00" in name or "\\" in name or "\r" in name or "\n" in name:
        raise FastZipError(f"不安全的归档条目名称：{name!r}")
    if name.startswith("/") or name.endswith("/"):
        raise FastZipError(f"不支持的路径或目录条目：{name!r}")
    parts = PurePosixPath(name).parts
    if any(part in ("", ".", "..") for part in parts):
        raise FastZipError(f"归档条目存在路径穿越：{name!r}")
    return name


def _decode_zip_name(raw_name: bytes, flag_bits: int) -> str:
    return raw_name.decode("utf-8" if (flag_bits & FLAG_UTF8) else "cp437")


def _strip_extra_fields(extra: bytes, *, strip_alignment: bool) -> bytes:
    """Preserve non-padding extra records; strip ZIP64 and (optionally) alignment padding."""
    if not extra:
        return b""
    out = bytearray()
    pos = 0
    length = len(extra)
    while pos + 4 <= length:
        tag, size = struct.unpack_from("<HH", extra, pos)
        if strip_alignment and tag == 0x0000 and size == 0:
            if not any(extra[pos:]):
                return bytes(out)
            pos += 4
            continue
        end = pos + 4 + size
        if end > length:
            if strip_alignment and not any(extra[pos:]):
                return bytes(out)
            out.extend(extra[pos:])
            return bytes(out)
        if tag == EXTRA_TAG_ZIP64 or (strip_alignment and tag == EXTRA_TAG_ANDROID_ALIGN):
            pos = end
            continue
        out.extend(extra[pos:end])
        pos = end
    if pos < length:
        if not (strip_alignment and not any(extra[pos:])):
            out.extend(extra[pos:])
    return bytes(out)


def _read_lfh(fp, header_offset: int, expected_name: str):
    """Read and validate Local File Header at header_offset."""
    fp.seek(header_offset)
    fixed = fp.read(30)
    if len(fixed) != 30:
        raise FastZipError(f"本地文件头截断（offset={header_offset}）")
    (
        sig,
        extract_ver,
        flag_bits,
        compress_type,
        dos_time,
        dos_date,
        crc,
        comp_size,
        uncomp_size,
        fname_len,
        extra_len,
    ) = struct.unpack("<IHHHHHIIIHH", fixed)
    if sig != LFH_SIGNATURE:
        raise FastZipError(f"本地文件头签名无效（offset={header_offset}）")
    raw_fname = fp.read(fname_len)
    if len(raw_fname) != fname_len:
        raise FastZipError(f"本地文件头文件名截断（offset={header_offset}）")
    raw_extra = fp.read(extra_len)
    if len(raw_extra) != extra_len:
        raise FastZipError(f"本地文件头扩展字段截断（offset={header_offset}）")
    decoded = _decode_zip_name(raw_fname, flag_bits)
    if decoded != expected_name:
        raise FastZipError(
            f"本地文件头与中央目录文件名不一致：{decoded!r} != {expected_name!r}"
        )
    data_offset = header_offset + 30 + fname_len + extra_len
    return {
        "extract_ver": extract_ver,
        "flag_bits": flag_bits,
        "compress_type": compress_type,
        "dos_time": dos_time,
        "dos_date": dos_date,
        "crc": crc,
        "comp_size": comp_size,
        "uncomp_size": uncomp_size,
        "raw_fname": raw_fname,
        "raw_extra": raw_extra,
        "data_offset": data_offset,
    }


def _copy_exact(src_fp, dst_fp, size: int) -> None:
    remaining = size
    while remaining > 0:
        chunk = src_fp.read(CHUNK_SIZE if remaining > CHUNK_SIZE else remaining)
        if not chunk:
            raise FastZipError("读取源归档原始流时意外到达文件尾")
        dst_fp.write(chunk)
        remaining -= len(chunk)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    if target.is_symlink():
        raise FastZipError(f"拒绝写入符号链接目标：{target}")
    if target.is_dir():
        raise FastZipError(f"目标路径是目录：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _choose_replace_compression(
    entry_name: str, orig_compress_type: int, mode: str
) -> int:
    if mode == "stored":
        return zipfile.ZIP_STORED
    if mode == "match":
        if orig_compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise FastZipError(
                f"不支持替换压缩方式 {orig_compress_type}（条目：{entry_name!r}）"
            )
        return orig_compress_type
    if mode == "auto":
        if (
            orig_compress_type == zipfile.ZIP_STORED
            or entry_name.endswith(".dex")
            or entry_name.endswith(".so")
            or entry_name == "resources.arsc"
        ):
            return zipfile.ZIP_STORED
        if orig_compress_type == zipfile.ZIP_DEFLATED:
            return zipfile.ZIP_DEFLATED
        return zipfile.ZIP_STORED
    raise FastZipError(f"未知的替换压缩模式：{mode!r}")


def _prepare_replacement(
    source: Path | bytes,
    compress_type: int,
    *,
    require_nonempty: bool,
) -> tuple[int, int, int, bytes | Path]:
    """Compute (crc, comp_size, uncomp_size, payload_or_path) for a replacement entry.

    For STORED Path inputs, streams directly from disk when writing (no full RAM copy).
    For DEFLATED inputs or bytes inputs, produces compressed/raw bytes in memory.
    """
    if isinstance(source, bytes):
        uncomp_size = len(source)
        if require_nonempty and uncomp_size == 0:
            raise FastZipError("替换条目内容为空")
        crc = zlib.crc32(source) & 0xFFFFFFFF
        if compress_type == zipfile.ZIP_STORED:
            return crc, uncomp_size, uncomp_size, source
        comp = zlib.compressobj(6, zlib.DEFLATED, -15)
        compressed = comp.compress(source) + comp.flush()
        return crc, len(compressed), uncomp_size, compressed

    if source.is_symlink() or not source.is_file():
        raise FastZipError(f"替换文件不存在或不是普通文件：{source}")
    uncomp_size = source.stat().st_size
    if require_nonempty and uncomp_size == 0:
        raise FastZipError(f"回编译结果中的条目为空：{source}")

    crc = 0
    if compress_type == zipfile.ZIP_STORED:
        with source.open("rb") as fp:
            while True:
                chunk = fp.read(CHUNK_SIZE)
                if not chunk:
                    break
                crc = zlib.crc32(chunk, crc)
        return crc & 0xFFFFFFFF, uncomp_size, uncomp_size, source

    comp = zlib.compressobj(6, zlib.DEFLATED, -15)
    compressed_parts = []
    with source.open("rb") as fp:
        while True:
            chunk = fp.read(CHUNK_SIZE)
            if not chunk:
                break
            crc = zlib.crc32(chunk, crc)
            out = comp.compress(chunk)
            if out:
                compressed_parts.append(out)
    tail = comp.flush()
    if tail:
        compressed_parts.append(tail)
    compressed = b"".join(compressed_parts)
    return crc & 0xFFFFFFFF, len(compressed), uncomp_size, compressed


def _build_lfh_extra(
    orig_extra: bytes,
    *,
    lfh_offset: int,
    fname_len: int,
    compress_type: int,
    filename: str,
    uncomp_size: int,
    comp_size: int,
    align: int,
    page_align: int,
) -> tuple[bytes, bool]:
    is_dir = filename.endswith("/")
    want_align = 1
    if compress_type == zipfile.ZIP_STORED and not is_dir:
        want_align = page_align if filename.endswith(".so") else align
    strip_align = want_align > 1

    clean = _strip_extra_fields(orig_extra, strip_alignment=strip_align)
    need_zip64 = comp_size >= ZIP64_LIMIT_32 or uncomp_size >= ZIP64_LIMIT_32
    prefix = (
        struct.pack("<HHQQ", EXTRA_TAG_ZIP64, 16, uncomp_size, comp_size)
        if need_zip64
        else b""
    )
    extra = prefix + clean
    if want_align > 1:
        unpadded_data_offset = lfh_offset + 30 + fname_len + len(extra)
        pad = (-unpadded_data_offset) % want_align
        if pad:
            extra = extra + (b"\x00" * pad)
    if len(extra) > ZIP64_LIMIT_16:
        raise FastZipError(
            f"条目 {filename!r} 的 LFH 扩展字段超过 65535 字节（{len(extra)}）"
        )
    return extra, need_zip64


def _build_cd_extra(
    orig_cd_extra: bytes,
    *,
    uncomp_size: int,
    comp_size: int,
    lfh_offset: int,
) -> tuple[bytes, int, int, int, bool]:
    clean = _strip_extra_fields(orig_cd_extra, strip_alignment=False)
    z64_vals = []
    cd_uncomp = uncomp_size
    cd_comp = comp_size
    cd_off = lfh_offset
    if uncomp_size >= ZIP64_LIMIT_32:
        z64_vals.append(uncomp_size)
        cd_uncomp = ZIP64_LIMIT_32
    if comp_size >= ZIP64_LIMIT_32:
        z64_vals.append(comp_size)
        cd_comp = ZIP64_LIMIT_32
    if lfh_offset >= ZIP64_LIMIT_32:
        z64_vals.append(lfh_offset)
        cd_off = ZIP64_LIMIT_32
    if z64_vals:
        z64_payload = struct.pack("<" + "Q" * len(z64_vals), *z64_vals)
        z64_record = struct.pack("<HH", EXTRA_TAG_ZIP64, len(z64_payload)) + z64_payload
        extra = z64_record + clean
        need_zip64 = True
    else:
        extra = clean
        need_zip64 = False
    if len(extra) > ZIP64_LIMIT_16:
        raise FastZipError(f"CD 扩展字段超过 65535 字节（{len(extra)}）")
    return extra, cd_uncomp, cd_comp, cd_off, need_zip64


def patch_archive(
    original_path: Path,
    output_path: Path,
    replacements: dict[str, Path | bytes],
    *,
    replace_compression: str = "auto",
    align: int = 4,
    page_align: int = 16384,
    signing_block_path: Path | None = None,
    signing_block_mode: str = "optional",
    write_signing_block_path: Path | None = None,
    require_nonempty: bool = False,
) -> None:
    original_path = Path(original_path)
    output_path = Path(output_path)

    if align < 1 or page_align < 1:
        raise FastZipError("对齐字节数必须 >= 1")
    if signing_block_mode not in ("none", "optional", "required"):
        raise FastZipError(f"未知的 signing_block_mode：{signing_block_mode!r}")
    if output_path.is_symlink() or output_path.is_dir():
        raise FastZipError(f"不安全的输出归档路径：{output_path}")
    if write_signing_block_path is not None:
        write_signing_block_path = Path(write_signing_block_path)
        if write_signing_block_path.is_symlink() or write_signing_block_path.is_dir():
            raise FastZipError(f"不安全的 Signing Block 输出路径：{write_signing_block_path}")

    validated_replacements: dict[str, Path | bytes] = {}
    for name, src in replacements.items():
        validated_replacements[_validate_entry_name(name)] = src

    signing_block: bytes | None = None
    if signing_block_path is not None:
        sb_path = Path(signing_block_path)
        if sb_path.is_symlink() or not sb_path.is_file():
            raise FastZipError(f"Signing Block 文件无效：{sb_path}")
        signing_block = sb_path.read_bytes()
        validate_signing_block(signing_block)
    elif signing_block_mode == "required":
        signing_block, _ = read_signing_block_file(original_path)
    elif signing_block_mode == "optional":
        try:
            signing_block, _ = read_signing_block_file(original_path)
        except SigningBlockError:
            signing_block = None

    with zipfile.ZipFile(original_path, "r") as zf:
        infos = zf.infolist()
        archive_comment = zf.comment or b""

    seen_names: set[str] = set()
    for info in infos:
        if info.filename in seen_names:
            raise FastZipError(f"{original_path} 包含重复 ZIP 条目：{info.filename!r}")
        seen_names.add(info.filename)

    for rep_name in validated_replacements:
        if rep_name not in seen_names:
            raise FastZipError(f"目标条目数量异常：{rep_name}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=str(output_path.parent)
    )
    tmp_path = Path(tmp_name)

    try:
        cd_records: list[bytes] = []
        with original_path.open("rb") as src_fp, os.fdopen(fd, "wb") as dst_fp:
            for info in infos:
                lfh = _read_lfh(src_fp, info.header_offset, info.filename)
                raw_fname = lfh["raw_fname"]
                dos_time = lfh["dos_time"]
                dos_date = lfh["dos_date"]
                lfh_offset = dst_fp.tell()

                # Clear Data Descriptor bit (0x08); exact CRC/sizes go straight into LFH.
                out_flags = info.flag_bits & ~FLAG_DATA_DESCRIPTOR

                if info.filename in validated_replacements:
                    rep_source = validated_replacements[info.filename]
                    out_compress = _choose_replace_compression(
                        info.filename, info.compress_type, replace_compression
                    )
                    crc, comp_size, uncomp_size, payload = _prepare_replacement(
                        rep_source, out_compress, require_nonempty=require_nonempty
                    )
                    base_extract_ver = 20 if out_compress == zipfile.ZIP_DEFLATED else 10
                    lfh_extra, lfh_z64 = _build_lfh_extra(
                        b"",
                        lfh_offset=lfh_offset,
                        fname_len=len(raw_fname),
                        compress_type=out_compress,
                        filename=info.filename,
                        uncomp_size=uncomp_size,
                        comp_size=comp_size,
                        align=align,
                        page_align=page_align,
                    )
                    lfh_ver = max(base_extract_ver, 45) if lfh_z64 else base_extract_ver
                    lfh_comp_field = ZIP64_LIMIT_32 if lfh_z64 else comp_size
                    lfh_uncomp_field = ZIP64_LIMIT_32 if lfh_z64 else uncomp_size
                    dst_fp.write(
                        struct.pack(
                            "<IHHHHHIIIHH",
                            LFH_SIGNATURE,
                            lfh_ver,
                            out_flags,
                            out_compress,
                            dos_time,
                            dos_date,
                            crc,
                            lfh_comp_field,
                            lfh_uncomp_field,
                            len(raw_fname),
                            len(lfh_extra),
                        )
                    )
                    dst_fp.write(raw_fname)
                    dst_fp.write(lfh_extra)
                    if isinstance(payload, bytes):
                        dst_fp.write(payload)
                    else:
                        with payload.open("rb") as rep_fp:
                            _copy_exact(rep_fp, dst_fp, comp_size)
                else:
                    out_compress = info.compress_type
                    crc = info.CRC & 0xFFFFFFFF
                    comp_size = info.compress_size
                    uncomp_size = info.file_size
                    lfh_extra, lfh_z64 = _build_lfh_extra(
                        lfh["raw_extra"],
                        lfh_offset=lfh_offset,
                        fname_len=len(raw_fname),
                        compress_type=out_compress,
                        filename=info.filename,
                        uncomp_size=uncomp_size,
                        comp_size=comp_size,
                        align=align,
                        page_align=page_align,
                    )
                    lfh_ver = max(lfh["extract_ver"], 45) if lfh_z64 else lfh["extract_ver"]
                    lfh_comp_field = ZIP64_LIMIT_32 if lfh_z64 else comp_size
                    lfh_uncomp_field = ZIP64_LIMIT_32 if lfh_z64 else uncomp_size
                    dst_fp.write(
                        struct.pack(
                            "<IHHHHHIIIHH",
                            LFH_SIGNATURE,
                            lfh_ver,
                            out_flags,
                            out_compress,
                            dos_time,
                            dos_date,
                            crc,
                            lfh_comp_field,
                            lfh_uncomp_field,
                            len(raw_fname),
                            len(lfh_extra),
                        )
                    )
                    dst_fp.write(raw_fname)
                    dst_fp.write(lfh_extra)
                    if comp_size:
                        src_fp.seek(lfh["data_offset"])
                        _copy_exact(src_fp, dst_fp, comp_size)

                cd_extra, cd_uncomp, cd_comp, cd_off, cd_z64 = _build_cd_extra(
                    info.extra,
                    uncomp_size=uncomp_size,
                    comp_size=comp_size,
                    lfh_offset=lfh_offset,
                )
                version_made_by = ((info.create_system & 0xFF) << 8) | (
                    info.create_version & 0xFF
                )
                cd_ver = max(info.extract_version, 45) if cd_z64 else info.extract_version
                if info.filename in validated_replacements:
                    base_cd_ver = 20 if out_compress == zipfile.ZIP_DEFLATED else 10
                    cd_ver = max(base_cd_ver, 45) if cd_z64 else base_cd_ver
                raw_comment = info.comment or b""
                cd_records.append(
                    struct.pack(
                        "<IHHHHHHIIIHHHHHII",
                        CD_SIGNATURE,
                        version_made_by,
                        cd_ver,
                        out_flags,
                        out_compress,
                        dos_time,
                        dos_date,
                        crc,
                        cd_comp,
                        cd_uncomp,
                        len(raw_fname),
                        len(cd_extra),
                        len(raw_comment),
                        0,
                        info.internal_attr & 0xFFFF,
                        info.external_attr & 0xFFFFFFFF,
                        cd_off,
                    )
                    + raw_fname
                    + cd_extra
                    + raw_comment
                )

            if signing_block is not None:
                dst_fp.write(signing_block)

            cd_offset = dst_fp.tell()
            for record in cd_records:
                dst_fp.write(record)
            cd_size = dst_fp.tell() - cd_offset
            entry_count = len(cd_records)

            need_zip64_eocd = (
                entry_count >= ZIP64_LIMIT_16
                or cd_size >= ZIP64_LIMIT_32
                or cd_offset >= ZIP64_LIMIT_32
            )
            if need_zip64_eocd:
                if signing_block is not None:
                    raise SigningBlockError(
                        "回插 Signing Block 后需要 ZIP64，当前工具不支持"
                    )
                z64_eocd_offset = dst_fp.tell()
                dst_fp.write(
                    struct.pack(
                        "<IQHHIIQQQQ",
                        ZIP64_EOCD_SIGNATURE,
                        44,
                        45,
                        45,
                        0,
                        0,
                        entry_count,
                        entry_count,
                        cd_size,
                        cd_offset,
                    )
                )
                dst_fp.write(
                    struct.pack(
                        "<IIQI",
                        ZIP64_LOCATOR_SIGNATURE,
                        0,
                        z64_eocd_offset,
                        1,
                    )
                )

            dst_fp.write(
                struct.pack(
                    "<IHHHHIIH",
                    EOCD_SIGNATURE,
                    0,
                    0,
                    min(entry_count, ZIP64_LIMIT_16),
                    min(entry_count, ZIP64_LIMIT_16),
                    min(cd_size, ZIP64_LIMIT_32),
                    min(cd_offset, ZIP64_LIMIT_32),
                    len(archive_comment),
                )
            )
            if archive_comment:
                dst_fp.write(archive_comment)

        if write_signing_block_path is not None and signing_block is not None:
            _atomic_write_bytes(write_signing_block_path, signing_block)
        os.replace(tmp_path, output_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _compare_raw_streams(
    left_fp, left_offset: int, right_fp, right_offset: int, size: int
) -> bool:
    left_fp.seek(left_offset)
    right_fp.seek(right_offset)
    remaining = size
    while remaining > 0:
        to_read = CHUNK_SIZE if remaining > CHUNK_SIZE else remaining
        left_chunk = left_fp.read(to_read)
        right_chunk = right_fp.read(to_read)
        if len(left_chunk) != to_read or left_chunk != right_chunk:
            return False
        remaining -= to_read
    return True


def _compare_decompressed(before_zf, before_info, after_zf, after_info) -> bool:
    with before_zf.open(before_info) as left, after_zf.open(after_info) as right:
        while True:
            left_chunk = left.read(CHUNK_SIZE)
            right_chunk = right.read(CHUNK_SIZE)
            if left_chunk != right_chunk:
                return False
            if not left_chunk:
                return True


def compare_contract(
    before_path: Path,
    after_path: Path,
    allowed_entries: set[str],
    *,
    check_entry_files: dict[str, Path] | None = None,
    verify_signing_block_path: Path | None = None,
) -> None:
    def fail(message: str) -> None:
        raise FastZipError(f"归档契约校验失败：{message}")

    def open_archive(path: Path):
        try:
            archive = zipfile.ZipFile(path, "r")
            infos = archive.infolist()
        except (
            OSError,
            EOFError,
            IndexError,
            MemoryError,
            OverflowError,
            RuntimeError,
            ValueError,
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            zlib.error,
        ) as error:
            fail(f"无法读取 {path}: {error}")
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            archive.close()
            fail(f"{path} 包含重复 ZIP 条目")
        return archive, infos

    check_map = dict(check_entry_files or {})
    before, before_infos = open_archive(before_path)
    after, after_infos = open_archive(after_path)
    try:
        if len(before_infos) != len(after_infos):
            fail(f"条目数量变化：{len(before_infos)} -> {len(after_infos)}")

        checked_entries: set[str] = set()
        with before_path.open("rb") as before_fp, after_path.open("rb") as after_fp:
            for index, (before_info, after_info) in enumerate(
                zip(before_infos, after_infos)
            ):
                if before_info.filename != after_info.filename:
                    fail(
                        f"条目顺序或名称变化（位置 {index}: "
                        f"{before_info.filename!r} -> {after_info.filename!r}）"
                    )

                name = before_info.filename
                if name in allowed_entries:
                    # Validate modified entry decompression, LFH consistency, and CRC32.
                    expected_file = check_map.get(name)
                    try:
                        if expected_file is not None:
                            with after.open(after_info) as entry_fp, expected_file.open(
                                "rb"
                            ) as disk_fp:
                                while True:
                                    a_chunk = entry_fp.read(CHUNK_SIZE)
                                    b_chunk = disk_fp.read(CHUNK_SIZE)
                                    if a_chunk != b_chunk:
                                        raise FastZipError(f"目标条目写回失败：{name}")
                                    if not a_chunk:
                                        break
                            checked_entries.add(name)
                        else:
                            with after.open(after_info) as entry_fp:
                                while entry_fp.read(CHUNK_SIZE):
                                    pass
                    except FastZipError:
                        raise
                    except (
                        EOFError,
                        IndexError,
                        KeyError,
                        MemoryError,
                        NotImplementedError,
                        OSError,
                        OverflowError,
                        RuntimeError,
                        ValueError,
                        zipfile.BadZipFile,
                        zipfile.LargeZipFile,
                        zlib.error,
                    ) as error:
                        fail(f"目标条目 {name!r} 校验失败：{error}")
                    continue

                if before_info.compress_type != after_info.compress_type:
                    fail(f"条目压缩方式变化：{name!r}")
                if before_info.CRC != after_info.CRC or before_info.file_size != after_info.file_size:
                    fail(f"非目标条目内容变化：{name!r}")

                try:
                    before_lfh = _read_lfh(before_fp, before_info.header_offset, name)
                    after_lfh = _read_lfh(after_fp, after_info.header_offset, name)
                except FastZipError as error:
                    fail(f"条目 {name!r} 头部校验失败：{error}")

                if after_lfh["compress_type"] != after_info.compress_type:
                    fail(f"条目 {name!r} 本地头压缩方式与中央目录不一致")
                if not (after_lfh["flag_bits"] & FLAG_DATA_DESCRIPTOR):
                    if after_lfh["crc"] != (after_info.CRC & 0xFFFFFFFF):
                        fail(f"条目 {name!r} 本地头 CRC 与中央目录不一致")
                    if (
                        after_lfh["comp_size"] != ZIP64_LIMIT_32
                        and after_lfh["comp_size"] != after_info.compress_size
                    ):
                        fail(f"条目 {name!r} 本地头压缩长度与中央目录不一致")
                    if (
                        after_lfh["uncomp_size"] != ZIP64_LIMIT_32
                        and after_lfh["uncomp_size"] != after_info.file_size
                    ):
                        fail(f"条目 {name!r} 本地头原始长度与中央目录不一致")

                if before_info.compress_size == after_info.compress_size:
                    if not _compare_raw_streams(
                        before_fp,
                        before_lfh["data_offset"],
                        after_fp,
                        after_lfh["data_offset"],
                        before_info.compress_size,
                    ):
                        fail(f"非目标条目内容变化：{name!r}")
                else:
                    try:
                        equal = _compare_decompressed(
                            before, before_info, after, after_info
                        )
                    except (
                        EOFError,
                        IndexError,
                        KeyError,
                        MemoryError,
                        NotImplementedError,
                        OSError,
                        OverflowError,
                        RuntimeError,
                        ValueError,
                        zipfile.BadZipFile,
                        zipfile.LargeZipFile,
                        zlib.error,
                    ) as error:
                        fail(f"条目 {name!r} 内容读取失败：{error}")
                    if not equal:
                        fail(f"非目标条目内容变化：{name!r}")

        missing_checked = set(check_map) - checked_entries
        if missing_checked:
            fail(f"目标条目未在归档中校验：{sorted(missing_checked)!r}")

        if verify_signing_block_path is not None:
            expected_sb = Path(verify_signing_block_path).read_bytes()
            actual_sb, _ = read_signing_block_file(after_path)
            if actual_sb != expected_sb:
                fail("APK Signing Block 校验不一致")
    finally:
        before.close()
        after.close()


def extract_entries(archive_path: Path, dest_dir: Path, entries: list[str]) -> None:
    archive_path = Path(archive_path)
    dest_dir = Path(dest_dir)
    if dest_dir.is_symlink() or not dest_dir.is_dir():
        raise FastZipError(f"目标目录无效：{dest_dir}")
    with zipfile.ZipFile(archive_path, "r") as zf:
        names = zf.namelist()
        if len(names) != len(set(names)):
            raise FastZipError(f"{archive_path} 包含重复 ZIP 条目")
        name_set = set(names)
        for entry in entries:
            safe_name = _validate_entry_name(entry)
            if safe_name not in name_set:
                raise FastZipError(f"回编译归档缺少目标条目：{safe_name}")
            target = dest_dir / safe_name
            if target.is_symlink():
                raise FastZipError(f"拒绝写入符号链接：{target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            written = 0
            with zf.open(safe_name, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    dst.write(chunk)
                    written += len(chunk)
            if written == 0:
                raise FastZipError(f"回编译结果中的条目为空：{safe_name}")


# ---- Fast parallel Win32 tree copy & delete ----

if os.name == "nt":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CopyFileW = _kernel32.CopyFileW
    _CopyFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    _CopyFileW.restype = ctypes.c_int

    _DeleteFileW = _kernel32.DeleteFileW
    _DeleteFileW.argtypes = [ctypes.c_wchar_p]
    _DeleteFileW.restype = ctypes.c_int

    _RemoveDirectoryW = _kernel32.RemoveDirectoryW
    _RemoveDirectoryW.argtypes = [ctypes.c_wchar_p]
    _RemoveDirectoryW.restype = ctypes.c_int

    _SetFileAttributesW = _kernel32.SetFileAttributesW
    _SetFileAttributesW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32]
    _SetFileAttributesW.restype = ctypes.c_int

    _FILE_ATTRIBUTE_NORMAL = 0x80


def _win_long_path(path: str) -> str:
    ap = os.path.abspath(path)
    if ap.startswith("\\\\?\\"):
        return ap
    if ap.startswith("\\\\"):
        return "\\\\?\\UNC\\" + ap[2:]
    return "\\\\?\\" + ap


def _win_copy_one(pair: tuple[str, str]) -> None:
    src_w, dst_w = pair
    if not _CopyFileW(src_w, dst_w, 0):
        err = ctypes.get_last_error()
        raise ctypes.WinError(err)


def _win_delete_file(path_w: str) -> None:
    if _DeleteFileW(path_w):
        return
    err = ctypes.get_last_error()
    if err in (2, 3):  # ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND
        return
    if err == 5:  # ERROR_ACCESS_DENIED (e.g. read-only attribute)
        _SetFileAttributesW(path_w, _FILE_ATTRIBUTE_NORMAL)
        if _DeleteFileW(path_w):
            return
        err = ctypes.get_last_error()
        if err in (2, 3):
            return
    raise ctypes.WinError(err)


def _win_remove_dir(path_w: str) -> None:
    if _RemoveDirectoryW(path_w):
        return
    err = ctypes.get_last_error()
    if err in (2, 3):
        return
    if err == 5:
        _SetFileAttributesW(path_w, _FILE_ATTRIBUTE_NORMAL)
        if _RemoveDirectoryW(path_w):
            return
        err = ctypes.get_last_error()
        if err in (2, 3):
            return
    raise ctypes.WinError(err)


def fast_copy_tree(src: Path, dst: Path, workers: int = 12) -> None:
    src = Path(src)
    dst = Path(dst)
    if src.is_symlink() or not src.is_dir():
        raise FastZipError(f"源目录无效：{src}")
    if dst.is_symlink() or dst.exists():
        raise FastZipError(f"目标快照目录已存在或无效：{dst}")

    if os.name != "nt":
        shutil.copytree(src, dst, symlinks=False)
        return

    src_root = os.path.abspath(str(src))
    dst_root = os.path.abspath(str(dst))
    os.makedirs(_win_long_path(dst_root), exist_ok=False)

    file_pairs: list[tuple[str, str]] = []
    pending: list[tuple[str, str]] = [(src_root, dst_root)]
    while pending:
        cur_src, cur_dst = pending.pop()
        with os.scandir(_win_long_path(cur_src)) as it:
            for entry in it:
                # Use cached WIN32_FIND_DATA attributes (zero extra CreateFileW syscalls).
                if entry.is_symlink():
                    raise FastZipError(f"快照源树包含符号链接：{entry.path}")
                dst_child = os.path.join(cur_dst, entry.name)
                if entry.is_dir(follow_symlinks=False):
                    os.mkdir(_win_long_path(dst_child))
                    pending.append((os.path.join(cur_src, entry.name), dst_child))
                elif entry.is_file(follow_symlinks=False):
                    file_pairs.append((entry.path, _win_long_path(dst_child)))
                else:
                    raise FastZipError(f"快照源树包含特殊文件：{entry.path}")

    if file_pairs:
        pool_size = max(1, min(workers, len(file_pairs)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=pool_size) as pool:
            for _ in pool.map(_win_copy_one, file_pairs):
                pass


def fast_rmtree(target: Path, *, contents_only: bool = False, workers: int = 12) -> None:
    target = Path(target)
    try:
        st = target.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise FastZipError(f"拒绝递归删除符号链接：{target}")
    if not stat.S_ISDIR(st.st_mode):
        if not contents_only:
            target.unlink(missing_ok=True)
        return

    if os.name != "nt":
        if contents_only:
            for entry in os.scandir(target):
                p = Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)
        else:
            shutil.rmtree(target)
        return

    root_abs = os.path.abspath(str(target))
    root_long = _win_long_path(root_abs)
    files_to_delete: list[str] = []
    dirs_by_depth: dict[int, list[str]] = {}
    pending: list[tuple[str, int]] = [(root_long, 0)]

    while pending:
        cur_dir, depth = pending.pop()
        with os.scandir(cur_dir) as it:
            for entry in it:
                # Use cached WIN32_FIND_DATA attributes; only stat on symlinks/reparse points.
                if entry.is_symlink():
                    st_e = entry.stat(follow_symlinks=False)
                    is_dir_link = bool(
                        getattr(st_e, "st_file_attributes", 0)
                        & getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0x10)
                    )
                    if is_dir_link:
                        dirs_by_depth.setdefault(depth + 1, []).append(entry.path)
                    else:
                        files_to_delete.append(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    dirs_by_depth.setdefault(depth + 1, []).append(entry.path)
                    pending.append((entry.path, depth + 1))
                else:
                    files_to_delete.append(entry.path)

    if files_to_delete:
        pool_size = max(1, min(workers, len(files_to_delete)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=pool_size) as pool:
            for _ in pool.map(_win_delete_file, files_to_delete):
                pass

    for depth in sorted(dirs_by_depth, reverse=True):
        level_dirs = dirs_by_depth[depth]
        if len(level_dirs) > 64:
            pool_size = max(1, min(workers, len(level_dirs)))
            with concurrent.futures.ThreadPoolExecutor(max_workers=pool_size) as pool:
                for _ in pool.map(_win_remove_dir, level_dirs):
                    pass
        else:
            for d in level_dirs:
                _win_remove_dir(d)

    if not contents_only:
        _win_remove_dir(root_long)


# ---- O(log N) Selective-DEX Locator + DexWorker Daemon/CLI Client ----

_CLASSES_DEX_RE = re.compile(r"^classes(?:[2-9]|[1-9][0-9]+)?\.dex$")
_DEX_API_MAP = {"035": 23, "037": 25, "038": 27, "039": 29, "040": 34, "041": 35}


def _dex_entry_sort_key(name: str) -> tuple[int, str]:
    if name == "classes.dex":
        return (1, name)
    if name.startswith("classes") and name.endswith(".dex"):
        try:
            return (int(name[7:-4]), name)
        except ValueError:
            pass
    return (1 << 30, name)


def _decode_mutf8_to_utf16be(raw: bytes | memoryview) -> bytes:
    b = bytes(raw) if isinstance(raw, memoryview) else raw
    if b.isascii():
        return b.decode("ascii").encode("utf-16-be")
    chars: list[int] = []
    i = 0
    n = len(b)
    while i < n:
        c = b[i]
        if c < 0x80:
            chars.append(c)
            i += 1
        elif (c & 0xE0) == 0xC0 and i + 1 < n:
            c2 = b[i + 1]
            if c == 0xC0 and c2 == 0x80:
                chars.append(0)
            else:
                chars.append(((c & 0x1F) << 6) | (c2 & 0x3F))
            i += 2
        elif (c & 0xF0) == 0xE0 and i + 2 < n:
            c2 = b[i + 1]
            c3 = b[i + 2]
            chars.append(((c & 0x0F) << 12) | ((c2 & 0x3F) << 6) | (c3 & 0x3F))
            i += 3
        else:
            chars.append(c)
            i += 1
    return struct.pack(f">{len(chars)}H", *chars)


def _parse_dex_targets(raw_targets: list[str]) -> tuple[list[bytes], list[tuple[bytes, bytes]]]:
    exact_keys: list[bytes] = []
    prefix_ranges: list[tuple[bytes, bytes]] = []
    seen_exact: set[bytes] = set()
    seen_prefix: set[bytes] = set()

    tokens: list[str] = []
    for item in raw_targets:
        for part in re.split(r"[,\s]+", item):
            if part:
                tokens.append(part)
    if not tokens:
        raise FastZipError("APK_PATCHER_TARGET_CLASSES 不能为空")

    for tok in tokens:
        norm = tok.replace("\\", "/")
        if norm.endswith(".smali"):
            stem = norm[:-6].lstrip("/")
            if not stem:
                raise FastZipError(f"无效的 DEX 类定位目标：{tok!r}")
            norm = f"L{stem};"
        elif not norm.startswith("L") and norm.endswith("/"):
            stem = norm.lstrip("/")
            if not stem or stem == "/":
                raise FastZipError(f"无效的 DEX 包前缀目标：{tok!r}")
            norm = f"L{stem}"

        if norm.startswith("L") and norm.endswith(";") and len(norm) >= 3:
            key = norm.encode("utf-16-be", "surrogatepass")
            if key not in seen_exact:
                seen_exact.add(key)
                exact_keys.append(key)
        elif norm.startswith("L") and norm.endswith("/") and len(norm) >= 3:
            lo_key = norm.encode("utf-16-be", "surrogatepass")
            if lo_key not in seen_prefix:
                seen_prefix.add(lo_key)
                last_u16 = struct.unpack_from(">H", lo_key, len(lo_key) - 2)[0]
                hi_key = lo_key[:-2] + struct.pack(">H", last_u16 + 1)
                prefix_ranges.append((lo_key, hi_key))
        else:
            raise FastZipError(
                f"无效的 DEX 类定位目标（期望 Lcom/foo/Bar; 或 Lcom/foo/bar/）：{tok!r}"
            )
    return exact_keys, prefix_ranges


def _dex_defines_any_target(
    buf: mmap.mmap | bytes,
    dex_start: int,
    dex_limit: int,
    exact_keys: list[bytes],
    prefix_ranges: list[tuple[bytes, bytes]],
) -> bool:
    offset = dex_start
    while offset < dex_limit:
        if offset + 112 > dex_limit:
            raise FastZipError("DEX 头部截断")
        magic = buf[offset : offset + 8]
        if magic[:4] != b"dex\n" or magic[7:8] != b"\x00":
            raise FastZipError(f"无效的 DEX 魔数：{magic!r}")
        file_size = struct.unpack_from("<I", buf, offset + 0x20)[0]
        if file_size < 112 or offset + file_size > dex_limit:
            raise FastZipError("DEX file_size 越界")
        string_count, string_off = struct.unpack_from("<II", buf, offset + 0x38)
        type_count, type_off = struct.unpack_from("<II", buf, offset + 0x40)
        class_count, class_off = struct.unpack_from("<II", buf, offset + 0x60)

        if type_count > 0 and class_count > 0:
            cache: dict[int, bytes] = {}

            def get_type_key(tid: int) -> bytes:
                cached = cache.get(tid)
                if cached is not None:
                    return cached
                str_idx = struct.unpack_from("<I", buf, offset + type_off + 4 * tid)[0]
                if str_idx >= string_count:
                    raise FastZipError("DEX type_ids 字符串索引越界")
                p = offset + struct.unpack_from("<I", buf, offset + string_off + 4 * str_idx)[0]
                shift = 0
                while True:
                    b_val = buf[p]
                    p += 1
                    if not (b_val & 0x80):
                        break
                    shift += 7
                    if shift > 35:
                        raise FastZipError("DEX ULEB128 无效")
                nul_pos = buf.find(b"\x00", p, offset + file_size)
                if nul_pos < 0:
                    raise FastZipError("DEX 字符串缺少 NUL 结尾")
                key = _decode_mutf8_to_utf16be(buf[p:nul_pos])
                cache[tid] = key
                return key

            def lower_bound_type(target_key: bytes) -> int:
                lo = 0
                hi = type_count
                while lo < hi:
                    mid = (lo + hi) >> 1
                    if get_type_key(mid) < target_key:
                        lo = mid + 1
                    else:
                        hi = mid
                return lo

            matched_ranges: list[tuple[int, int]] = []
            for ex_key in exact_keys:
                idx = lower_bound_type(ex_key)
                if idx < type_count and get_type_key(idx) == ex_key:
                    matched_ranges.append((idx, idx + 1))

            for lo_key, hi_key in prefix_ranges:
                lo_idx = lower_bound_type(lo_key)
                if lo_idx < type_count:
                    hi_idx = lower_bound_type(hi_key)
                    if lo_idx < hi_idx:
                        matched_ranges.append((lo_idx, hi_idx))

            if matched_ranges:
                cd_start = offset + class_off
                cd_end = cd_start + 32 * class_count
                if cd_end > offset + file_size:
                    raise FastZipError("DEX class_defs 越界")
                raw_cd = bytes(buf[cd_start:cd_end])
                if sys.byteorder == "little":
                    defined_tids = memoryview(raw_cd).cast("I")[::8]
                else:
                    defined_tids = [
                        struct.unpack_from("<I", raw_cd, 32 * i)[0]
                        for i in range(class_count)
                    ]
                if len(matched_ranges) == 1:
                    r_lo, r_hi = matched_ranges[0]
                    if r_hi - r_lo == 1:
                        if r_lo in defined_tids:
                            return True
                    else:
                        for tid in defined_tids:
                            if r_lo <= tid < r_hi:
                                return True
                else:
                    for tid in defined_tids:
                        for r_lo, r_hi in matched_ranges:
                            if r_lo <= tid < r_hi:
                                return True

        offset += file_size
    return False


def _fast_scan_cd_dex_entries(
    mm: mmap.mmap, file_size: int
) -> list[tuple[str, int, int, int]] | None:
    """Fast Central Directory scan returning (name, compress_type, uncomp_size, lfh_offset) for classes*.dex."""
    if file_size < 22:
        return None
    search_start = max(0, file_size - 65557)
    eocd_pos = mm.rfind(b"PK\x05\x06", search_start)
    if eocd_pos < 0:
        return None
    (
        disk_no,
        cd_disk,
        disk_entries,
        total_entries,
        cd_size,
        cd_offset,
        comment_len,
    ) = struct.unpack_from("<HHHHIIH", mm, eocd_pos + 4)
    if (
        disk_no != 0
        or cd_disk != 0
        or disk_entries != total_entries
        or total_entries == ZIP64_LIMIT_16
        or cd_size == ZIP64_LIMIT_32
        or cd_offset == ZIP64_LIMIT_32
        or eocd_pos + 22 + comment_len != file_size
        or cd_offset + cd_size > eocd_pos
    ):
        return None

    cd_end = cd_offset + cd_size
    dex_entries: list[tuple[str, int, int, int]] = []
    seen_dex: set[str] = set()
    search_pos = cd_offset + 46
    while search_pos < cd_end:
        hit = mm.find(b"classes", search_pos, cd_end)
        if hit < 0:
            break
        search_pos = hit + 7
        pos = hit - 46
        if pos < cd_offset or mm[pos : pos + 4] != b"PK\x01\x02":
            continue
        fname_len, extra_len, entry_comment_len = struct.unpack_from("<HHH", mm, pos + 28)
        if not (11 <= fname_len <= 16):
            continue
        name_end = hit + fname_len
        next_pos = name_end + extra_len + entry_comment_len
        if next_pos > cd_end or mm[name_end - 4 : name_end] != b".dex":
            continue
        if next_pos < cd_end and mm[next_pos : next_pos + 4] != b"PK\x01\x02":
            continue
        flag_bits, compress_type = struct.unpack_from("<HH", mm, pos + 8)
        comp_size, uncomp_size = struct.unpack_from("<II", mm, pos + 20)
        lfh_offset = struct.unpack_from("<I", mm, pos + 42)[0]
        if (
            comp_size == ZIP64_LIMIT_32
            or uncomp_size == ZIP64_LIMIT_32
            or lfh_offset == ZIP64_LIMIT_32
        ):
            return None
        raw_fname = mm[hit:name_end]
        if (
            lfh_offset + 30 + fname_len > file_size
            or mm[lfh_offset : lfh_offset + 4] != b"PK\x03\x04"
            or mm[lfh_offset + 30 : lfh_offset + 30 + fname_len] != raw_fname
        ):
            return None
        name = _decode_zip_name(raw_fname, flag_bits)
        if _CLASSES_DEX_RE.fullmatch(name):
            if name in seen_dex:
                raise FastZipError("归档包含重复 DEX 条目")
            seen_dex.add(name)
            dex_entries.append((name, compress_type, uncomp_size, lfh_offset))

    if not dex_entries:
        return None
    dex_entries.sort(key=lambda item: _dex_entry_sort_key(item[0]))
    return dex_entries


def locate_dex(archive_path: Path, raw_targets: list[str]) -> list[str]:
    archive_path = Path(archive_path)
    if archive_path.is_symlink() or not archive_path.is_file():
        raise FastZipError(f"归档文件不存在或不是普通文件：{archive_path}")
    exact_keys, prefix_ranges = _parse_dex_targets(raw_targets)
    file_size = archive_path.stat().st_size
    if file_size <= 0:
        raise FastZipError(f"空归档文件：{archive_path}")

    matched: list[str] = []
    with archive_path.open("rb") as fp:
        mm = mmap.mmap(fp.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            fast_dex = _fast_scan_cd_dex_entries(mm, file_size)
            if fast_dex is not None and all(
                ct == zipfile.ZIP_STORED for _, ct, _, _ in fast_dex
            ):
                if not fast_dex:
                    raise FastZipError(f"归档不包含任何 classes*.dex：{archive_path}")
                for name, _, uncomp_size, lfh_offset in fast_dex:
                    if lfh_offset + 30 > file_size or mm[lfh_offset : lfh_offset + 4] != b"PK\x03\x04":
                        raise FastZipError(f"本地文件头无效：{name}")
                    fn_len, ex_len = struct.unpack_from("<HH", mm, lfh_offset + 26)
                    start = lfh_offset + 30 + fn_len + ex_len
                    end = start + uncomp_size
                    if end > file_size:
                        raise FastZipError(f"ZIP 条目越界：{name}")
                    if _dex_defines_any_target(mm, start, end, exact_keys, prefix_ranges):
                        matched.append(name)
            else:
                with zipfile.ZipFile(archive_path, "r") as zf:
                    infos = zf.infolist()
                    names = [info.filename for info in infos]
                    if len(names) != len(set(names)):
                        raise FastZipError(f"{archive_path} 包含重复 ZIP 条目")
                    dex_infos = [
                        info for info in infos if _CLASSES_DEX_RE.fullmatch(info.filename)
                    ]
                    dex_infos.sort(key=lambda i: _dex_entry_sort_key(i.filename))
                    if not dex_infos:
                        raise FastZipError(f"归档不包含任何 classes*.dex：{archive_path}")
                    for info in dex_infos:
                        if info.compress_type == zipfile.ZIP_STORED:
                            lfh = _read_lfh(fp, info.header_offset, info.filename)
                            start = lfh["data_offset"]
                            end = start + info.file_size
                            if end > file_size:
                                raise FastZipError(f"ZIP 条目越界：{info.filename}")
                            hit = _dex_defines_any_target(
                                mm, start, end, exact_keys, prefix_ranges
                            )
                        else:
                            raw_dex = zf.read(info.filename)
                            hit = _dex_defines_any_target(
                                raw_dex, 0, len(raw_dex), exact_keys, prefix_ranges
                            )
                        if hit:
                            matched.append(info.filename)
        finally:
            mm.close()

    if not matched:
        raise FastZipError(
            f"在 {archive_path} 中未定位到包含目标类定义的 DEX：{raw_targets!r}"
        )
    return matched


def _resolve_java_exe(explicit_java: str | None = None) -> str:
    if explicit_java:
        cand = shutil.which(explicit_java) or explicit_java
        if Path(cand).is_file():
            return str(cand)
    rt = os.environ.get("OP13_RUNTIME_ROOT")
    if rt:
        cand = Path(rt) / ("tools/jdk/bin/java.exe" if os.name == "nt" else "tools/jdk/bin/java")
        if cand.is_file():
            return str(cand)
    jh = os.environ.get("JAVA_HOME")
    if jh:
        cand = Path(jh) / ("bin/java.exe" if os.name == "nt" else "bin/java")
        if cand.is_file():
            return str(cand)
    found = shutil.which("java")
    if found:
        return found
    raise FastZipError("缺少可用的 java 运行时")


def dex_worker_call(
    cmd: str,
    cmd_args: list[str],
    *,
    apktool_jar: Path,
    dex_worker_jar: Path,
    java_exe: str | None = None,
) -> dict | None:
    daemon_port_raw = os.environ.get("OP13_DEX_DAEMON_PORT", "").strip()
    daemon_token = os.environ.get("OP13_DEX_DAEMON_TOKEN", "").strip()
    if daemon_port_raw and daemon_token:
        try:
            port = int(daemon_port_raw)
        except ValueError:
            port = 0
        if 1 <= port <= 65535:
            conn_ok = False
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=180.0) as sock:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    payload = (
                        json.dumps({"token": daemon_token, "cmd": cmd, "args": cmd_args}, ensure_ascii=False)
                        + "\n"
                    ).encode("utf-8")
                    sock.sendall(payload)
                    chunks: list[bytes] = []
                    while True:
                        piece = sock.recv(65536)
                        if not piece:
                            break
                        chunks.append(piece)
                        if b"\n" in piece:
                            break
                    raw_line = b"".join(chunks).split(b"\n", 1)[0]
                    if raw_line:
                        resp = json.loads(raw_line.decode("utf-8"))
                        conn_ok = True
            except OSError:
                conn_ok = False
            if conn_ok:
                if not resp.get("ok"):
                    raise FastZipError(
                        f"DexWorker daemon {cmd} 失败：{resp.get('error', 'unknown error')}"
                    )
                res = resp.get("result")
                return res if isinstance(res, dict) else None

    # Direct CLI fallback (cold JVM with TieredStopAtLevel=1 for fast startup)
    java_bin = _resolve_java_exe(java_exe)
    cp = f"{Path(dex_worker_jar).resolve()}{os.pathsep}{Path(apktool_jar).resolve()}"
    env = dict(os.environ)
    existing_jto = env.get("JAVA_TOOL_OPTIONS", "")
    jvm_flags = ["-Dfile.encoding=UTF-8"]
    if "-Xms" not in existing_jto:
        jvm_flags.append("-Xms256m")
    if "-Xmx" not in existing_jto:
        jvm_flags.append("-Xmx1536m")
    if "-XX:+Use" not in existing_jto or "GC" not in existing_jto:
        jvm_flags.append("-XX:+UseParallelGC")
    if "TieredStopAtLevel" not in existing_jto:
        jvm_flags.append("-XX:TieredStopAtLevel=1")
    proc = subprocess.run(
        [java_bin, *jvm_flags, "-cp", cp, "DexWorker", cmd, *cmd_args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip()[-1500:]
        raise FastZipError(f"DexWorker CLI {cmd} 失败（exit={proc.returncode}）：{err_tail}")
    return None


def _default_dex_jobs() -> int:
    try:
        cpus = int(os.environ.get("OP13_CPUS") or os.cpu_count() or 8)
    except ValueError:
        cpus = 8
    return max(2, min(12, cpus))


def dex_open_session(
    session_dir: Path,
    archive_path: Path,
    archive_kind: str,
    *,
    apktool_jar: Path,
    dex_worker_jar: Path,
    java_exe: str | None = None,
    raw_targets: str = "",
    jobs: int | None = None,
) -> None:
    session_dir = Path(session_dir)
    archive_path = Path(archive_path)
    if archive_kind not in ("apk", "jar"):
        raise FastZipError(f"不支持的归档类型：{archive_kind}")
    eff_jobs = jobs if (jobs is not None and jobs > 0) else _default_dex_jobs()
    targets_clean = raw_targets.strip()
    target_list = [targets_clean] if targets_clean else []
    meta_path = session_dir / ".dex-api.json"
    if meta_path.is_symlink():
        raise FastZipError(f"拒绝访问符号链接元数据文件：{meta_path}")
    ready_path = session_dir / "ready"
    norm_archive = archive_path.as_posix() if os.name == "nt" else str(archive_path)

    if ready_path.is_file():
        arch_path_file = session_dir / "archive.path"
        if arch_path_file.is_file():
            rec_archive = arch_path_file.read_text(encoding="utf-8").rstrip("\r\n").replace("\\", "/")
            cmp_archive = norm_archive.replace("\\", "/")
            if rec_archive != cmp_archive:
                raise FastZipError(f"会话归档目标不一致：{norm_archive}")
        arch_kind_file = session_dir / "archive.kind"
        if arch_kind_file.is_file():
            rec_kind = arch_kind_file.read_text(encoding="utf-8").rstrip("\r\n")
            if rec_kind != archive_kind:
                raise FastZipError(f"会话归档类型不一致：{archive_kind}")
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = None
            if isinstance(meta, dict) and meta.get("selective"):
                decoded_set = set(meta.get("decoded_dex") or [])
                all_dex = list(meta.get("all_dex") or [])
                needed = (
                    locate_dex(session_dir / "original.archive", target_list)
                    if target_list
                    else all_dex
                )
                missing = [d for d in needed if d not in decoded_set]
                if missing:
                    dex_worker_call(
                        "decode",
                        [
                            str(session_dir / "original.archive"),
                            str(session_dir / "decoded"),
                            "--jobs",
                            str(eff_jobs),
                            "--meta-out",
                            str(meta_path),
                            "--incremental",
                            "--dex",
                            ",".join(missing),
                        ],
                        apktool_jar=apktool_jar,
                        dex_worker_jar=dex_worker_jar,
                        java_exe=java_exe,
                    )
        return

    fast_rmtree(session_dir, contents_only=True)
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "archive.path").write_text(f"{norm_archive}\n", encoding="utf-8", newline="\n")
    (session_dir / "archive.kind").write_text(f"{archive_kind}\n", encoding="utf-8", newline="\n")
    orig_archive = session_dir / "original.archive"
    shutil.copy2(archive_path, orig_archive)

    decode_args = [
        str(orig_archive),
        str(session_dir / "decoded"),
        "--jobs",
        str(eff_jobs),
        "--meta-out",
        str(meta_path),
    ]
    if target_list:
        matched = locate_dex(orig_archive, target_list)
        decode_args.extend(["--dex", ",".join(matched)])

    dex_worker_call(
        "decode",
        decode_args,
        apktool_jar=apktool_jar,
        dex_worker_jar=dex_worker_jar,
        java_exe=java_exe,
    )
    ready_path.touch()


def dex_build_session(
    session_dir: Path,
    decode_dir: Path,
    *,
    apktool_jar: Path,
    dex_worker_jar: Path,
    java_exe: str | None = None,
    jobs: int | None = None,
) -> None:
    session_dir = Path(session_dir)
    decode_dir = Path(decode_dir)
    eff_jobs = jobs if (jobs is not None and jobs > 0) else _default_dex_jobs()
    entries_file = session_dir / "changed.entries"
    if not entries_file.is_file():
        raise FastZipError("缺少 changed.entries")
    entries = [e.strip() for e in entries_file.read_text(encoding="utf-8").splitlines() if e.strip()]
    if not entries or not all(
        e == "AndroidManifest.xml" or _CLASSES_DEX_RE.fullmatch(e) for e in entries
    ):
        raise FastZipError("存在非二进制 DEX/Manifest 变更条目，回退完整构建")

    if "AndroidManifest.xml" in entries:
        manifest_src = decode_dir / "AndroidManifest.xml"
        if not manifest_src.is_file() or manifest_src.read_bytes()[:4] != b"\x03\x00\x08\x00":
            raise FastZipError("AndroidManifest.xml 不是二进制 AXML，回退完整构建")

    dex_entries = [e for e in entries if e != "AndroidManifest.xml"]
    orig_archive = session_dir / "original.archive"
    versions: dict[str, tuple[str, int]] = {}
    with zipfile.ZipFile(orig_archive, "r") as orig:
        orig_names = set(orig.namelist())
        if not set(entries).issubset(orig_names):
            raise FastZipError("变更条目不在原始归档中")
        for e in dex_entries:
            with orig.open(e) as stream:
                ver = stream.read(8)
            if len(ver) < 8 or ver[:4] != b"dex\n" or ver[7:8] != b"\x00":
                raise FastZipError(f"原始 DEX 头无效：{e}")
            v_str = ver[4:7].decode("ascii", errors="ignore")
            if v_str not in _DEX_API_MAP:
                raise FastZipError(f"不支持的 DEX 版本：{v_str}")
            versions[e] = (v_str, _DEX_API_MAP[v_str])

    # If selective decode was used and a patch added new helper classes into an undecoded smali_classesK,
    # backfill the stock classes of classesK.dex first without clobbering the new helper smali files!
    meta_path = session_dir / ".dex-api.json"
    if meta_path.is_symlink():
        raise FastZipError(f"拒绝访问符号链接元数据文件：{meta_path}")
    if dex_entries and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None
        if isinstance(meta, dict) and meta.get("selective"):
            decoded_set = set(meta.get("decoded_dex") or [])
            undecoded_touched = [e for e in dex_entries if e not in decoded_set]
            for e in undecoded_touched:
                folder_name = "smali" if e == "classes.dex" else f"smali_{e[:-4]}"
                overlay_dir = decode_dir / folder_name
                with tempfile.TemporaryDirectory(prefix=f".backfill-{e}-", dir=str(session_dir)) as td:
                    tmp_dec = Path(td) / "dec"
                    dex_worker_call(
                        "decode",
                        [str(orig_archive), str(tmp_dec), "--jobs", str(eff_jobs), "--dex", e],
                        apktool_jar=apktool_jar,
                        dex_worker_jar=dex_worker_jar,
                        java_exe=java_exe,
                    )
                    base_folder = tmp_dec / folder_name
                    if overlay_dir.is_dir():
                        for sf in overlay_dir.rglob("*.smali"):
                            rel = sf.relative_to(overlay_dir)
                            dst = base_folder / rel
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(sf, dst)
                        fast_rmtree(overlay_dir)
                    os.replace(base_folder, overlay_dir)

    if dex_entries:
        batch_args: list[str] = ["--jobs", str(eff_jobs)]
        for e in dex_entries:
            folder_name = "smali" if e == "classes.dex" else f"smali_{e[:-4]}"
            smali_dir = decode_dir / folder_name
            if not smali_dir.is_dir():
                raise FastZipError(f"缺少 Smali 目录：{smali_dir}")
            _, api_level = versions[e]
            batch_args.extend(["--item", str(smali_dir), str(session_dir / e), str(api_level)])
        try:
            dex_worker_call(
                "build-batch",
                batch_args,
                apktool_jar=apktool_jar,
                dex_worker_jar=dex_worker_jar,
                java_exe=java_exe,
            )
        except FastZipError as build_err:
            print(f"[!] DexWorker build-batch 失败，回退 apktool b：{build_err}", file=sys.stderr)
            java_bin = _resolve_java_exe(java_exe)
            apktool_cmd = [
                java_bin,
                "-Dfile.encoding=UTF-8",
                "-Xms256m",
                "-Xmx1536m",
                "-XX:+UseParallelGC",
                "-XX:TieredStopAtLevel=1",
                "-jar",
                str(Path(apktool_jar).resolve()),
            ]
            for e in dex_entries:
                folder_name = "smali" if e == "classes.dex" else f"smali_{e[:-4]}"
                smali_dir = decode_dir / folder_name
                v_str, api_level = versions[e]
                min_sdk = 35 if v_str in ("040", "041") else api_level
                with tempfile.TemporaryDirectory(prefix=f".one-dex-{e}-", dir=str(session_dir)) as td:
                    tmp = Path(td)
                    (tmp / "apktool.yml").write_text(
                        f"version: 3.0.3\napkFileName: part.jar\nsdkInfo:\n  minSdkVersion: {min_sdk}\ndoNotCompress:\n- dex\n",
                        encoding="utf-8",
                    )
                    moved = tmp / "smali"
                    os.rename(smali_dir, moved)
                    try:
                        subprocess.run(
                            [*apktool_cmd, "b", "-j", "4", "-o", str(tmp / "out.jar"), str(tmp)],
                            check=True,
                        )
                    finally:
                        if moved.exists() and not smali_dir.exists():
                            os.rename(moved, smali_dir)
                    with zipfile.ZipFile(tmp / "out.jar", "r") as zf:
                        (session_dir / e).write_bytes(zf.read("classes.dex"))
        for e in dex_entries:
            out_file = session_dir / e
            if not out_file.is_file():
                raise FastZipError(f"未生成 DEX 输出：{out_file}")
            v_str, _ = versions[e]
            expected_ver = "039" if v_str == "041" else ("040" if v_str == "040" else v_str)
            with out_file.open("rb") as fp:
                hdr = fp.read(0x24)
            if len(hdr) < 0x24 or hdr[:4] != b"dex\n" or hdr[7:8] != b"\x00":
                raise FastZipError(f"生成的 DEX 头部无效：{e}")
            actual_ver = hdr[4:7].decode("ascii", errors="ignore")
            if actual_ver != expected_ver and not (v_str in ("040", "041") and actual_ver in ("039", "040", "041")):
                raise FastZipError(f"生成的 DEX 头部版本不匹配：{e} ({actual_ver} != {expected_ver})")
            if struct.unpack_from("<I", hdr, 0x20)[0] != out_file.stat().st_size:
                raise FastZipError(f"生成的 DEX 长度不完整：{e}")

    if "AndroidManifest.xml" in entries:
        shutil.copyfile(decode_dir / "AndroidManifest.xml", session_dir / "AndroidManifest.xml")


def _parse_kv(raw: str) -> tuple[str, Path]:
    if "=" not in raw:
        raise FastZipError(f"参数格式无效（期望 name=file_path）：{raw!r}")
    name, file_part = raw.split("=", 1)
    if not name or not file_part:
        raise FastZipError(f"参数格式无效（期望 name=file_path）：{raw!r}")
    return _validate_entry_name(name), Path(file_part)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_patch = sub.add_parser("patch", help="Single-pass raw-copy ZIP patch + zipalign + Signing Block")
    p_patch.add_argument("original", type=Path)
    p_patch.add_argument("output", type=Path)
    p_patch.add_argument("--replace", action="append", default=[], metavar="NAME=FILE")
    p_patch.add_argument(
        "--replace-compression",
        choices=("auto", "stored", "match"),
        default="auto",
    )
    p_patch.add_argument("--align", type=int, default=4)
    p_patch.add_argument("--page-align", type=int, default=16384)
    p_patch.add_argument("--signing-block", type=Path, default=None)
    p_patch.add_argument(
        "--signing-block-mode",
        choices=("none", "optional", "required"),
        default="optional",
    )
    p_patch.add_argument("--write-signing-block", type=Path, default=None)
    p_patch.add_argument("--require-nonempty", action="store_true")
    p_patch.add_argument("--verify-contract", action="store_true")
    p_patch.add_argument("--allow-file", type=Path, default=None)

    p_cmp = sub.add_parser("compare-contract", help="Fast raw-stream archive contract verifier")
    p_cmp.add_argument("before", type=Path)
    p_cmp.add_argument("after", type=Path)
    p_cmp.add_argument("--allow", action="append", default=[], metavar="ENTRY")
    p_cmp.add_argument("--allow-file", type=Path, default=None)
    p_cmp.add_argument("--check-entry", action="append", default=[], metavar="NAME=FILE")
    p_cmp.add_argument("--verify-signing-block", type=Path, default=None)

    p_ext = sub.add_parser("extract-entries", help="Extract selected entries from an archive")
    p_ext.add_argument("archive", type=Path)
    p_ext.add_argument("dest_dir", type=Path)
    p_ext.add_argument("entries", nargs="+")

    p_cp = sub.add_parser("copy-tree", help="Parallel Win32 CopyFileW tree copy")
    p_cp.add_argument("src", type=Path)
    p_cp.add_argument("dst", type=Path)
    p_cp.add_argument("--workers", type=int, default=12)

    p_rm = sub.add_parser("rmtree", help="Parallel Win32 recursive delete")
    p_rm.add_argument("target", type=Path)
    p_rm.add_argument("--contents-only", action="store_true")
    p_rm.add_argument("--workers", type=int, default=12)

    p_loc = sub.add_parser("locate-dex", help="O(log N) binary-search DEX class/package locator")
    p_loc.add_argument("archive", type=Path)
    p_loc.add_argument("targets", nargs="+")
    p_loc.add_argument("--csv", action="store_true")

    p_dopen = sub.add_parser("dex-open", help="Open session with DexWorker zero-raw-asset decode")
    p_dopen.add_argument("session_dir", type=Path)
    p_dopen.add_argument("archive", type=Path)
    p_dopen.add_argument("kind", choices=("apk", "jar"))
    p_dopen.add_argument("--apktool-jar", type=Path, required=True)
    p_dopen.add_argument("--dex-worker-jar", type=Path, required=True)
    p_dopen.add_argument("--java-exe", default=None)
    p_dopen.add_argument("--targets", default="")
    p_dopen.add_argument("--jobs", type=int, default=0)

    p_dbuild = sub.add_parser("dex-build-session", help="Assemble modified smali* via DexWorker")
    p_dbuild.add_argument("session_dir", type=Path)
    p_dbuild.add_argument("decode_dir", type=Path)
    p_dbuild.add_argument("--apktool-jar", type=Path, required=True)
    p_dbuild.add_argument("--dex-worker-jar", type=Path, required=True)
    p_dbuild.add_argument("--java-exe", default=None)
    p_dbuild.add_argument("--jobs", type=int, default=0)

    args = parser.parse_args(argv)
    try:
        if args.command == "patch":
            replacements: dict[str, Path | bytes] = {}
            for spec in args.replace:
                name, path = _parse_kv(spec)
                if name in replacements:
                    raise FastZipError(f"重复指定替换条目：{name!r}")
                replacements[name] = path
            patch_archive(
                args.original,
                args.output,
                replacements,
                replace_compression=args.replace_compression,
                align=args.align,
                page_align=args.page_align,
                signing_block_path=args.signing_block,
                signing_block_mode=args.signing_block_mode,
                write_signing_block_path=args.write_signing_block,
                require_nonempty=args.require_nonempty,
            )
            if args.verify_contract:
                allowed = set(replacements.keys())
                if args.allow_file is not None:
                    with args.allow_file.open(encoding="utf-8") as fp:
                        for line in fp:
                            item = line.rstrip("\r\n")
                            if item:
                                allowed.add(item)
                check_files = {
                    k: v for k, v in replacements.items() if isinstance(v, Path)
                }
                verify_sb = (
                    args.write_signing_block
                    if (
                        args.write_signing_block is not None
                        and args.write_signing_block.is_file()
                    )
                    else None
                )
                compare_contract(
                    args.original,
                    args.output,
                    allowed,
                    check_entry_files=check_files,
                    verify_signing_block_path=verify_sb,
                )
        elif args.command == "compare-contract":
            allowed = set(args.allow)
            if args.allow_file is not None:
                try:
                    with args.allow_file.open(encoding="utf-8") as fp:
                        for line in fp:
                            item = line.rstrip("\r\n")
                            if item:
                                allowed.add(item)
                except OSError as error:
                    print(
                        f"无法读取目标条目清单：{args.allow_file}：{error}",
                        file=sys.stderr,
                    )
                    return 1
            check_entries: dict[str, Path] = {}
            for spec in args.check_entry:
                name, path = _parse_kv(spec)
                check_entries[name] = path
            compare_contract(
                args.before,
                args.after,
                allowed,
                check_entry_files=check_entries,
                verify_signing_block_path=args.verify_signing_block,
            )
        elif args.command == "extract-entries":
            extract_entries(args.archive, args.dest_dir, args.entries)
        elif args.command == "copy-tree":
            fast_copy_tree(args.src, args.dst, workers=args.workers)
        elif args.command == "rmtree":
            fast_rmtree(
                args.target, contents_only=args.contents_only, workers=args.workers
            )
        elif args.command == "locate-dex":
            found = locate_dex(args.archive, args.targets)
            if args.csv:
                print(",".join(found))
            else:
                for item in found:
                    print(item)
        elif args.command == "dex-open":
            dex_open_session(
                args.session_dir,
                args.archive,
                args.kind,
                apktool_jar=args.apktool_jar,
                dex_worker_jar=args.dex_worker_jar,
                java_exe=args.java_exe,
                raw_targets=args.targets,
                jobs=args.jobs or None,
            )
        elif args.command == "dex-build-session":
            dex_build_session(
                args.session_dir,
                args.decode_dir,
                apktool_jar=args.apktool_jar,
                dex_worker_jar=args.dex_worker_jar,
                java_exe=args.java_exe,
                jobs=args.jobs or None,
            )
    except (FastZipError, SigningBlockError, OSError, zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, struct.error) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
