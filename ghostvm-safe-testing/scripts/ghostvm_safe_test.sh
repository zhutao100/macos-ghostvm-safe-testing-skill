#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage:
  ghostvm_safe_test.sh \
    --vm <Name> | --bundle /path/to/<Name>.GhostVM \
    --ro /absolute/host/input \
    --rw /absolute/host/output \
    [--snapshot clean-state] \
    [--timeout <seconds>] \
    [--native-probe ghosttools|terminal] \
    --cmd '<command to run inside guest>' \
    [--keep-running]

Workflow:
  1) confirm the selected snapshot exists on this bundle; only then stop VM (if running)
  2) revert snapshot
  3) apply temporary GhostVM host/config automation guards
  4) configure shared folders (RO + RW) by editing <bundle>/config.json
  5) start VM via GhostVMHelper (background)
  6) wait for Host API socket, host health, and successful guest exec
  7) validate RO is actually read-only and RW is writable
  8) copy RO input into guest-local workspace (/Users/Shared/...)
  9) run your command in that workspace
  10) write logs + optional git patch into RW output directory
  11) stop VM and restore config/defaults unless --keep-running

Outputs:
  <rw>/ghostvm-runs/<Name>/<run-id>/
  Inside --cmd, write selected results to "$GHOSTVM_ARTIFACT_DIR" (that run's artifacts/).

Notes:
  - `vmctl remote exec` requires an absolute executable path. This script uses /bin/zsh -lc ...
  - Long guest jobs run detached and publish an atomic exit_code artifact. Short Host API requests avoid transport idle limits.
  - --timeout bounds the whole guest job. On expiry, the runner stops the VM and restores its guard even with --keep-running.
  - For a native fixture, choose its intended launcher with --native-probe. See native_result.json for the outcome and next action; native_observation.json is live.
    Exit 0 requires a checked native receipt from --cmd via GHOSTVM_NATIVE_RESULT. See references/native-probes.md.
  - Prefer --keep-running when follow-up guest commands or inspection are likely.
  - With --keep-running, finish by running ghostvm_automation_guard.py restore --state <run>/automation_state.json --stop-vm.
USAGE
}

say() { printf '%b\n' "$*" >&2; }

action_required() {
    say ""
    say "ACTION REQUIRED (human)"
    say "$*"
    exit 1
}

VM_NAME=""
BUNDLE_PATH=""
ROOT_DIR="$HOME/VMs"
SNAPSHOT_NAME="clean-state"
RO_PATH=""
RW_PATH=""
CMD_STR=""
NATIVE_PROBE=""
KEEP_RUNNING=0
CMD_TIMEOUT="${GHOSTVM_CMD_TIMEOUT:-3600}"
STARTED_BY_RUNNER=0
START_PID=""
AUTOMATION_STATE=""
AUTOMATION_STATE_RESTORED=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --vm)
            VM_NAME="$2"
            shift 2
            ;;
        --bundle)
            BUNDLE_PATH="$2"
            shift 2
            ;;
        --root)
            ROOT_DIR="$2"
            shift 2
            ;;
        --snapshot)
            SNAPSHOT_NAME="$2"
            shift 2
            ;;
        --ro)
            RO_PATH="$2"
            shift 2
            ;;
        --rw)
            RW_PATH="$2"
            shift 2
            ;;
        --cmd)
            CMD_STR="$2"
            shift 2
            ;;
        --native-probe)
            case "${2:-}" in
                ghosttools | terminal) NATIVE_PROBE="$2" ;;
                *) action_required "--native-probe requires ghosttools or terminal" ;;
            esac
            shift 2
            ;;
        --timeout | --cmd-timeout)
            CMD_TIMEOUT="$2"
            shift 2
            ;;
        --keep-running)
            KEEP_RUNNING=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            action_required "Unknown argument: $1 (use --help)"
            ;;
    esac
done

[[ -n "$RO_PATH" ]] || action_required "Missing --ro /absolute/host/input"
[[ -n "$RW_PATH" ]] || action_required "Missing --rw /absolute/host/output"
[[ -n "$CMD_STR" ]] || action_required "Missing --cmd '<command>'"

if ! [[ "$CMD_TIMEOUT" =~ ^[0-9]+$ ]] || [[ "$((10#$CMD_TIMEOUT))" -le 0 ]]; then
    action_required "--timeout must be a positive integer (seconds)"
fi
CMD_TIMEOUT="$((10#$CMD_TIMEOUT))"

if [[ -z "$BUNDLE_PATH" ]]; then
    [[ -n "$VM_NAME" ]] || action_required "Missing --vm <Name> (or pass --bundle)"
    ROOT_DIR="$(
        python3 - "$ROOT_DIR" <<'PY'
import os
import sys

print(os.path.abspath(os.path.expanduser(sys.argv[1])))
PY
    )"
    BUNDLE_PATH="$ROOT_DIR/$VM_NAME.GhostVM"
fi

BUNDLE_PATH="$(
    python3 - "$BUNDLE_PATH" <<'PY'
import os
import sys

print(os.path.abspath(os.path.expanduser(sys.argv[1])))
PY
)"

VM_NAME="${VM_NAME:-$(basename "$BUNDLE_PATH" .GhostVM)}"

if ! command -v vmctl >/dev/null 2>&1; then
    action_required "vmctl not found on PATH. Install the wrapper:\n  ghostvm-safe-testing/scripts/install_vmctl_wrapper.sh --ghostvm-app /Applications/GhostVM.app"
fi

VMCTL_PATH="$(command -v vmctl)"
if [[ -L "$VMCTL_PATH" ]]; then
    action_required "vmctl is a symlink ($VMCTL_PATH). Reinstall using the wrapper installer:\n  ghostvm-safe-testing/scripts/install_vmctl_wrapper.sh --ghostvm-app /Applications/GhostVM.app"
fi

if [[ ! -d "$BUNDLE_PATH" ]]; then
    action_required "VM bundle not found: $BUNDLE_PATH"
fi

# shellcheck source=ghostvm-safe-testing/scripts/ghostvm_snapshots.sh
source "$(dirname "$0")/ghostvm_snapshots.sh"
require_revert_snapshot "$BUNDLE_PATH" "$SNAPSHOT_NAME" --snapshot

# Normalize RO/RW.
RO_ABS="$(
    python3 - "$RO_PATH" <<'PY'
import os
import sys

p = os.path.abspath(os.path.expanduser(sys.argv[1]))
print(p)
PY
)"
RW_ABS="$(
    python3 - "$RW_PATH" <<'PY'
import os
import sys

p = os.path.abspath(os.path.expanduser(sys.argv[1]))
print(p)
PY
)"

if [[ ! -d "$RO_ABS" ]]; then
    action_required "--ro is not a directory: $RO_ABS"
fi

mkdir -p "$RW_ABS" 2>/dev/null || true
if [[ ! -d "$RW_ABS" ]]; then
    action_required "--rw is not a directory and could not be created: $RW_ABS"
fi

RO_NAME="$(basename "$RO_ABS")"
RW_NAME="$(basename "$RW_ABS")"
if [[ "$RO_NAME" == "$RW_NAME" ]]; then
    action_required "--ro and --rw must have different leaf directory names (GhostVM uses the leaf name as the share name).\nExample:\n  --ro ~/src/my-repo\n  --rw ~/.ghostvm-artifacts"
fi

RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$-$RANDOM"
HOST_RUN_DIR="$RW_ABS/ghostvm-runs/$VM_NAME/$RUN_ID"
GUEST_WORK_BASE="/Users/Shared/ghostvm-safe-testing/$RUN_ID"
mkdir -p "$HOST_RUN_DIR"
printf '%s' "$CMD_STR" >"$HOST_RUN_DIR/cmd.txt"
if [[ -n "$NATIVE_PROBE" ]]; then
    NATIVE_HELPER="$(dirname "$0")/guest_native_probe.py"
    cp "$NATIVE_HELPER" "$(dirname "$0")/guest_console.js" "$HOST_RUN_DIR/"
    say "[runner] native launcher=$NATIVE_PROBE; evidence=$HOST_RUN_DIR/native_result.json"
fi
AUTOMATION_STATE="$HOST_RUN_DIR/automation_state.json"
GUARD_PY="$(dirname "$0")/ghostvm_automation_guard.py"
[[ -f "$GUARD_PY" ]] || action_required "Automation guard helper not found: $GUARD_PY"

say "[runner] vm=$VM_NAME"
say "[runner] bundle=$BUNDLE_PATH"
say "[runner] snapshot=$SNAPSHOT_NAME"
say "[runner] ro=$RO_ABS (guest leaf: $RO_NAME)"
say "[runner] rw=$RW_ABS (guest leaf: $RW_NAME)"
say "[runner] run=$HOST_RUN_DIR"
say "[runner] timeout=${CMD_TIMEOUT}s"

restore_automation_state() {
    if [[ -n "${AUTOMATION_STATE:-}" && -f "$AUTOMATION_STATE" && $AUTOMATION_STATE_RESTORED -ne 1 ]]; then
        say "[runner] restoring GhostVM config/defaults"
        if python3 "$GUARD_PY" restore --state "$AUTOMATION_STATE" >/dev/null 2>&1; then
            AUTOMATION_STATE_RESTORED=1
            return 0
        fi
        AUTOMATION_STATE_RESTORED=0
        say "[runner] error: failed to restore automation state from $AUTOMATION_STATE"
        return 1
    fi
    return 0
}

print_restore_command() {
    say "[runner] automation state remains active: $AUTOMATION_STATE"
    say "[runner] finish/restore command:"
    printf '  python3 %q restore --state %q --stop-vm\n' "$GUARD_PY" "$AUTOMATION_STATE" >&2
}

cleanup() {
    local status=$?
    if [[ $KEEP_RUNNING -eq 1 && $STARTED_BY_RUNNER -eq 1 ]]; then
        if [[ -n "${AUTOMATION_STATE:-}" && -f "$AUTOMATION_STATE" && $AUTOMATION_STATE_RESTORED -ne 1 ]]; then
            say "[runner] --keep-running set; leaving VM/config state for inspection after failure"
            print_restore_command
        fi
    else
        if [[ $STARTED_BY_RUNNER -eq 1 ]]; then
            say "[runner] cleanup: stopping VM"
            vmctl stop "$BUNDLE_PATH" >/dev/null 2>&1 || true
            if [[ -n "$START_PID" ]]; then
                wait "$START_PID" >/dev/null 2>&1 || true
            fi
        fi
        if ! restore_automation_state; then
            [[ $status -eq 0 ]] && status=1
        fi
    fi
    exit "$status"
}
trap cleanup EXIT

# Stop VM if running (even if the Host API socket is missing).
PID_FILE="$BUNDLE_PATH/vmctl.pid"
vm_pid_alive() {
    [[ -f "$PID_FILE" ]] || return 1
    local pid
    pid="$(tr -d '[:space:]' <"$PID_FILE" | sed 's/^embedded://')"
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    /bin/kill -0 "$pid" 2>/dev/null
}

if vmctl socket "$BUNDLE_PATH" >/dev/null 2>&1 || vm_pid_alive; then
    say "[runner] stopping running VM"
    vmctl stop "$BUNDLE_PATH" >/dev/null 2>&1 || true
    deadline=$((SECONDS + 180))
    while [[ $SECONDS -lt $deadline ]]; do
        if ! vmctl socket "$BUNDLE_PATH" >/dev/null 2>&1 && ! vm_pid_alive; then
            break
        fi
        sleep 1
    done
    if vmctl socket "$BUNDLE_PATH" >/dev/null 2>&1 || vm_pid_alive; then
        action_required "Timed out waiting for VM to stop. Stop it in GhostVM GUI and retry."
    fi
fi

# Revert snapshot.
say "[runner] reverting snapshot"
if ! vmctl snapshot "$BUNDLE_PATH" revert "$SNAPSHOT_NAME" >/dev/null; then
    action_required "Snapshot '$SNAPSHOT_NAME' passed preflight, but its revert failed on the stopped clone."
fi

say "[runner] applying temporary automation guards"
if ! python3 "$GUARD_PY" apply \
    --bundle "$BUNDLE_PATH" \
    --state "$AUTOMATION_STATE" \
    --force-nat \
    --disable-port-forwards \
    --clear-shared-folders \
    --configure-helper-defaults >/dev/null; then
    action_required "Failed to apply GhostVM automation guards. See config.json and $AUTOMATION_STATE."
fi

# Configure shared folders (edits config.json).
# Note: snapshots include config.json, so configure shares AFTER revert and AFTER
# guard state is saved; restore then returns the VM to the pre-run config.
say "[runner] configuring shared folders"
python3 "$(dirname "$0")/ghostvm_configure_shares.py" \
    --bundle "$BUNDLE_PATH" \
    --ro "$RO_ABS" \
    --rw "$RW_ABS" >/dev/null

# Start VM via helper in background so we can keep running commands.
START_LOG="$HOST_RUN_DIR/vmctl_start.log"
say "[runner] starting VM via GhostVMHelper (background)"
vmctl start "$BUNDLE_PATH" >"$START_LOG" 2>&1 &
START_PID=$!
STARTED_BY_RUNNER=1

# Wait for socket.
sock_path=""
deadline=$((SECONDS + 240))
while [[ $SECONDS -lt $deadline ]]; do
    if sock_path="$(vmctl socket "$BUNDLE_PATH" 2>/dev/null)"; then
        break
    fi
    sock_path=""
    if ! /bin/kill -0 "$START_PID" 2>/dev/null; then
        # vmctl start exited early (usually helper discovery / launch failure)
        break
    fi
    sleep 1
done

if [[ -z "$sock_path" ]]; then
    say "[runner] start logs (first 200 lines):"
    sed -n '1,200p' "$START_LOG" >&2 || true
    action_required "Timed out waiting for Host API socket. See $START_LOG and references/troubleshooting.md"
fi

say "[runner] socket=$sock_path"

# Host liveness only; the successful guest exec below is the agent readiness gate.
say "[runner] waiting for host /health"
health_ok=0
last_health_err=""
deadline=$((SECONDS + 240))
while [[ $SECONDS -lt $deadline ]]; do
    if vmctl remote --socket "$sock_path" health >/dev/null 2>&1; then
        health_ok=1
        break
    fi
    last_health_err="$(vmctl remote --socket "$sock_path" health 2>&1 || true)"
    sleep 2
done
if [[ $health_ok -ne 1 ]]; then
    action_required "Host /health failed after waiting for the helper. Check GhostVMHelper and its socket. Last error:\n$last_health_err\nSee references/troubleshooting.md"
fi

# Validate remote exec is ready (can transiently fail right after /health).
REMOTE_EXEC_PY="$(dirname "$0")/ghostvm_remote_exec.py"
say "[runner] waiting for guest exec to be ready"
if ! python3 "$REMOTE_EXEC_PY" --socket "$sock_path" --wait-ready "${GHOSTVM_READY_TIMEOUT:-120}"; then
    action_required "Guest exec is not responding yet (even though host /health is OK). Wait for login and GhostTools initialization, then retry.\nSee: references/remote-exec.md"
fi

# Discover the AppleVirtIOFS mountpoint that hosts shared folders, and wait for
# the expected share directories to appear (guest auto-mount can lag /health).
say "[runner] waiting for shared folders to mount"

MOUNT_LINE=""
SHARE_ROOT=""
GUEST_RO=""
GUEST_RW=""

deadline=$((SECONDS + 120))
while [[ $SECONDS -lt $deadline ]]; do
    MOUNT_LINE="$(
        python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/sbin/mount | /usr/bin/grep -m 1 AppleVirtIOFS" 2>/dev/null || true
    )"
    MOUNT_LINE="${MOUNT_LINE%$'\n'}"
    MOUNT_LINE="${MOUNT_LINE%$'\r'}"

    if [[ -z "$MOUNT_LINE" ]]; then
        sleep 1
        continue
    fi

    SHARE_ROOT="${MOUNT_LINE#* on }"
    SHARE_ROOT="${SHARE_ROOT%% (*}"
    if [[ -z "$SHARE_ROOT" || "$SHARE_ROOT" == "$MOUNT_LINE" ]]; then
        sleep 1
        continue
    fi

    GUEST_RO="$SHARE_ROOT/$RO_NAME"
    GUEST_RW="$SHARE_ROOT/$RW_NAME"
    if python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "[ -d \"$GUEST_RO\" ] && [ -d \"$GUEST_RW\" ]" >/dev/null 2>&1; then
        break
    fi

    sleep 1
done

if [[ -z "$MOUNT_LINE" ]]; then
    say "[runner] guest mount output:" >&2
    python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/sbin/mount" >&2 || true
    say "[runner] /Volumes listing:" >&2
    python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/bin/ls -la /Volumes" || true
    action_required "Could not find the shared-folder mountpoint (AppleVirtIOFS) in the guest.\nFix: ensure shared folders are enabled and the guest auto-mounts the VirtioFS share."
fi

if [[ -z "$SHARE_ROOT" || "$SHARE_ROOT" == "$MOUNT_LINE" ]]; then
    action_required "Failed to parse AppleVirtIOFS mountpoint from guest mount output:\n$MOUNT_LINE"
fi

say "[runner] share_root=$SHARE_ROOT"
say "[runner] guest_ro=$GUEST_RO"
say "[runner] guest_rw=$GUEST_RW"

if ! python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "[ -d \"$GUEST_RO\" ] && [ -d \"$GUEST_RW\" ]" >/dev/null 2>&1; then
    say "[runner] share_root listing:" >&2
    python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/bin/ls -la \"$SHARE_ROOT\"" || true
    say "[runner] /Volumes listing:" >&2
    python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/bin/ls -la /Volumes" || true
    action_required "Expected shared folders not found under:\n  $GUEST_RO\n  $GUEST_RW\nFix: ensure --ro/--rw leaf names are unique and the VM is restarted after config changes."
fi

# Validate RO is actually read-only. Some macOS guest/Host API combinations can
# transiently report a mismatched process status immediately after VirtioFS
# mount, so parse the touch exit code explicitly and retry before failing.
ro_check_ok=0
ro_check_output=""
for attempt in 1 2 3; do
    set +e
    ro_check_output="$(
        python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "
          set +e
          ro_check_file=\"$GUEST_RO/.ghostvm_ro_test\"
          /usr/bin/touch \"\$ro_check_file\" >/dev/null 2>&1
          touch_exit=\$?
          /bin/rm -f \"\$ro_check_file\" >/dev/null 2>&1
          /bin/echo \"touch_exit=\$touch_exit\"
          /usr/bin/test \"\$touch_exit\" -ne 0
        " 2>&1
    )"
    ro_check_status=$?
    set -e

    if [[ "$ro_check_status" -eq 0 ]]; then
        ro_check_ok=1
        break
    fi

    if [[ "$ro_check_output" =~ touch_exit=([0-9]+) ]] && [[ "${BASH_REMATCH[1]}" -ne 0 ]]; then
        ro_check_ok=1
        break
    fi

    sleep "$attempt"
done

if [[ "$ro_check_ok" -ne 1 ]]; then
    say "[runner] RO validation output: ${ro_check_output:-<empty>}" >&2
    say "[runner] guest RO listing:" >&2
    python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/ls -lde "$GUEST_RO" >&2 || true
    action_required "RO share appears writable from the guest. Refusing to continue.\nFix: ensure sharedFolders entry for --ro has readOnly=true in config.json (scripts configure this automatically). For disposable staged inputs, also consider removing host write bits before running the VM loop."
fi

# Validate RW is writable. The VirtioFS mount can briefly appear before write
# permissions are usable, especially immediately after snapshot revert.
rw_check_ok=0
rw_check_output=""
for attempt in 1 2 3; do
    set +e
    rw_check_output="$(
        python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/usr/bin/touch \"$GUEST_RW/.ghostvm_rw_test\" && /bin/rm -f \"$GUEST_RW/.ghostvm_rw_test\"" 2>&1
    )"
    rw_check_status=$?
    set -e

    if [[ "$rw_check_status" -eq 0 ]]; then
        rw_check_ok=1
        break
    fi

    sleep "$attempt"
done

if [[ "$rw_check_ok" -ne 1 ]]; then
    say "[runner] RW validation output: ${rw_check_output:-<empty>}" >&2
    action_required "RW share is not writable from the guest. Ensure --rw points to a writable host directory."
fi

# Write the guest run script into the RW share (so quoting is easy and the guest can read it).
GUEST_RUN_SCRIPT_HOST="$HOST_RUN_DIR/guest_run.sh"
cat >"$GUEST_RUN_SCRIPT_HOST" <<GUESTSH
#!/bin/zsh
set -euo pipefail

RUN_DIR="\$(cd -- "\$(dirname -- "\$0")" && pwd)"
trap 'job_exit=\$?; print "\$job_exit" >"\$RUN_DIR/exit_code.tmp"; /bin/mv -f "\$RUN_DIR/exit_code.tmp" "\$RUN_DIR/exit_code"' EXIT
MOUNT_LINE="\$(/sbin/mount | /usr/bin/grep -m 1 AppleVirtIOFS || true)"
if [[ -z "\$MOUNT_LINE" ]]; then
  print "[guest] error: AppleVirtIOFS mount not found" >&2
  /sbin/mount >&2 || true
  exit 1
fi
SHARE_ROOT="\${MOUNT_LINE#* on }"
SHARE_ROOT="\${SHARE_ROOT%% \\(*}"
RO_VOL="\$SHARE_ROOT/$RO_NAME"
RW_VOL="\$SHARE_ROOT/$RW_NAME"
WORK_BASE="$GUEST_WORK_BASE"
INPUT_DIR="\$WORK_BASE/input"
CMD_FILE="\$RUN_DIR/cmd.txt"
CMD="\$(/bin/cat "\$CMD_FILE")"

mkdir -p "\$WORK_BASE"
mkdir -p "\$RUN_DIR"
print "\$\$" >"\$RUN_DIR/job_started.tmp"
/bin/mv -f "\$RUN_DIR/job_started.tmp" "\$RUN_DIR/job_started"

exec >"\$RUN_DIR/stdout.log" 2>"\$RUN_DIR/stderr.log"

print "[guest] ro=\$RO_VOL"
print "[guest] rw=\$RW_VOL"
print "[guest] work=\$WORK_BASE"
print "[guest] cmd=\$CMD"

# Copy RO input into guest-local workspace.
/bin/rm -rf "\$INPUT_DIR"
/usr/bin/ditto "\$RO_VOL" "\$INPUT_DIR"
# A staged input may intentionally have write bits removed. The guest-local
# copy is disposable and must remain writable for builds and test artifacts.
/bin/chmod -R u+w "\$INPUT_DIR"

cd "\$INPUT_DIR"

# Capture basic context.
/usr/bin/uname -a >"\$RUN_DIR/uname.txt" 2>&1 || true
/usr/bin/sw_vers >"\$RUN_DIR/sw_vers.txt" 2>&1 || true

# Run user command.
export GHOSTVM_ARTIFACT_DIR="\$RUN_DIR/artifacts"
mkdir -p "\$GHOSTVM_ARTIFACT_DIR"
set +e
if [[ -n "$NATIVE_PROBE" ]]; then
    /bin/cp "\$RUN_DIR/guest_native_probe.py" "\$RUN_DIR/guest_console.js" "\$WORK_BASE/" &&
        python3 "\$WORK_BASE/guest_native_probe.py" run "$NATIVE_PROBE" "\$CMD_FILE"
else
    /bin/zsh -lc "\$CMD"
fi
EXIT_CODE=\$?
set -e

# If git repo, export patch.
if [[ -z "$NATIVE_PROBE" && -d .git ]]; then
  /usr/bin/git status --porcelain=v1 >"\$RUN_DIR/git.status" 2>&1 || true
  /usr/bin/git diff --no-color >"\$RUN_DIR/git.diff" 2>&1 || true
  /usr/bin/git rev-parse HEAD >"\$RUN_DIR/git.head" 2>&1 || true
fi

exit \$EXIT_CODE
GUESTSH
chmod +x "$GUEST_RUN_SCRIPT_HOST"

say "[runner] running guest script"
GUEST_RUN_SCRIPT_GUEST="$GUEST_RW/ghostvm-runs/$VM_NAME/$RUN_ID/guest_run.sh"

# Ensure it is executable in the guest even if host-side permissions didn't propagate.
python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/chmod +x "$GUEST_RUN_SCRIPT_GUEST" >/dev/null 2>&1 || true

# Keep the REST request short; v3's guest connection has a fixed idle timeout.
EXEC_SH="$(dirname "$0")/ghostvm_exec.sh"
deadline=$((SECONDS + CMD_TIMEOUT))
finish_native() {
    if [[ -n "$NATIVE_PROBE" ]]; then
        # Run the installed host helper, never Python from the guest-writable share.
        python3 "$NATIVE_HELPER" finish "$HOST_RUN_DIR" "$NATIVE_PROBE" "$1"
    fi
}
# shellcheck disable=SC2016
if "$EXEC_SH" --socket "$sock_path" --timeout 10 --argv /bin/sh -c \
    '/usr/bin/nohup /bin/zsh "$1" >"$2" 2>&1 </dev/null &' _ \
    "$GUEST_RUN_SCRIPT_GUEST" "$GUEST_RW/ghostvm-runs/$VM_NAME/$RUN_ID/launch.log"; then
    :
else
    rc=$?
    say "[runner] launch acknowledgement failed (exit=$rc); checking job artifacts without relaunching"
    launch_deadline=$((SECONDS + 30))
    [[ $launch_deadline -le $deadline ]] || launch_deadline=$deadline
    while [[ ! -f "$HOST_RUN_DIR/job_started" && ! -f "$HOST_RUN_DIR/exit_code" ]]; do
        if [[ $SECONDS -ge $launch_deadline ]]; then
            KEEP_RUNNING=0
            if [[ $SECONDS -ge $deadline ]]; then
                say "[runner] guest job deadline expired; stopping VM"
                finish_native deadline
                exit 124
            fi
            say "[runner] no guest start/completion artifact; stopping VM after uncertain launch"
            finish_native launch_uncertain
            exit "$rc"
        fi
        sleep 1
    done
fi

while [[ ! -f "$HOST_RUN_DIR/exit_code" ]]; do
    if [[ $SECONDS -ge $deadline ]]; then
        say "[runner] guest job exceeded ${CMD_TIMEOUT}s; stopping VM"
        KEEP_RUNNING=0
        finish_native deadline
        exit 124
    fi
    sleep 1
done
rc="$(<"$HOST_RUN_DIR/exit_code")"
if ! [[ "$rc" =~ ^[0-9]{1,3}$ ]] || [[ "$((10#$rc))" -gt 255 ]]; then
    say "[runner] invalid guest exit_code artifact: $rc"
    KEEP_RUNNING=0
    finish_native launch_uncertain
    exit 2
fi
rc="$((10#$rc))"
if [[ -n "$NATIVE_PROBE" ]]; then
    if [[ $rc -gt 1 ]]; then
        KEEP_RUNNING=0
        finish_native launch_uncertain
    else
        native_disposition=failed
        [[ $rc -ne 0 ]] || native_disposition=passed
        if ! finish_native "$native_disposition"; then
            KEEP_RUNNING=0
            exit 125
        fi
    fi
fi
if [[ $rc -ne 0 ]]; then
    say "[runner] guest command failed (exit=$rc; see logs in $HOST_RUN_DIR)"
    exit "$rc"
fi

say "[runner] guest command OK"

if [[ $KEEP_RUNNING -eq 1 ]]; then
    STARTED_BY_RUNNER=0
    trap - EXIT
    say "[runner] --keep-running set; leaving VM running"
    say "[runner] guest workspace=$GUEST_WORK_BASE/input"
    print_restore_command
    exit 0
fi

say "[runner] stopping VM"
vmctl stop "$BUNDLE_PATH" >/dev/null 2>&1 || true
wait "$START_PID" >/dev/null 2>&1 || true
restore_automation_state

STARTED_BY_RUNNER=0
trap - EXIT

say "[runner] done"
