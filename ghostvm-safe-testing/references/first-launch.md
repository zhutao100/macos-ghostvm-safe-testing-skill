# First Launch in a Disposable Guest

Use this workflow when the question is *which build ran*, *what it changed*, or *whether exported assets work without it*. Do not open the target app on the host. Use an owned clone of the selected snapshot; record the guest OS/build and whether the measured profile was absent, empty or populated. A prepared guest can have tools and credentials without ever having opened the GUI.

## Pin the Input Before Opening It

On the host, put the helper and a read-only fingerprint of the intended app in the runner's RO input. Set `member` to the bundle-relative helper executable or payload that implements the behavior being tested; repeat `--member` for additional files, or omit it to hash only the main executable.

```bash
cp scripts/guest_app_evidence.py "$input/"
python3 scripts/guest_app_evidence.py identity "$host_app" --member "$member" > "$input/expected-app.json"
```

In the guest workload, compare the **actual installed path** before opening it. The JSON records the bundle identifier, version/build when present, and SHA-256 of the selected files. `--expect` checks the same members and exits nonzero on a mismatch or missing file. This is a build comparison, not verification of the whole bundle or its signer.

```bash
set -eu
python3 ./guest_app_evidence.py identity "$app" --expect expected-app.json > "$GHOSTVM_ARTIFACT_DIR/pre-open.json"
```

Stop on mismatch. The snapshot's contents need not match its name, its source VM's suspended disk, or another OS guest. To run the intended build, stage it with `ditto -c -k --keepParent "$host_app" "$input/pinned-app.zip"` and unpack with `ditto -x -k` **inside the clone**. Use a guest-local destination, not a mounted app; verify its expected signature and repeat the identity check at the path you will actually launch. For a helper, distinguish the bundled path from the command found on `PATH`; inspect the running parent, child and executable path without exporting full argv or environment.

## Measure Against One Baseline

The helper does not start or stop apps. In the same guest script, verify the app is not running and establish first-use state before taking the baseline. Set `profile` to the specific directory at issue; an initially missing directory is valid. Keep logs and baseline state outside it. `baseline` creates a mode-0600 file in guest-local temporary storage and prints only its filename.

Keep the observer out of the measured profile. Even a companion CLI's `--version` can create dispatch aliases and locks before printing. Prefer the on-disk package identity; if the executable must report its version, use a disposable profile **before** taking the baseline. An app parked at a first-open confirmation is a useful negative control: a zero delta there is not a completed first launch.

```bash
baseline=$(python3 ./guest_app_evidence.py baseline "$profile")
trap 'rm -f -- "$baseline"' EXIT
/usr/bin/open -a "$app"
for sample in 1 2 3; do
  sleep 5
  python3 ./guest_app_evidence.py diff "$baseline" > "$GHOSTVM_ARTIFACT_DIR/sample-$sample.json"
done
```

The intervals are examples, **not readiness criteria**. Observe an application-specific milestone and take another sample after background setup settles. Quit normally, wait with a deadline for the observed app and relevant helpers to exit, then take the final diff and repeat `identity --expect`. Do not label a timeout “after quit”. An updater can replace the bundle during this cycle; keep the pre-open identity with the results and do not silently use the replacement for later probes. Freeze the needed assets before starting another client or installer that might rewrite the same profile.

`diff` returns counts of created, changed and removed entries relative to the **original** baseline. Use `diff "$baseline" --paths` for sorted relative path lists; review names guest-locally before exporting them. The comparison includes entry type/mode, regular-file bytes and symlink targets without following links. `.` represents the root directory. Samples are not an atomic filesystem trace: they miss transient writes between scans, mtime-only changes, xattrs and all writes outside the chosen root. Revert the clone and repeat if an incomplete scan or early launch invalidates the baseline.

## Qualify a Native Helper From the Intended Launcher

A shell started by GhostTools and a command started by Terminal can produce different macOS Automation decisions. Use the runner's [native probe](native-probes.md) rather than writing a second `.command`, polling by hand or retrying on timeout. A working stdio handshake does not establish a working Apple Event. If the service declines a call after OS consent, compare the same read through the supported client before attributing the failure to configuration or timeout.

Separate app listing, target-app approval, Accessibility/Screen Recording and a real window read. A deliberate cancellation that returns a denial verifies the approval channel, not screen access. If a privacy settings sheet requires a person, record that boundary rather than counting it as a passed read.

## Export Only What You Can Verify

- `GHOSTVM_ARTIFACT_DIR` is a fresh RW subdirectory for the runner's `--cmd`, not a variable to assume in a later remote shell. The runner already exports stdout, stderr and sometimes a Git patch; do not print profile contents, credentials or full process environments. Use a small staged input rather than a home directory or working checkout.
- Assemble only explicitly selected distribution files in guest-local staging. Preserve bundle structure, executable modes and relative symlinks; inspect absolute or escaping links instead of dereferencing them. Exclude user data, receipts, databases, locks and private baselines. Complete the archive locally, copy it to the RW share and compare its SHA-256 on both sides before cleanup.
- Reinstall from the exported bytes in a fresh disposable profile or clone. Separate “copied”, “discovered”, “started” and “completed a representative operation”. A listed tool is not evidence of permission or a successful call; name the exact dependency or timeout observed without inferring its cause. Repeat an installer if it promises to preserve existing configuration or disabled selections.
- For long jobs and `--keep-running` follow-ups, use the runner's [completion and restore protocol](remote-exec.md#continue-a-safe-test-session). A lost acknowledgement is not a reason to launch twice. Restore the guard before deleting only the stopped clone created for this task; leave the source's power state and snapshots untouched.
