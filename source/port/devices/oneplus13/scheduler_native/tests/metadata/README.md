# Metadata integration verification

Run on Linux ext4 so chmod/chown assertions test real inode metadata. WSL
`/mnt/e` without DrvFS metadata does not implement these permission semantics.

```sh
python3 tests/metadata/test_metadata.py --port /root/oneplus13-hyperos4-work/port \
  --output /tmp/op13-scheduler-metadata-isolated-unique
```

The six tests exercise the unmodified framework metadata and SELinux parsers:
config/DNA_config selection, inode/fsconfig preservation, missing-parent labels,
idempotence, Binder service and full-selector seapp cross-partition retention,
conflict detection before metadata writes, and missing runtime contexts creation.

`verified-ext4-result.json` is the successful run. `run-1/` records the initial
DrvFS fixture attempt: permission assertions failed because every inode appeared
as 0777; the same test passed once run on ext4. No original project was modified.
