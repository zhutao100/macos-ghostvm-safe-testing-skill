# Remote exec troubleshooting (`vmctl remote ... exec`)

## Transport Limits

Read [Runtime Compatibility](runtime-compatibility.md#transport-checks) before diagnosing v3 failures: both releases can block on large REST output, and v3 can fail after 30 silent seconds despite a longer command deadline. Use `ghostvm_safe_test.sh` for long jobs; it launches briefly and polls an atomic completion artifact. `/health` is host liveness, not successful guest execution.

## Continue a Safe-Test Session

When the runner succeeds with `--keep-running`, take `socket`, `guest_workspace`, and the restore command from its output. Follow-up exec does not inherit the guest job's working directory or `GHOSTVM_ARTIFACT_DIR`:

```bash
scripts/ghostvm_exec.sh --socket "$socket" --argv /bin/zsh -lc \
  'cd -- "$1" && pwd' _ "$guest_workspace"
```

- Keep the source on the RO share and build in the guest workspace. Copy only requested output from the guest to the RW share.
- Do not rerun the reverting safe-test command to continue a first launch. Prefer a single staged guest script for long dependent steps. If a long follow-up must be detached, give it its own new job directory, have it publish a start marker before work and atomically rename a numeric exit-status file at completion. Poll that job's files with a deadline; the original runner's `exit_code`, a background PID, a partial output file or a transport timeout is not the follow-up's result. Do not resend an uncertain launch.
- Host edits do not update the guest copy. Prefer a fresh safe-test run after restoration. For a new file on a kept-running share, use a new filename and verify its SHA-256 in the guest; replacing a previously opened filename can leave a stale view.
- If the host tree has mutable caches (`.build`, `.artifacts`, `DerivedData`), stage a stable copy outside the tree and exclude them before the safe run.
- A completed job with a nonzero exit can also leave the clone running for inspection. Check the runner's final disposition and the exported `exit_code`, not just the transport response. Run the printed `ghostvm_automation_guard.py restore --state ... --stop-vm` before removing that clone. Without `--keep-running` the runner restores automatically; an unconfirmed launch or job deadline forces cleanup even with `--keep-running`.

To reuse the VM after edits, set `guest_ro` from `ro=` in the exported `stdout.log` and refresh only the printed guest workspace:

```bash
scripts/ghostvm_exec.sh --socket "$socket" --argv /bin/zsh -lc \
  'rsync -a --delete "$1/" "$2/" && /bin/chmod -R u+w "$2"' _ "$guest_ro" "$guest_workspace"
```

## Symptom

- `vmctl remote --name <Name> health` works.
- `vmctl remote --name <Name> apps` works.
- `vmctl remote --name <Name> clipboard get/set` works.
- But **any** `exec` call returns immediately with:

```text
Error: Invalid response from guest (status 500)
```

The same happens with:

- Host API `POST /api/v1/exec`
- Unix socket + curl equivalents

## Root cause (as implemented today)

GhostTools implements `POST /api/v1/exec` by launching a macOS `Process` with:

- `executableURL = file://<command>`
- `arguments = <args>`

This means **`command` must be a valid executable path** in the guest. It is **not** searched in `$PATH`.

So these will fail:

```bash
vmctl remote --name <Name> exec uname -a
vmctl remote --name <Name> exec ls -la
```

Because `uname` / `ls` are not absolute paths.

## Fix patterns

### 1) Use absolute paths

```bash
vmctl remote --name <Name> exec /usr/bin/uname -a
vmctl remote --name <Name> exec /bin/ls -la /
```

### 2) Use `/usr/bin/env` for PATH resolution

```bash
vmctl remote --name <Name> exec /usr/bin/env uname -a
vmctl remote --name <Name> exec /usr/bin/env swift --version
```

### 3) Use a shell for pipelines / compound commands

```bash
vmctl remote --name <Name> exec /bin/zsh -lc 'uname -a'
vmctl remote --name <Name> exec /bin/zsh -lc 'cd /tmp && ls -la'
```

This is the most flexible option and is what the safe runner uses.

## If absolute paths still fail

At that point the failure is not the PATH issue. Common next steps:

### 0) Right after boot: transient `Connection reset by peer`

Immediately after the VM boots (even if `/health` is already OK), `exec` can transiently fail with:

```text
Error: Error Domain=NSPOSIXErrorDomain Code=54 "Connection reset by peer"
```

Doctor, preparation, and safe runs retry a fixed read-only guest probe for up to 120 seconds by default. Cold login and GhostTools startup can exceed 30 seconds. Override the readiness budget with `GHOSTVM_READY_TIMEOUT=<seconds>`; this is separate from the guest job's `--timeout`.

When guest exec works but a native operation stalls or returns only tool discovery, use a [launcher-specific native probe](native-probes.md). Do not increase the transport timeout to diagnose an unobserved permission or app decision.

For a running owned clone:

```bash
python3 scripts/ghostvm_remote_exec.py --socket <socket> --wait-ready 120
```

Each probe is bounded by the remaining deadline, with a maximum 10-second host request. Readiness requires both `exitCode: 0` and the expected probe output; an empty successful response is insufficient. This mode never retries a user-supplied command. Ordinary `ghostvm_remote_exec.py` requests have a 30-second host deadline, adjustable with `--timeout`; expiry does not prove the guest process stopped. Do not replay mutating commands after an uncertain transport result.

Required guest readiness checks (Python, CLT, Xcode/Automation Mode, and the compound prompt scan) use `ghostvm_exec.sh --timeout 120` to send a 120-second guest deadline, with a bounded 135-second host request. Cold Xcode/LaunchServices/System Events queries can exceed 30 seconds. Increasing only the Python wrapper's host deadline cannot change the guest's default 30-second limit. Neither deadline extends the v3 guest transport's fixed idle limit.

These checks require positive tool output as well as success and retain API/timeout diagnostics. The CLI can synthesize an empty zero-status result from a response without command fields; it is not capability evidence. A failed request is an unverified prerequisite, not proof that installed tools are absent.

The safe runner publishes an atomic `job_started` marker before copying input or running the workload. If the short launch request fails, it waits up to 30 seconds (bounded by the job deadline) for that marker or `exit_code`; it never resends the launch. A confirmed job continues to its real completion status. Without either artifact, it stops the VM and restores the guard even with `--keep-running`, rather than leaving an unconfirmed job active.

1. Confirm GhostTools is running as the logged-in user.
   - If auto-login is disabled and no user session is active, GhostTools won’t launch.
2. In the guest, open **Console** and filter for `GhostTools`.
   - Or run:

   ```bash
   log stream --level debug --predicate 'process == "GhostTools"'
   ```

3. Reinstall GhostTools (copy `GhostTools.dmg` again and replace the app).
4. Reboot the guest VM and retry.
