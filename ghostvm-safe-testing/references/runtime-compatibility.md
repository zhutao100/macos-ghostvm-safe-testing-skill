# Runtime Compatibility

## Maintain the Local Inventory

Use [the template](../config/local-vms.example.json) for `config/local-vms.json`. Each record needs a unique `name`, the source `bundle_path` (absolute or `~/`), and the exact `snapshot`. Add only known selection facts: `macos`/`build`, `guest_user`/`guest_uid`, an alternate `ghostvm_app`, `disk_format`, `xcode`/`xcode_ui`, and `python`/`python_path`.

- `xcode_ui`: use `passed` only after cold prompt readiness and a real XCTest pass. Use `blocked` for a known failure or `untested` otherwise.
- `python_app_network` and `ghosttools_shell_network`: record results for the exact `python_path` separately. Only `passed_cold` certifies that launcher for unattended work.
- To migrate an older inventory, flatten only these selection facts into the template. Preserve evidence outside the inventory. Do not store credentials.

## Select A Release

Keep the global CLI unchanged. Install a non-symlink wrapper into an owned directory and prepend it only for the selected session:

```bash
runtime_bin="$(mktemp -d)"
scripts/install_vmctl_wrapper.sh \
  --ghostvm-app /Applications/GhostVM-v3.app \
  --dest "$runtime_bin"
export PATH="$runtime_bin:$PATH"
```

Use that `PATH` for cloning, preparation, safe runs, and guard restoration. In independent shell invocations, prefix each command with `PATH="$runtime_bin:$PATH"` instead. Remove the owned wrapper directory after stopping the VM and restoring state. Per-bundle helper copies are refreshed by normal CLI start; an existing `Helper/` directory does not prove which release will execute.

Keep GhostTools paired with the intended release. Basic REST exec may work across versions without proving event delivery, port forwarding, file streaming, or WebSocket shell compatibility. Verify the guest application's actual bundle version after every replacement or snapshot revert.

## Clone A Prepared Snapshot

Copy the selected snapshot, not a user's current disk or saved memory. Set `source_bundle` to the bundle path from `scripts/ghostvm_vms.py <name>` and `snapshot` to its prepared snapshot:

```bash
clone=$(scripts/ghostvm_clone_snapshot.sh "$source_bundle" "$snapshot")
```

The helper preflights the selected config with `ghostvm_doctor.sh --no-start`, copies the checkpoint into a uniquely named bundle beside the source with `cp -cR`, clears that copy's suspended state, then creates a clone-local snapshot under the same name. For an older clone, read its actual clone-local name with `vmctl snapshot "$clone" list`. Always pass the name on that bundle to reverts and the safe runner.

The source can be stopped or suspended, but do not run the copied hardware identity concurrently with it. Use the release's identity-regenerating clone operation for a separately provisioned long-lived VM. Start the disposable clone through the safe runner with `--keep-running --cmd ':'` before invoking guest readiness. A runtime doctor stops a clone it started; it is not a session launcher. [Restore the guard](remote-exec.md#continue-a-safe-test-session) before removing a task-owned clone.

Keep the disposable bundle in the VM library listed by `vmctl list`; only the input and artifact shares belong in a scratch directory. Some releases can start an out-of-library bundle and report it running via `vmctl status`, yet `vmctl socket` returns `VM not found` and the safe runner cannot discover the helper. Stop that clone and prepare a uniquely named clone in the library before retrying. Do not guess a socket from the basename: it does not identify the bundle.

## Prepared Snapshot Maintenance

Use this path only when the user explicitly requests replacement of an existing prepared snapshot. Ordinary evaluations still create uniquely named clones without changing the source snapshot.

1. Inventory the original with `doctor --no-start`. Record its stopped/suspended state, current config/identity checksums, disk and saved-memory metadata, and other snapshot metadata. A suspended original stays suspended throughout maintenance.
2. Clone only the prepared snapshot as above. Clear a stale suspended flag on the clone, pin the intended helper release, and keep test CPU/memory bounded. Do not regenerate hardware identity for a repair that will be published back to the same source.
3. Reproduce the missing capability in the clone. `--require-python <minimum>` checks interpreter/stdlib readiness, not Local Network. For a Python network job, follow the [launcher-specific cold verification procedure](headless-automation-gating.md#prime-the-responsible-python-app): Launch Services uses `--python <absolute-guest-interpreter> --python-network-only`; a direct GhostTools shell needs its own exchange. For UI jobs also check blocking prompts, Xcode, real AppleEvents and an XCTest interaction.
4. Repair only the demonstrated problem. Export evidence; remove task-owned test projects, added credentials, installer payloads, and temporary jobs. Preserve the existing account/profile. Stop the clone and restore its automation guard before creating a new stopped-state candidate snapshot.
5. Cold-boot the candidate through the safe runner and repeat the capability checks. For Python Local Network, require the same interpreter and launcher, a successful data exchange and no blocking alert; never publish from a warm approval or stdlib-only pass. Test successful and nonzero guest jobs, RO input/RW output, and guard restoration.
6. Preserve the old prepared snapshot under a unique backup directory outside the VM's `Snapshots/` directory. Stage the verified candidate separately, compare its hardware model/machine identity with the old snapshot, and retain the original snapshot's resource policy and persistent share settings. The candidate must have `isSuspended: false` and no session shares.
7. Replace only `Snapshots/<Prepared>` using same-filesystem directory renames, with rollback if publication fails. Never invoke source-bundle revert, discard-suspend, or start: those would affect the user's current disk/config/RAM rather than just the prepared recovery point. Preserve unrelated snapshots.
8. Cold-boot a disposable clone of the published snapshot and repeat the same launcher-specific check before marking it ready. Stop the clone and restore its guard. Compare the original current state and unrelated snapshots; record the tested versions, launcher, results and limitations without machine-specific paths or credentials.

Keep the previous snapshot backup until the user chooses its retention policy. Coarse snapshot replacement does not repair or migrate the original VM's suspended current session.

When the user instead explicitly requests replacing entire original VMs and discarding old states without backups, use [Whole-VM Consolidation](guest-os-upgrades.md#whole-vm-consolidation). That authorization permits removal of the named original current disks/saved sessions and obsolete histories; it does not permit deleting unrelated VMs or falsely certifying unattended readiness.

For OS maintenance, read [Guest OS Upgrades](guest-os-upgrades.md). Full-installer package deployment is not OS installation; verify the restarted guest's version/build and usable RAM before publishing. Prepare from a newly upgraded base to avoid reverting away the upgrade.

## macOS 27 Consent Stores

Observed user TCC databases on macOS 27.0.1 and 27.2 live under:

```text
/private/var/containers/Data/ProtectedSystem/<container>/Data/Library/Application Support/com.apple.TCC/TCC.db
```

Identify TCC containers by `.com.apple.containermanagerd.metadata.plist`, `MCMMetadataIdentifier == com.apple.tccd`, and `MCMMetadataOwnership.uid`. Do not choose an arbitrary UUID directory, create a replacement legacy database, or assume a missing home-directory database means there is no user store.

Select a known guest account explicitly:

```bash
# Obtain this value inside the running disposable guest.
id -u <guest-user>

# Stop/revert only an owned disposable VM.
scripts/ghostvm_prepare_headless_automation.sh \
  --vm <Disposable> \
  --base-snapshot <Base> \
  --snapshot automation-ready \
  --user <guest-user> \
  --user-uid <guest-uid> \
  --xcode-ui-testing
```

- Explicit UID selection scopes protected-store writes. Automatic discovery without a selected account includes user UIDs and root, not unrelated daemon accounts.
- Readable guest directory-service records can resolve selected names, but host permissions may prevent access even with ownership disabled. Pass `--user-uid` rather than inferring it from `stat`.
- Preserve unknown nullable/defaulted TCC columns; reject unknown required columns without defaults. macOS 27 adds a defaulted `reminder_count` column.
- Keep Xcode's Automation Mode and Developer Tools bootstrap separate from TCC rows.
- Verify a real AppleEvent and an XCTest launch/interaction, not just successful SQLite writes or snapshot creation.
- Resolve the default browser through the native application-handler API, not a private LaunchServices plist. Registration can enqueue multiple consent dialogs; even correct handler lookups do not prove those dialogs have closed. Check CoreServicesUIAgent and UserNotificationCenter windows before testing mouse input. Regenerating a clone's machine identity can surface guest account alerts; use an account-free automation image where possible and never alter the original VM's account state.

The stopped-guest seeding path works from a macOS 26 host against macOS 27 data volumes. This does not establish compatibility for every future APFS or TCC schema.

## Disk Formats

GhostVM v3 can create ASIF disks on macOS 26+ hosts. Both evaluated releases use `config.json` version 1 and the filename `disk.img`; the filename alone does not identify the disk format.

Verified on a macOS 26.7.1 host: v2.11.0 discovers and cold-boots a v3 ASIF bundle with schema version 1, including basic exec/clipboard with a v3 guest agent. V2 snapshot create/revert preserves ASIF and rolls guest contents back. V2's unchanged Virtualization.framework attachment supplies disk support even though its UI does not label ASIF. Do not generalize this to older hosts or conclude that v2 offers conversion or format-aware management.

ASIF migration creates a separate bundle and does not transfer the source snapshot history. Preserve the source and create new stopped-state snapshots after verifying the destination. Snapshot reverts copy the snapshot's image format and configuration, so keep RAW and ASIF recovery points unambiguous.

The offline seeder checks `disk.img` magic. RAW uses `hdiutil attach -owners off`; ASIF uses `diskutil image attach --mountOptions noowners` because the evaluated host's `hdiutil attach` rejects ASIF. Both consume plist entities; ASIF's bare `diskN` device entries are normalized before mount/eject. ASIF cleanup uses `diskutil eject`. Reverify mount discovery, selected consent stores, guest boot, and RO/RW shares after migration.

## State Boundaries

- Coarse GhostVM snapshots contain disk, configuration, hardware identity, and auxiliary storage, not saved guest RAM.
- A suspended configuration without `suspend.vzvmsave` is not a resumable snapshot. Clear the suspended flag only on the disposable clone before cold boot.
- Saved-memory restoration is a separate compatibility check from disk boot. Preserve the original saved state and never use a user's suspended VM for an evaluation.
- ASIF saved-memory resume did not reach readiness in mixed-version and same-v2 control attempts; the framework reported restore failure with "permission denied". This does not establish a cross-version incompatibility. Keep stopped-state recovery points and do not promise RAM portability.
- Guest snapshot rollback does not restore host helper defaults or writes through host shares.

## Transport Checks

- Host `/health` is liveness only. Parse the guest JSON `exitCode`; the raw CLI's process status is insufficient.
- The evaluated v3 beta waits for EOF on unframed empty HTTP requests. Send `Content-Length: 0` with raw-client GET requests. Its CLI half-closes the write side, so this regression may not appear through `vmctl remote health`.
- Both evaluated releases can block on pipe-sized REST output. V3's intended drains run behind the process wait on a serial queue. Redirect build/test logs to the writable artifact share; use the v3 PTY for streaming terminal interaction, not large REST responses.
- V3's raw guest connection has a fixed 30-second receive timeout independent of the requested exec timeout. A silent 32-second command with a 45-second exec deadline returned HTTP 500/`errno 35` after 30 seconds. The safe runner instead launches a detached guest job, polls the atomic exit artifact through the RW share, and bounds the job with its own deadline.
- Xcode preparation's root bootstrap still uses direct exec. If first-launch work exceeds the transport deadline, complete that bootstrap from inside the disposable guest or through the detached safe runner before repeating preparation. Increasing its exec timeout alone is insufficient.
- A transport deadline is not process-tree cancellation. Stop the disposable VM before reverting or restoring host settings.
- v3's WebSocket shell is useful for repeated terminal commands, but its CLI exit status must not be treated as the guest shell's exit status.
