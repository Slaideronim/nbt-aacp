# Stage 1: RC4 reference archive vs the current payload inventory

Reference: `.autonomous/reference/UPD12345_RC4.BIN`, sha256 `7fcd924d3a61cdb6749d9a1e35c5ba50a79807bd535afbe345518e7baca0c5a0`,
14131200 bytes (read in memory with `tarfile`; nothing extracted, nothing executed: the archive's first entry is a `/var` symlink).
Current: `installer/usb_inventory.py` (38 slot files) and a current clean-install package of this branch. Status words:
SOFTWARE VERIFIED / VEHICLE VALIDATION PENDING. Labels: PROVEN (read from the bytes) or HYPOTHESIS.

## PROVEN

- RC4 is a POSIX tar (ustar magic, PAX extended headers for the 9 names of 100+ characters), 50 members: the `/var` symlink, the
  SWIP marker, 46 files below `NbtAndroidAutoUpdate/` and the loader + manifest twice (staged `plugin/` and written directly
  below `Plugins/NbtAndroidAuto/`), `request` last (`install b\n`), slot `version` = `2026.12.30-RC4`. Every member: uid/gid 0
  `root`, mtime 1735689600, regular file, non-zero size.
- The 38 slot names of RC4 are exactly `usb_inventory.SLOT_FILES` (no name missing, none extra) and appear in the same order as in the
  current package (`native_service, oneplus_native, nbt_knob, nbt_hwvideo, decode_runner, nbt_cluster, nbt_remote, accessory_window,
  fifo_http, cert.pem, ...`). The archive therefore DID contain the five binaries `nbt_knob`, `nbt_hwvideo`, `decode_runner`,
  `nbt_cluster`, `nbt_remote` (entries 4 to 8, ELF, 221803 / 53579 / 12515 / 314675 / 1246225 bytes, mode 700). The archive is not
  the cause of their absence on the car.
- Differences RC4 -> current: sizes of 9 files (new builds; `nbt_remote` 1246225 -> 2691921, `version` 15 -> 41), `version` text, and
  the new `release.inv` (slot entry 39). Loader in RC4: 13261 bytes (the historical loader, no staging check).
- RC4's `NbtAndroidAuto_ALL_Images.zip` is 22 bytes (an empty zip: `PK\5\6` + zeros). Not related to the five binaries; noted because it is
  a non-empty file a presence check accepts.
- The five are consecutive: header offsets 1259008, 1481728, 1536000, 1549312, 1864704; together with their data they cover the byte range
  1259008 .. 3111441 (1.85 MB). Their predecessor `oneplus_native` (1189135 bytes, entry 3) and successor `accessory_window` (entry 9)
  were extracted.
- What does NOT separate the five from the files that arrived: path length (88 to 93 characters; `native_service` 94, `accessory_window` 96 and
  `libNbtAndroidAutoMain.so` 104 arrived; none of the five needs a PAX header, as `native_service` and `oneplus_native`), size (`oneplus_native`
  is 1189135 bytes, `nbt_remote` 1246225; `decode_runner` is 12515 bytes, smaller files arrived), mode (700 like the others), owner, mtime,
  file type, alphabetical position (order is not alphabetical).

## HYPOTHESIS (no vehicle log; not usable as fact)

- A contiguous loss in extraction order: one interrupted or failed stretch of the SWIP extractor (read error of the stick, a stall, a
  reboot during extraction) between `oneplus_native` and `accessory_window`, with extraction continuing afterwards. It fits "five
  consecutive entries" and "files before and after present"; it is not proven, and whether the extractor continues after a failed
  write is not established.
- A restart while a stick is left in (the extractor re-running) that found part of the tree already there. Not established.
- Path length, entry size, tar format and ownership are all ruled out as the per-file cause by the comparison above (PROVEN that they do not
  discriminate; that no other extractor limit exists is a HYPOTHESIS).

## Consequence (implemented, host-tested, not vehicle-tested)

Because a full archive does not prove a full slot, the boot service of this branch refuses to activate a slot whose `release.inv` does not
match every file (`src/srm/aa_service.h`); the same check of the January service accepted 16 of 38 single-file-missing variants, see
`.autonomous/STAGE1_PROGRESS.md`. A car running the historical loader does not get this check.
