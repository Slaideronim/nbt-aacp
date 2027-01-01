# PROGRESS (resume from here after compaction)
Branch: feature/nbt-usb-branding-release (base 4e9d636a). Repo: /workspace/private-Git/bmw/nbt-aacp. Build host: ssh vmhost (docker only there). Isolated build dir: vmhost:/tmp/nbt-usb-build, logs vmhost:/tmp/nbt-usb-logs (run_build.sh <id> -> build-<id>.log). Sync: /tmp/sync_usb.sh (container /tmp, recreate if lost: shallow clone .git + tracked/untracked files tar).
Do NOT touch rc3 build, releases/, release/. Worktree only; no commits by S1.

## Stage 1 (Subagent 1 owner)  status: IMPLEMENTED IN TREE, build #2 running (started 2027-01-01 ~01:55), docs pending
### Evidence (CONFIRMED)
- Boot service (aa_service.h) is INSIDE the loader libNbtAndroidAuto.so; it only swaps already-extracted dirs. The AGENTS.md cause "upgrade excluded bootstrap so the boot service could not extract the 5 files" is refuted: extraction is BMW's SWIP extractor, not our service.
- release/UPD12345.BIN (a166b174, 12-31) loader=13261/3286902679 (= v174 loader, strings: only main.so check, NO 22-file staging check), manifest 1050 CRLF (content == repo manifest 1026 LF modulo EOL). releases/2026.12.31 was an SRM package (guard+srm.cfg under /opt/sys, loader 13563). FINAL-118acb62 loader 13261, manifest 1026.
- Repo build produces loader ~13935 (with staging check) -> shipped packages carried an older loader, so on-car 22-file gate never existed on cars with 13261 loader.
- Old loader explicit 'install b' same-version re-extraction (USB left in) reinstalls/re-selects; same-version text skip could leave an incomplete slot forever.
### Changes made
- src/srm/aa_service.h: shared aa_svc_dir_complete (22 names), incomplete staging => discard whole staged pkg, skip-redundant only when slot complete (+activated mark for explicit slot), 'activated' mark written last. test_aa_service_host.c 82 checks pass.
- scripts/build_remote.py: SOURCE_DATE_EPOCH for compile stamp (reproducibility).
- installer: usb_inventory.py (single inventory), verify_usb_package.py (independent verifier), usb_fixtures.py, svc_driver.c, test_usb_release.py (80 tests), test_installer_guard.py hermetic (195 ok); nbt_aa_installer.py (workflows clean/update, policy slot B only, no SRM, validate_manifest, write_usb_update free-space+tmp cleanup, CLI --usb-workflow), make_payload.py --out.
- scripts/build_usb_release.py = release entry point (fail-closed).
### TODO
build #2 -> run entry point (--allow-dirty) -> artifacts+sha; docs (USB_INSTALLER_FROM_SCRATCH_RU.md, USB_INSTALLATION_RU.md, BUILD_RUNBOOK.md root+docs, AGENTS.md, RECOVERY.md claim fixes); entry-point failure tests; mutation checks; final report.
### Incident
S1 ran `docker kill` on all running containers on vmhost by mistake (xargs); verified nginx/vaultwarden/devbox still Up (11d/3w); only the nbt builder container was stopped. Report to coordinator.

## Build #2 result
build #2 EXIT=0 (34m30s). Loader 14488 B cksum 1287091281. Release (DIRTY test build) build/usb-release/2026.12.31-FINAL-4e9d636a+DIRTY-5a7429cb: clean 35ed9569..., update 73619163..., uninstall e1dfb958...; verify OK, sha256sum -c OK.
Not done: clean rebuild #3 reproducibility compare; build/status/clean of usb_build_host.sh only partly exercised (fetch verified).
Manual docs/USB_INSTALLER_FROM_SCRATCH_RU.md written.

## Coordinator checkpoint (2027-01-01)
Independent re-run by coordinator: test_usb_release.py 91 OK; test_installer_guard.py all passed. aa_service.h diff reviewed: boot service only (not SRM guard).
S1 resumed for: --reference-loader option, clean rebuild #3 compare, usb_build_host.sh build/status/clean, fail-closed entry-point tests, no-SRM entries check.
Next: S2 independent verification of Stage 1 -> commit Stage 1 checkpoint -> Stage 2 (S2 owner).

## Coordinator follow-up (done)
1. --reference-loader FILE: accepts only 13261 B / cksum 3286902679; extra folder clean-install-reference-loader/; verifier flag --reference-loader; update never carries loader; HEAD loader default, NOT vehicle-proven. Tests: accept, 3 reject cases + missing file, verifier flag not an excuse (mutation checked: cksum check removed -> caught). Positive test uses a crafted 13261/3286902679 stand-in (GF(2) solved), never the real v174 bytes.
2. Rebuild #3 (fresh /tmp/nbt-usb-build3, same commit, SOURCE_DATE_EPOCH): 446 files, 441 identical, 5 differ: dropbear, sftp-server, oneplus_native, nbt_carplay (embedded qnx-build-<time> dir name), NbtAndroidAuto_ALL_Texts.zip (zip mtimes). Loader identical (14488 B / 1287091281). NOT byte-reproducible; fix untried.
3. usb_build_host.sh: sync --worktree, local, build, status, fetch, clean all exercised. Bug found+fixed: single-quoted log name gave literal build-$1.log (rendering re-verified, not re-run in a build). Entry-point fail-closed tests added: tampered finished BINs (content bytes of 8 members x 2 workflows), missing pem/ca/disable_aacp source, SHA256SUMS mismatch.
4. SRM: src/srm/aa_service.h = shared boot service (compiled into loader AND guard). It contains pre-existing /var/opt/sys branches (staged sys/, uninstall of OUR srm.cfg/guard); my diff touches none (git diff grep). Our packages never stage sys/. No SRM artifacts in any produced SWIP (clean/update/uninstall/reference variant listed; only hook-named entry is slot/libnbt_aa_hook.so in slot-b). Test asserts it.
5. No broad docker kill; only my own build container ran (no kills this round).

## STAGE 1 COMMITTED a07891c5: SOFTWARE VERIFIED / VEHICLE VALIDATION PENDING (S2 verified: 96+195+82+68 tests). Next: Stage 2 (S2 owner), S1 regression-verifies.

## Stage 2 (S2 owner) - branding/UI  [implemented in tree, uncommitted]
- VERSION (2027.01.01) = single release number; scripts/product_info.py (name, contact, release_version, user_version); make_payload.build_version and build_usb_release.make_version use it (technical version format unchanged: <VERSION>-<label>-<commit8>+CLEAN|DIRTY-fp).
- Web: default.html title/alt/About card (name, tagline, contact, user version, installed package, Licenses link); no repo/commit/compiled; static/logo.svg (+ removed local/logo.png override in build_remote.pack); static/licenses.html; GET /build-info.txt (auth, unlinked) keeps technical provenance; Updates tab shows user versions; "NBT Android Auto / CarPlay" -> product name (html/js/ro json).
- HMI: About page (52): NBT AACP by Slaider / CarPlay and Android Auto for BMW NBT / Contact: @mrSlaider / Version: <user>; slot lines use userVersion (settings.hpp); new raDataModel 1035 + label 1034; copyright line removed.
- Tests: installer/test_branding.py (26), src/idrive/test_user_version_host.cpp. test_usb_release.py: TRACKED += 'VERSION' (temp repo needs it).
- Compile check (vmhost docker, own container, incremental: build_remote.py + qcc aa_entry_plugin.cpp only, build/inc): OK. Full clean build still needed at integration.
- Open: Route tab uses online OSM tiles + OSRM (functional, allowlisted); Updates log line "Package <technical>" (update.hpp) and installer GUI strings not touched.
## STAGE 2 COMMITTED 43c9ea38. Next: final integration (clean build from clean HEAD, USB+WiFi pkgs, releases/<ver>/)

## Final integration, phase A (tooling; uncommitted)
- installer/wifi: new check.sh, logs.sh, common.sh; install/verify/status use COMPATIBLE.tsv (size+cksum list; shared loader never replaced), no hardcoded Slot A version (baseline .slot-a-baseline), MANDATORY.txt (22) gate. README-RU updated.
- scripts/build_wifi_package.py (fail-closed, verify_wifi_zip, --verify); installer/test_wifi_package.py (14 tests: zip extracted, scripts run vs mock QNX + real boot service; historic-5, tamper, guards). installer/wifi_testkit/ shared mock ssh.
- scripts/check_abi.py (pure Python ELF gate, --readelf cross-check) wired into build_usb_release.check_build_folder (=> usb, wifi, assemble); installer/test_abi_gate.py (10). usb_fixtures.make_elf.
- scripts/assemble_release.py + installer/test_assemble_release.py (6): releases/<VERSION>/ USB, WIFI, RECOVERY, DOCS, SHA256SUMS; refuses dirty/stale/ABI/test failure/existing folder. releases/ is git-ignored => artifacts untracked.
- Docs: WIFI_INSTALLATION_RU.md, RECOVERY-RU.md, RELEASE_NOTES_RU.md new; manual, BUILD_RUNBOOK, AGENTS.md, USB_INSTALLATION_RU updated.
- Real run: build #4 (worktree, EXIT=0) -> check_abi OK (27 ELF) -> assemble_release --allow-dirty with ALL suites: 534 passed 0 failed 0 skipped -> /tmp/nbt-rel-test (test build, 2027.01.01-TEST-DIRTY-84f022dd). Loader 14488 B.
