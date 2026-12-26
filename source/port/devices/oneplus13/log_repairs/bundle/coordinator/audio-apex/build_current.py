#!/usr/bin/env python3
"""Build an isolated current-input Bluetooth APEX with only validated JNI logs changed."""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from apex_common import attributes, identity, load_storage, msys_path, new_output, no_links, regular, work_directory
from check_key import check as check_key


def load_patch(module):
    source = regular(module)
    spec = importlib.util.spec_from_file_location("coordinator_audio_jni_patch", source)
    patcher = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = patcher
    spec.loader.exec_module(patcher)
    return patcher


def run_build(args):
    work = work_directory(args.work)
    work.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="build.", dir=work))
    def output_path(relative):
        return new_output(run_dir / relative, root=run_dir)

    report = output_path("build-result.json")
    record = {"state": "building", "started": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "input": str(args.input), "run": str(run_dir), "commands": [],
              "production_written": False, "device_used": False, "runtime_verified": False,
              "lhdc_functionality_patched": False, "trust_key_replaced": False,
              "output_payload_extracted_or_mounted": False, "hashes_computed_for_identification": False}

    def save():
        # The report belongs to this newly-created run. Never follow a link.
        no_links(report)
        if report.exists() and (report.stat().st_nlink != 1 or not report.is_file()):
            raise ValueError("report was replaced by an unsafe file")
        report.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def command(argv, *, check=True, capture=True, allowed_returncodes=(0,)):
        argv = list(map(str, argv))
        print("RUN", Path(argv[0]).name, " ".join(argv[1:3]), flush=True)
        proc = subprocess.run(argv, text=True, encoding="utf-8", errors="replace",
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        record["commands"].append({"argv": argv, "exit_code": proc.returncode,
                                   "output": proc.stdout + proc.stderr})
        save()
        if check and proc.returncode not in allowed_returncodes:
            raise RuntimeError("command failed: " + Path(argv[0]).name + " (exit " + str(proc.returncode) + ")")
        return proc

    save()
    try:
        source, port = regular(args.input), no_links(args.port)
        zipalign = regular(args.zipalign)
        patcher = load_patch(args.jni_patch)
        storage = load_storage(port)
        storage.run = command
        avbtool = regular(port / "features/fix_oplus_lhdc/tools/avbtool")
        key = regular(port / "features/fix_oplus_lhdc/keys/com.android.bt.avb.pem")
        tools = {name: storage.check_tool(name, name) for name in ("debugfs", "e2fsck", "resize2fs", "truncate")}
        record.update(input=str(source), input_identity=identity(source), input_attributes=attributes(source),
                      key=str(key), key_identity=identity(key),
                      jni_patch=str(regular(args.jni_patch)), storage_helper=str(port / "features/fix_oplus_lhdc/repack_bt_apex.py"))
        code, key_report = check_key(port, source, run_dir, allow_project_key_transition=True)
        record["key_check"] = str(key_report)
        if code:
            raise ValueError("current input key check failed; see " + str(key_report))
        key_result = json.loads(key_report.read_text())
        infos, contents = storage.zip_members(source)
        if identity(source) != record["input_identity"]:
            raise ValueError("source changed while reading its ZIP")
        manifest = contents[storage.unique_member_index(infos, storage.MANIFEST_MEMBER)]
        if storage.apex_manifest_name(manifest) != "com.android.bt":
            raise ValueError("current APEX manifest is not com.android.bt")
        original_key = contents[storage.unique_member_index(infos, storage.PUBKEY_MEMBER)]
        project_key = regular(Path(key_result["derived_public_file"])).read_bytes()
        key_transition = project_key != original_key
        if key_transition != key_result["project_key_transition_planned"]:
            raise ValueError("public key transition differs from the checked current ZIP")
        record.update(project_key_transition_planned=key_transition,
                      existing_repack_policy=key_result["existing_repack_policy"])
        signing = storage.read_preserved_signing_block(source)
        record.update(original_signing_block_bytes=len(signing), original_public_key_bytes=len(original_key),
                      original_zip_members=[info.filename for info in infos])
        payload = output_path("payload.img")
        with payload.open("xb") as output:
            output.write(contents[storage.unique_member_index(infos, storage.PAYLOAD_MEMBER)])
        # Validate the current inode before removing/replacing only the JNI entry.
        original_stat = storage.read_debugfs_stat(tools["debugfs"], payload, "/lib64/libbluetooth_jni.so")
        storage.validate_payload_stat(original_stat, "libbluetooth_jni.so")
        match = re.search(r"Links:\s+(\d+)\b", original_stat)
        if not match or int(match[1]) != 1:
            raise ValueError("payload JNI has unknown or multiple inode links")
        record["original_payload_jni_stat"] = original_stat
        jni = output_path("libbluetooth_jni.so")
        command([tools["debugfs"], "-R", "dump /lib64/libbluetooth_jni.so " + msys_path(jni), msys_path(payload)])
        data = regular(jni).read_bytes()
        patched, edits = patcher.patch(data)
        if len(edits) != 4 or any(edit["status"] not in {"patch", "already_patched"} for edit in edits):
            raise ValueError("JNI patch did not return four recognized instruction states")
        if len(data) != len(patched):
            raise ValueError("JNI log patch unexpectedly changed file length")
        allowed = {offset for edit in edits for offset in range(edit["file_offset"], edit["file_offset"] + 4)}
        differences = [index for index, (left, right) in enumerate(zip(data, patched)) if left != right]
        if set(differences) - allowed:
            raise ValueError("JNI patch modified bytes outside its four planned instructions")
        record.update(edits=edits, jni_input_bytes=len(data), jni_changed_bytes=len(differences),
                      jni_input="fresh dump from this current input APEX", jni_patch_api="patch(data)")
        if not differences:
            if not all(edit["status"] == "already_patched" for edit in edits):
                raise ValueError("unchanged JNI did not report an exact patched state")
            if identity(source) != record["input_identity"] or identity(key) != record["key_identity"]:
                raise ValueError("input or key changed during the semantic check")
            record.update(state="already_patched", output=None, source_unchanged=True,
                          project_key_transition_planned=False,
                          key_transition_skipped_reason="JNI already patched; current trust retained",
                          finished=datetime.datetime.now(datetime.timezone.utc).isoformat())
            save()
            return record
        repeated, repeated_edits = patcher.patch(patched)
        if repeated != patched or not all(edit["status"] == "already_patched" for edit in repeated_edits):
            raise ValueError("new JNI is not idempotent")
        record["jni_in_memory_idempotent"] = True
        jni.write_bytes(patched)
        storage.grow_payload(payload, str(avbtool), tools["debugfs"], tools["e2fsck"],
                             tools["resize2fs"], tools["truncate"])
        storage.delete_if_present(tools["debugfs"], payload, "/lib64/libbluetooth_jni.so")
        output = storage.debugfs_write(tools["debugfs"], payload, "write " + msys_path(jni) + " /lib64/libbluetooth_jni.so")
        if "Allocated inode:" not in output:
            raise ValueError("JNI replacement did not allocate an inode")
        context = output_path("system_lib_file.context")
        with context.open("xb") as context_file:
            context_file.write(storage.SYSTEM_LIB_CONTEXT.encode("ascii") + b"\0")
        storage.set_payload_metadata(tools["debugfs"], payload, "/lib64/libbluetooth_jni.so", context)
        final_stat = storage.read_debugfs_stat(tools["debugfs"], payload, "/lib64/libbluetooth_jni.so")
        storage.validate_payload_stat(final_stat, "libbluetooth_jni.so")
        record["staged_payload_jni_stat"] = final_stat
        command([tools["e2fsck"], "-fy", msys_path(payload)], allowed_returncodes=(0, 1))
        command([tools["resize2fs"], "-M", msys_path(payload)])
        command([tools["e2fsck"], "-fn", msys_path(payload)])
        if identity(key) != record["key_identity"]:
            raise ValueError("AVB key identity changed before signing")
        storage.sign_payload(payload, str(avbtool), key, "com.android.bt")
        candidate = output_path("candidate/system/system/apex/com.android.bt.apex")
        candidate.parent.mkdir(parents=True)
        unaligned = output_path("unaligned.apex")
        storage.repack_zip(infos, contents, payload, unaligned, candidate, str(zipalign),
                           replacements={storage.PUBKEY_MEMBER: project_key} if key_transition else {},
                           signing_block=signing)
        # Check only the small outer public-key member; do not extract/read back the payload image.
        import zipfile
        with zipfile.ZipFile(candidate) as outer:
            if outer.read(storage.PUBKEY_MEMBER) != project_key:
                raise ValueError("candidate public key differs from its existing-project-key AVB signer")
        # The storage helper validates all non-payload members except the explicit public-key transition,
        # original Signing Block bytes, ZIP membership/order and payload alignment.
        if identity(source) != record["input_identity"] or identity(key) != record["key_identity"]:
            raise ValueError("input or key changed during the build")
        source_info = source.stat()
        os.chown(candidate, source_info.st_uid, source_info.st_gid)
        shutil.copystat(source, candidate, follow_symlinks=False)
        if attributes(candidate) != record["input_attributes"]:
            raise ValueError("candidate did not retain the current input mode, owner or xattrs")
        candidate_info = identity(candidate)
        if (candidate_info["device"], candidate_info["inode"]) == (source_info.st_dev, source_info.st_ino):
            raise ValueError("candidate inode aliases the source")
        record.update(state="built", output=str(candidate), output_identity=candidate_info,
                      original_apex_pubkey_preserved=not key_transition,
                      trust_key_replaced=key_transition, new_private_key_generated=False,
                      original_apk_signing_block_preserved=True,
                      original_meta_inf_preserved=True, outer_archive_contract_checked_by_existing_helper=True,
                      payload_avb_signed_with_matching_existing_key=True, payload_avb_verified=False,
                      outer_content_signatures_regenerated=False, source_unchanged=True,
                      output_attributes=attributes(candidate),
                      finished=datetime.datetime.now(datetime.timezone.utc).isoformat())
        save()
        print(json.dumps({key: record[key] for key in ("state", "run", "output", "jni_changed_bytes",
                                                      "original_apex_pubkey_preserved", "runtime_verified")}), flush=True)
        return record
    except Exception as error:
        record.update(state="blocked_or_failed", error=str(error))
        save()
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("port", "input", "work", "zipalign", "jni-patch"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    try:
        run_build(args)
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
