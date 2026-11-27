---
name: ghostvm-safe-testing
description: Use GhostVM/vmctl to run macOS tests in a disposable VM with snapshot reverts, read-only host inputs, writable artifact export, automation prompt pre-seeding, and host config restoration. Trigger when a task mentions GhostVM, GhostTools, vmctl, macOS VM sandboxing, or safe agentic VM testing.
license: MIT
metadata:
  author: ghostvm-safe-testing-skill
  version: "0.7.2"
  compatibility: macOS 15, 26, and 27 on Apple Silicon with GhostVM installed, a prepared .GhostVM bundle, GhostTools running in the guest, and Python 3 on the host.
---

# GhostVM safe testing

## Execution contract

Use this skill to run macOS commands/tests inside a GhostVM guest without mutating host inputs.

Default invariants:

Use an owned disposable clone for evaluations; preserve a human user's original VM and saved memory.

1. Revert a known snapshot before the run.
2. Mount host input read-only and host artifact output writable.
3. Copy input into a guest-local workspace before running commands.
4. Export only logs, patches, and requested artifacts to the writable output.
5. Prefer `--keep-running` for any likely multi-round agent workflow.
6. Before final reporting, stop the VM and restore temporary GhostVM config/defaults.
7. Do not delete, replace, or recreate existing snapshots unless the user explicitly requested it.

## First checks

1. Check `config/local-vms.json` before asking for VM names, snapshots or guest users. Match the OS, snapshot, interpreter **and launcher**. Under `prepared_snapshot_validation`, `python_app_local_network` covers Launch Services; `ghosttools_shell_python_local_network` covers a direct GhostTools shell. Do not start an unattended job on a known `failed_cold` launcher or substitute the other launcher's grant.
2. Check the selected snapshot's saved `config.json` without starting the source VM. Set `vm` and `snapshot` from the inventory; a prepared image may have `automation-ready` but no `clean-state`. A runtime doctor also checks the current configuration of the disposable clone it will boot.

```bash
scripts/ghostvm_doctor.sh --vm "$vm" --snapshot "$snapshot" --no-start
```

Use `--no-start` for static inventory checks, including a user's suspended original. [Clone the selected snapshot](references/runtime-compatibility.md#clone-a-prepared-snapshot); keep `clone` and its actual `clone_snapshot` for all runtime commands. The normal doctor stops a clone it started. For guest readiness on a stopped clone, start the [safe loop](#run-the-safe-loop) with `--keep-running --cmd ':'`, then retry readiness.

If `vmctl` is missing or is a symlink, install the wrapper:

```bash
scripts/install_vmctl_wrapper.sh --ghostvm-app /Applications/GhostVM.app
```

GhostVM Host API requires normal helper start. Do not use `vmctl start --headless` for this skill’s remote-exec workflow.

Pin the runtime through a private wrapper directory on `PATH` when multiple GhostVM releases are installed; do not replace the host's default CLI. Read [Runtime Compatibility](references/runtime-compatibility.md) before mixing v2/v3 helpers, guest agents, disk formats, or suspended state. `/health` checks only the host helper; require a successful guest JSON `exitCode`. Doctor, preparation, and safe runs allow 120 seconds for cold guest initialization; set `GHOSTVM_READY_TIMEOUT` to override this bounded read-only readiness wait.

## Prepare an automation-ready snapshot

Use this when the VM is fresh, when UI/AppleScript/local-network prompts are expected, or before long-running agent sessions.

```bash
scripts/ghostvm_prepare_headless_automation.sh \
  --vm <Name> \
  --base-snapshot clean-state \
  --snapshot automation-ready
```

This performs stopped-VM offline seeding and tuning:

- Local Network CIDR exemptions.
- TCC grants for baseline automation clients and optional Xcode UI-testing clients.
- Safari JavaScript-from-Apple-Events preference for selected/detected users.
- Vanilla macOS automation tuning: automatic update downloads/installs off, timed screen lock suppressed, Time Machine new-disk prompts suppressed, Spotlight indexing opt-out marker.
- Host config guard around prepared snapshot creation and any priming boot, so stale shares, bridged networking, port forwards, and helper defaults do not block automation.

Rules:

- For macOS 27, pass `--user <name> --user-uid <uid>` when selecting an account. Obtain the UID with `id -u` inside the guest, not from the ownership-disabled host mount. The seeder discovers protected TCC containers using their metadata and fails rather than guessing a selected user's UID.
- If `--snapshot` already exists, choose a new snapshot name.
- Python network preparation is candidate-only: never combine `--verify-python-local-network` with `--replace-snapshot`. Preparation stops the guest and restores its persistent config before snapshotting. Cold-verify a clone of the candidate, retain the original backup, then [publish separately](references/runtime-compatibility.md). Other preparation can use `--replace-snapshot` only on explicit instruction to overwrite that snapshot.
- Use `--keep-security-responses` only when the user wants Security Responses/system data auto-install to remain unchanged.

For Xcode/XCTest UI automation:

```bash
scripts/ghostvm_prepare_xcode_ui_testing.sh \
  --vm <Name> \
  --base-snapshot clean-state \
  --user agent
```

For a job requiring Python.org Local Network **and** Xcode UI testing, run all three checks on the cold clone (`clone` is its VM name). The network flag alone does not inspect blocking alerts or certify Xcode. For UI-only jobs, omit the Python path and network flag.

```bash
scripts/ghostvm_guest_ready.sh \
  --vm "$clone" \
  --python /Library/Frameworks/Python.framework/Versions/3.14/bin/python3.14 \
  --require-python-local-network \
  --require-ghosttools-prompts-clear \
  --require-xcode-ui-testing
```

For Python workflows, add `--require-python 3.13` (or the project's minimum). The check launches the selected interpreter once and polls for its exit status and functional XML/SQLite result. A lost guest-exec reply is not evidence of a broken interpreter; require a zero exit from the combined readiness command. Use `--python /opt/homebrew/bin/python3.14` to select a versioned executable. Verify the actual login-shell command the job uses. See [Guest Python](references/macos-dev-testing-ready.md#guest-python).

For Python Local Network maintenance on an already prepared clone, use the [narrow candidate command](references/headless-automation-gating.md#check-the-intended-launcher-before-snapshot-creation); it skips all four unrelated offline steps. Cold-check a clone with `ghostvm_guest_ready.sh --vm <clone> --python /absolute/guest/interpreter --python-network-only`. For full developer readiness, keep the same `--python` path and substitute `--require-python-local-network` plus the required developer flags. Both modes require an absolute interpreter. The probe checks the selected `Python.app` through Launch Services, not a GhostTools shell. Cold-test a different launcher's own data exchange; do not grant GhostTools for a Python.app job. See [Local Network priming](references/headless-automation-gating.md#prime-the-responsible-python-app).

Require a zero exit from the combined readiness command. Xcode selection, version and developer-mode checks poll for completed guest results too. An unconfirmed transport response is not grounds to change permissions or republish a snapshot.

For an explicitly requested interactive GhostTools-shell browse, use [the separate `--prime-ghosttools-local-network` workflow](references/headless-automation-gating.md#prime-a-ghosttools-shell-job). It neither verifies Python nor creates a snapshot.

Recheck the unlocked console before UI tests after a long build. Read deeper prep details only when needed:

- `references/headless-automation-gating.md`
- `references/macos-dev-testing-ready.md`
- `references/automation-tuning.md`

## Run the safe loop

Use `--keep-running` by default when follow-up guest commands, log inspection, or iterative fixes are likely.

```bash
scripts/ghostvm_safe_test.sh \
  --vm "$clone" \
  --snapshot "$clone_snapshot" \
  --ro /absolute/path/to/host-input \
  --rw /absolute/path/to/host-output \
  --timeout 3600 \
  --keep-running \
  --cmd 'swift test'
```

Choose a stable `--ro` input. If the source tree contains mutable ignored build outputs such as `.build/`, `.artifacts/`, `DerivedData/`, or other files that may change while the guest is copying the share, stage a clean input directory first, for example with `rsync -a --delete --exclude .build/ --exclude .artifacts/ --exclude .git/ <repo>/ <staged-input>/`, then pass that staged directory as `--ro`.

The runner:

1. Confirms the requested name exists on the owned clone before stopping it. A missing name or unreadable inventory leaves a running session alone; [select an existing snapshot](references/troubleshooting.md#snapshot-missing).
2. Reverts the snapshot.
3. Applies temporary automation guards:
   - switches bridged networking to NAT for the run,
   - clears port forwards,
   - clears stale shared-folder settings before the run-specific RO/RW shares are written,
   - disables GhostVM helper auto-port-map, clipboard-sync, and URL auto-open defaults for this VM.
4. Configures RO/RW shared folders and clears stale legacy shared-folder paths.
5. Starts the VM through GhostVMHelper.
6. Waits for Host API socket, host `/health`, successful guest exec, and VirtioFS mounts.
7. Verifies RO is not writable and RW is writable from inside the guest.
8. Launches a detached guest job through a short REST request, copies the RO input into `/Users/Shared/ghostvm-safe-testing/<run-id>/input`, restores owner write bits, and runs the command there.
9. Polls an atomically published `exit_code` artifact instead of keeping a REST request open. After a lost launch acknowledgement, checks `job_started`/completion artifacts without replaying the command. Unconfirmed launch or job deadline stops the VM and restores its guard even with `--keep-running`.
10. Exports logs, `exit_code`, `sw_vers.txt`, `uname.txt`, and optional git patch files to:

```text
<host-output>/ghostvm-runs/<Name>/<run-id>/
```

Snapshots include `config.json`, so the runner always reverts before saving guard state and editing shared folders. On a kept-running VM, stage each revised input under a new filename and check its SHA-256 inside the guest; do not rename a replacement over a mounted filename the guest already opened.

## Continue a kept-running VM

The safe runner prints the Host API socket path and the restore command. For additional commands, use:

```bash
scripts/ghostvm_exec.sh --socket <socket-path> --timeout 600 --argv /bin/zsh -lc '<command>'
```

The command runs in the guest-local copy created at run start:

```text
/Users/Shared/ghostvm-safe-testing/<run-id>/input
```

Host edits made after `ghostvm_safe_test.sh` starts are not automatically reflected in that copy. For iterative source changes, prefer starting a fresh safe-test run after restoring the previous `automation_state.json`. If you intentionally continue in the kept-running VM, refresh the guest workspace from the read-only share before rebuilding, for example:

```bash
scripts/ghostvm_exec.sh --socket <socket-path> --timeout 600 --argv /bin/zsh -lc \
  'rsync -a --delete "/Volumes/My Shared Files/<ro-leaf>/" "/Users/Shared/ghostvm-safe-testing/<run-id>/input/" && /bin/chmod -R u+w "/Users/Shared/ghostvm-safe-testing/<run-id>/input"'
```

Use the actual mount point and `<ro-leaf>` printed by `ghostvm_safe_test.sh`; if the share view appears stale, restore and start a fresh safe-test run instead of trusting the kept VM copy.

For raw Host API details, load `references/remote-exec.md`.

## Finish a multi-round session

When `--keep-running` was used, stop the VM and restore the pre-run GhostVM config/defaults before reporting completion:

```bash
python3 scripts/ghostvm_automation_guard.py restore \
  --state /path/to/host-output/ghostvm-runs/<Name>/<run-id>/automation_state.json \
  --stop-vm
```

If `--keep-running` was not used, `ghostvm_safe_test.sh` restores automatically after stopping the VM.

## Snapshot policy

Never run these unless the user explicitly asked to replace/delete an existing snapshot:

```bash
vmctl snapshot <bundle> delete <snapshot>
scripts/ghostvm_prepare_headless_automation.sh ... --replace-snapshot
```

When a target snapshot exists, pick a new name such as `automation-ready-YYYYMMDD` and tell the user which one was created.

When the user explicitly requests repair of an existing prepared snapshot, follow [Prepared Snapshot Maintenance](references/runtime-compatibility.md#prepared-snapshot-maintenance). Repair and cold-boot a clone, preserve a backup outside active snapshot discovery, and replace only the prepared snapshot directory. Never revert or boot a suspended original to perform the repair.

Explicit whole-VM replacement is a separate scope. When the user authorizes discarding the original current state, saved session, and snapshots without backups, follow [Whole-VM Consolidation](references/guest-os-upgrades.md#whole-vm-consolidation). Inspect newer candidate sessions before reverting, retain no obsolete backups, and report OS/CLI validation separately from unattended UI readiness.

## Upgrade A Guest OS

Read [Guest OS Upgrades](references/guest-os-upgrades.md) before updating prepared snapshots. Use Software Update or a full installer inside a clone; host IPSW installation is a restore, not an in-place upgrade. Keep upgrade orchestration separate from the reverting safe-test loop.

Verify the restarted guest's exact `sw_vers` and usable RAM with `ghostvm_guest_os_check.py --bundle <OwnedClone.GhostVM> --expect-version <version> --expect-build <build>`. Package deployment, cached GhostVM version metadata, and a visible desktop are not upgrade success. Prepare from a new upgraded base, then cold-boot the published snapshot and repeat tool/automation checks.

## Failure handling

Use `references/troubleshooting.md` when these occur:

- Host API socket never appears.
- VM was started with `--headless` and has no Host API.
- GhostTools `/health` fails.
- Shared folders do not mount or expected leaf names differ.
- A GhostVM helper alert blocks automation.

Before starting a VM manually, preflight config prompt blockers:

```bash
python3 scripts/ghostvm_automation_guard.py inspect --bundle /path/to/<Name>.GhostVM
```

## Development checks for this skill repo

```bash
python3 tools/check.py
```
