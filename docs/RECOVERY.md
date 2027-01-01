# Recovery

What is verified and what is not: the host tests (`installer/test_usb_release.py`) show that the boot service leaves
slot A and everything outside our folders alone, and that the uninstall package removes only our files. They do **not**
show how the real loader behaves in the car (crash guard, `disable_aacp.txt` stick): that is **vehicle validation
pending**. Step-by-step Russian text: `docs/USB_INSTALLER_FROM_SCRATCH_RU.md` section 21.

## Temporary disable (disable_aacp.txt)

Place a file named `disable_aacp.txt` on a FAT32-formatted USB stick and insert it
into the NBT's USB port before starting the car.  The loader (`aa_loader.c`) checks
for `/fs/usb0/disable_aacp.txt` and `/fs/usb1/disable_aacp.txt` on every start and
skips loading the AACP plugin when it finds either one.  The file's content does not
matter; only its presence is checked. Not tried in the car yet: whether the NBT has mounted
the stick by the time iDrive loads the plugin.

While the plugin is disabled nothing of ours runs, so there is **no SSH** (dropbear is started by `boot.sh`).

Remove the USB stick (or the file) and restart iDrive to re-enable the plugin.

## Uninstall (the uninstall package)

The release entry point writes `uninstall/UPD12345.BIN` (it must be named `UPD12345.BIN` on the stick). Copy it to a
FAT32-formatted USB stick and insert it into the NBT's USB port, then **Settings > Software update**. The head unit
writes an `uninstall` request to the staging area, and the boot service (in the loader) removes the plugin, shared
files and both slots at the following start. It needs a loader that has the boot service.

After an uninstall the head unit reverts to its stock iDrive behaviour. A `srm.cfg` that is not ours stays.

## Slot A recovery

Both USB packages (`clean-install`, `update`) install into Slot B only (`install b`). Slot A is never a target. The
`update` package leaves the loader and the manifest alone; the `clean-install` package writes them (the same two files
it stages).

If Slot B is defective after an update:

1. Insert a USB stick with `disable_aacp.txt` to skip the plugin entirely (no SSH in this state).
2. To use Slot A again: choose it on the About page ("Reboot and use slot A") while iDrive and the plugin run, or,
   when Slot B still runs far enough to answer SSH, `echo a > /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot` and restart
   iDrive. Leaving the update stick in does not select B again (the boot service skips a package whose version is
   already installed complete and activated), but take the stick out anyway.
3. If neither works, use the uninstall package.

If both slots are defective, use the uninstall package to remove everything.

## Notes

- The crash guard is **not** a rollback. A newly installed slot gets an `unproven` mark when the loader starts it. If
  the mark is still there at the next start (the plugin did not run 2 minutes), the loader starts the other slot when it
  is valid, or nothing. A slot that ran 2 minutes without a crash is marked proven. Nothing here restores an earlier
  version of a slot, and a crash guard cannot fix a slot that never got its files.
- The boot service refuses to replace a slot by a staged package that lacks any of the 22 mandatory files (this check is
  in loaders built from the current source; the 13261-byte loader on cars with the original v174 install checks only
  `libNbtAndroidAutoMain.so`).
- SRM is never part of the USB packages of this branch.
