---
name: ghostvm-safe-testing
description: Run macOS tests in disposable GhostVM guests with vmctl, read-only inputs, and artifact export. Use for GhostTools, Xcode/XCTest, Python, GUI automation, first-launch measurements, and diagnosing native calls or consent prompts that differ between Terminal and the guest agent.
license: MIT
metadata:
  author: ghostvm-safe-testing-skill
  version: "0.10.0"
  compatibility: Apple Silicon macOS host with GhostVM, a vmctl wrapper, Python 3, and a prepared guest running GhostTools.
---

# GhostVM Safe Testing

Run the examples from this skill directory. Run tests in an owned disposable VM, never on the host or a user's original VM.

## Select and Clone

```bash
scripts/ghostvm_vms.py              # compact target list
scripts/ghostvm_vms.py "$target"    # one target's bundle_path, snapshot, and capabilities
```

- Match the OS and workload. Prefer `xcode_ui: passed` for XCTest. For Python Local Network, match the exact interpreter and launcher; use only `passed_cold` for unattended runs. An app grant does not cover the GhostTools shell.
- If inventory is absent, use `vmctl list` and `vmctl snapshot "$source_bundle" list`. If `vmctl` is missing, run `scripts/install_vmctl_wrapper.sh`. For a nondefault `ghostvm_app`, [pin that release](references/runtime-compatibility.md#select-a-release) first.
- Set `source_bundle` and `snapshot` from the selected target. The helper preflights the snapshot without booting the source and keeps the same snapshot name on the clone:

```bash
clone=$(scripts/ghostvm_clone_snapshot.sh "$source_bundle" "$snapshot")
```

Leave the source stopped or suspended while the clone runs. Replace or delete an existing source snapshot only on explicit request.

## Run

```bash
scripts/ghostvm_safe_test.sh --bundle "$clone" --snapshot "$snapshot" \
  --ro "$input" --rw "$artifacts" --cmd 'swift test'
```

Use a stable input directory and a separate artifact directory. The runner reverts the clone, applies temporary guards, copies the RO input into guest-local storage, and exports logs and exit status to `$artifacts/ghostvm-runs/`. Inside `--cmd`, write selected results to `"$GHOSTVM_ARTIFACT_DIR"` (the run's `artifacts/` directory); do not assume a guest mount path.

- Add `--keep-running` for follow-up commands. Use the printed socket, guest workspace, and restore command. [Continue and finish a session](references/remote-exec.md#continue-a-safe-test-session).
- For a launcher-sensitive native call, add `--native-probe terminal` or `--native-probe ghosttools`. Use the [ready-to-run fixture and receipt contract](references/native-probes.md); read `native_result.json`, not just the command exit or the presence of a dialog.
- To check readiness before a workload, start with `--keep-running --cmd ':'`, then run `scripts/ghostvm_guest_ready.sh --bundle "$clone"`. It checks CLT and functional Python. For XCTest, add `--xcode-ui-testing` and verify real UI interaction.
- Use normal helper starts, not `vmctl start --headless`. Host `/health` is not guest readiness; require a completed guest result.

## Load Only When Needed

| Task | Reference |
|---|---|
| Verify an app build, measure first-launch profile changes, or export reusable assets | [First-launch evidence](references/first-launch.md) |
| Provision a guest or verify a specific toolchain | [Developer Readiness](references/macos-dev-testing-ready.md) |
| Prepare a snapshot, run UI automation, or verify a network launcher | [Automation Gating](references/headless-automation-gating.md) |
| Tune a disposable guest or inspect temporary host guards | [Automation Tuning](references/automation-tuning.md) |
| Mix runtime releases or repair an explicitly named snapshot | [Runtime Compatibility](references/runtime-compatibility.md) |
| Upgrade macOS in place or replace an explicitly named whole VM | [Guest OS Upgrades](references/guest-os-upgrades.md) |
| Diagnose boot, mounting, or guest exec failures | [Troubleshooting](references/troubleshooting.md) |
