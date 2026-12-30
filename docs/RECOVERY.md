# Recovery

## Temporary disable (disable_aacp.txt)

Place a file named `disable_aacp.txt` on a FAT32-formatted USB stick and insert it
into the NBT's USB port before starting the car.  The loader (`aa_loader.c`) checks
for `/fs/usb0/disable_aacp.txt` and `/fs/usb1/disable_aacp.txt` on every start and
skips loading the AACP plugin when it finds either one.  The file's content does not
matter; only its presence is checked.

Remove the USB stick (or the file) and restart iDrive to re-enable the plugin.

## Uninstall (UNINSTALL.BIN)

Copy `UNINSTALL.BIN` to a FAT32-formatted USB stick and insert it into the NBT's USB
port.  The head unit reads the SWIP update on the next start, writes an `uninstall`
request to the staging area, and the boot service removes the plugin, shared files
and both slots on the following restart.

After an uninstall the head unit reverts to its stock iDrive behaviour.

## Slot A recovery

The USB update (`UPD12345.BIN`) installs into Slot B only (`upgrade=True`,
`slot='b'`).  Slot A, the shared loader, the manifest and bootstrap files are never
overwritten by this update.

If Slot B is defective after an update:

1. Insert a USB stick with `disable_aacp.txt` to skip the plugin entirely.
2. Connect via SSH and edit the slot file to switch back to Slot A:

       echo a > /var/opt/hmi/data/rw/NbtAndroidAutoRT/slot

3. Remove the USB stick and restart iDrive.  The loader will start Slot A.

If both slots are defective, use `UNINSTALL.BIN` to remove everything.

## Notes

- The loader, manifest and SRM are never included in the upgrade package.
- SRM is not included in the USB archive (`srm=False`).
- The 2-minute proof mechanism handles automatic rollback: if the new slot crashes
  within 2 minutes of the first start the system reverts to the previous slot.
