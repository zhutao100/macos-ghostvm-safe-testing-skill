#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage:
  ghostvm_guest_ready.sh --vm <Name> [--bundle /path/to/<Name>.GhostVM] [--root ~/VMs] [--require-rosetta] [--require-ghosttools-prompts-clear] [--require-xcode-ui-testing] [--require-python <major.minor>] [--python <guest-executable>] [--require-python-local-network]
  ghostvm_guest_ready.sh --vm <Name> --python-network-only --python </absolute/guest/python> [--require-python <major.minor>]

Checks (inside the guest, via Host API):
  - Host helper /health followed by successful guest commands
  - Normal developer readiness requires Xcode Command Line Tools (xcode-select -p).
    For a Python snapshot, --python-network-only checks only the selected Python.app
    echo and an unlocked, alert-free console. No CLT, Xcode, Rosetta or default-browser requirement.
  - (optional) selected Python version and functional native stdlib imports
    when --require-python is set; a stdlib-only check may use python3 in the guest login PATH
  - (opt-in) selected framework Python.app's guest-local multicast echo via Launch Services;
    both Local Network modes require --python /absolute/guest/interpreter before VM contact;
    can surface its Local Network prompt; never answers it or tests GhostTools' own grant
  - (optional) Rosetta present (pkgutil receipt) when --require-rosetta is set
  - (optional) GhostTools guest setup window prerequisites when
    --require-ghosttools-prompts-clear is set, including an unlocked console session
  - (optional) Xcode UI testing readiness when --require-xcode-ui-testing is set:
    xcodebuild usable, Automation Mode does not require user authentication,
    and DevToolsSecurity is enabled.

Exit codes:
  0  guest is "dev-ready" for common CLI workflows (CLT present; rosetta optional unless required)
  1  ACTION REQUIRED (human)

Notes:
  - This script assumes the VM is already running in non-headless mode (Host API socket exists).
  - For full provisioning guidance, see: references/macos-dev-testing-ready.md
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
REQUIRE_ROSETTA=0
REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR=0
REQUIRE_XCODE_UI_TESTING=0
REQUIRE_PYTHON=""
REQUIRE_PYTHON_LOCAL_NETWORK=0
PYTHON_NETWORK_ONLY=0
GUEST_PYTHON="python3"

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
        --require-rosetta)
            REQUIRE_ROSETTA=1
            shift
            ;;
        --require-ghosttools-prompts-clear)
            REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR=1
            shift
            ;;
        --require-xcode-ui-testing)
            REQUIRE_XCODE_UI_TESTING=1
            shift
            ;;
        --require-python)
            REQUIRE_PYTHON="$2"
            shift 2
            ;;
        --require-python-local-network)
            REQUIRE_PYTHON_LOCAL_NETWORK=1
            shift
            ;;
        --python-network-only)
            PYTHON_NETWORK_ONLY=1
            REQUIRE_PYTHON_LOCAL_NETWORK=1
            shift
            ;;
        --python)
            GUEST_PYTHON="${2:-}"
            [[ -n "$GUEST_PYTHON" && "$GUEST_PYTHON" != --* ]] || action_required "--python requires a guest interpreter"
            shift 2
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

if [[ $REQUIRE_PYTHON_LOCAL_NETWORK -eq 1 && "$GUEST_PYTHON" != /* ]]; then
    action_required "Python Local Network checks require --python /absolute/guest/interpreter from the prepared snapshot."
fi
if [[ $PYTHON_NETWORK_ONLY -eq 1 && ($REQUIRE_XCODE_UI_TESTING -eq 1 || $REQUIRE_ROSETTA -eq 1 || $REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR -eq 1) ]]; then
    action_required "--python-network-only includes the console check; use full readiness for GhostTools configuration, Rosetta or Xcode checks."
fi
if [[ -n "$REQUIRE_PYTHON" && ! "$REQUIRE_PYTHON" =~ ^[0-9]+\.[0-9]+$ ]]; then
    action_required "--require-python must be a major.minor version, for example 3.13"
fi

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
    action_required "vmctl not found on PATH. Install the wrapper:\n  scripts/install_vmctl_wrapper.sh --ghostvm-app /Applications/GhostVM.app"
fi

VMCTL_PATH="$(command -v vmctl)"
if [[ -L "$VMCTL_PATH" ]]; then
    action_required "vmctl is a symlink ($VMCTL_PATH). Reinstall using the wrapper installer:\n  scripts/install_vmctl_wrapper.sh --ghostvm-app /Applications/GhostVM.app"
fi

sock_path=""
if ! sock_path="$(vmctl socket "$BUNDLE_PATH" 2>/dev/null)" || [[ -z "$sock_path" ]]; then
    if vmctl status "$BUNDLE_PATH" 2>/dev/null | grep -Eiq '^State:[[:space:]]*stopped[[:space:]]*$'; then
        {
            printf 'Host API socket not found: the VM is stopped. On an owned disposable clone only:\n'
            printf '  clone_bundle=%q\n' "$BUNDLE_PATH"
            cat <<'RECOVERY'
  vmctl snapshot "$clone_bundle" list
Set clone_snapshot to an existing name on this clone, input to a read-only host directory and artifacts to a separate writable directory. Then run:
RECOVERY
            printf '  %q ' "$(cd "$(dirname "$0")" && pwd)/ghostvm_safe_test.sh"
            cat <<'RECOVERY'
--bundle "$clone_bundle" --snapshot "$clone_snapshot" --ro "$input" --rw "$artifacts" --keep-running --cmd ':'
Retry the same readiness command while the clone is running. Stop and restore using the runner's automation_state.json when finished.
RECOVERY
        } >&2
        exit 1
    fi
    action_required "Host API socket not found. Check the bundle in vmctl list, its state, and GhostVMHelper for the selected release. Readiness needs a normal helper start, not --headless. Do not revert an active session."
fi

say "[guest-ready] vm=$VM_NAME"
say "[guest-ready] socket=$sock_path"

if ! vmctl remote --socket "$sock_path" health >/dev/null 2>&1; then
    action_required "Host API /health failed. Check GhostVMHelper and its socket."
fi

REMOTE_EXEC_PY="$(dirname "$0")/ghostvm_remote_exec.py"
EXEC_SH="$(dirname "$0")/ghostvm_exec.sh"

# Determine guest arch.
arch=""
if [[ $PYTHON_NETWORK_ONLY -eq 0 ]]; then
    arch="$(python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /usr/bin/arch 2>/dev/null | tr -d '[:space:]' || true)"
    say "[guest-ready] arch=${arch:-unknown}"
fi

missing=0

check_ok() {
    say "[OK] $*"
}

check_warn() {
    say "[MISSING] $*"
    missing=1
}

# A guest job can finish after GhostTools loses its launch acknowledgement.
# Launch once and poll only its committed exit status and output.
# shellcheck disable=SC2016 # Expand positional arguments in the guest, not on the host.
guest_capture() {
    local limit="$1" job reply ack deadline rc
    shift
    job="/tmp/ghostvm-readiness-$(uuidgen)"
    ack="$("$EXEC_SH" --socket "$sock_path" --timeout 5 --argv /bin/zsh -lc '
        umask 077; job=$1; shift
        mkdir "$job" || exit 1
        ("$@" >"$job/log" 2>&1; echo $? >"$job/tmp"; mv "$job/tmp" "$job/done") </dev/null >/dev/null 2>&1 &!
    ' _ "$job" "$@" 2>&1)" || :
    deadline=$((SECONDS + limit))
    while ((SECONDS < deadline)); do
        if reply="$("$EXEC_SH" --socket "$sock_path" --timeout 4 --argv /bin/sh -c '
            [ -f "$1/done" ] || exit 75
            cat "$1/log"; printf "\nGUEST_EXIT=%s\n" "$(cat "$1/done")"
        ' _ "$job" 2>/dev/null)" && [[ "$reply" == *$'\nGUEST_EXIT='* ]]; then
            rc="${reply##*$'\nGUEST_EXIT='}"
            printf '%s\n' "${reply%$'\nGUEST_EXIT='*}"
            "$EXEC_SH" --socket "$sock_path" --timeout 4 --argv /bin/rm -rf "$job" >/dev/null 2>&1 || :
            [[ "$rc" == 0 ]]
            return
        fi
        sleep 0.5
    done
    printf 'No completed guest result at %s. %s\n' "$job" "$ack" >&2
    return 75
}

if [[ -n "$REQUIRE_PYTHON" ]]; then
    python_check="$(
        cat <<'PY'
import sys
minimum = tuple(map(int, sys.argv[1].split(".")))
print("Python", sys.version.split()[0], "at", sys.executable, flush=True)
if sys.version_info[:2] < minimum:
    raise SystemExit("Python " + sys.argv[1] + "+ is required; select a modern guest interpreter")
import bz2, ctypes, lzma, plistlib, sqlite3, ssl, xml.parsers.expat, zlib
assert plistlib.loads(b"<plist version='1.0'><dict><key>ok</key><true/></dict></plist>") == {"ok": True}
assert sqlite3.connect(":memory:").execute("select 1").fetchone() == (1,)
print("Native stdlib imports and XML/SQLite operations OK")
PY
    )"
    python_status=0
    python_report="$(guest_capture 120 "$GUEST_PYTHON" -c "$python_check" "$REQUIRE_PYTHON" 2>&1)" || python_status=$?
    if [[ "$python_status" == 0 && "$python_report" == *"Native stdlib imports and XML/SQLite operations OK"* ]]; then
        check_ok "$python_report"
    elif [[ "$python_status" == 75 ]]; then
        check_warn "Guest transport did not confirm the Python check; interpreter status is unknown"
        printf '%s\n' "$python_report" >&2
    else
        check_warn "Guest Python is too old, unavailable, or has broken stdlib dependencies"
        printf '%s\n' "$python_report" >&2
        say "  Fix the interpreter inside a disposable clone, recheck imports, then verify a cold boot before replacing the prepared snapshot."
        say "  Homebrew versioned Python may require its libexec/bin on PATH or an explicit --python /opt/homebrew/bin/python3.X."
    fi
fi

# Xcode CLT presence.
if [[ $PYTHON_NETWORK_ONLY -eq 1 ]]; then
    say "[guest-ready] Python network/console profile (developer tools not required)"
elif clt_report="$(guest_capture 120 /usr/bin/xcode-select -p 2>&1)" &&
    [[ "$clt_report" == /* ]]; then
    check_ok "Xcode Command Line Tools detected (xcode-select -p)"
else
    check_warn "Xcode Command Line Tools could not be verified (missing tools or failed guest request)"
    [[ -z "$clt_report" ]] || printf '%s\n' "$clt_report" >&2
    say "  If tools are missing, use /usr/bin/xcode-select --install or install Command Line Tools via Software Update."
fi

if [[ $REQUIRE_PYTHON_LOCAL_NETWORK -eq 1 ]]; then
    lan_check="$(cat "$(dirname "$0")/guest_python_local_network.py")"
    if lan_report="$(guest_capture 30 "$GUEST_PYTHON" -c "$lan_check" 2>&1)" &&
        [[ "$lan_report" == *"Python.app Local Network echo OK"* ]]; then
        check_ok "$lan_report"
    else
        check_warn "The selected framework Python.app did not confirm Local Network readiness"
        printf '%s\n' "$lan_report" >&2
        say "  Inspect the named app in the guest, not the host. Rehearse again after any intended approval, then cold-verify the prepared snapshot."
    fi
fi

# Rosetta (optional).
if [[ "$arch" == "arm64" ]]; then
    if python3 "$REMOTE_EXEC_PY" --socket "$sock_path" /bin/zsh -lc "/usr/sbin/pkgutil --pkg-info com.apple.pkg.RosettaUpdateAuto >/dev/null 2>&1" >/dev/null 2>&1; then
        check_ok "Rosetta receipt present (com.apple.pkg.RosettaUpdateAuto)"
    else
        if [[ $REQUIRE_ROSETTA -eq 1 ]]; then
            check_warn "Rosetta missing (required)"
        else
            say "[OPTIONAL] Rosetta not detected"
        fi
        say "  Install (user-driven): launch an Intel-only binary; macOS prompts to install Rosetta"
        say "  Install (CLI): sudo /usr/sbin/softwareupdate --install-rosetta --agree-to-license"
    fi
elif [[ $PYTHON_NETWORK_ONLY -eq 0 ]]; then
    say "[SKIP] Rosetta check (guest arch is not arm64)"
fi

if [[ $REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR -eq 1 || $PYTHON_NETWORK_ONLY -eq 1 ]]; then
    ghosttools_prompt_check="$(
        printf '%s\n' 'set -euo pipefail' 'missing=0'
        if [[ $REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR -eq 1 ]]; then
            cat <<'GUESTSH'
domain="org.ghostvm.com.ghostvm.guest-tools"
autostart_key="org.ghostvm.ghosttools.autoStartEnabled"
autoupdate_key="org.ghostvm.ghosttools.autoUpdateEnabled"
exe="/Applications/GhostTools.app/Contents/MacOS/GhostTools"
plist="$HOME/Library/LaunchAgents/$domain.plist"

if [[ -x "$exe" ]]; then
  echo "[OK] GhostTools is installed in /Applications"
else
  echo "[MISSING] GhostTools is not installed at $exe"
  missing=1
fi

if [[ "$(/usr/bin/defaults read "$domain" "$autostart_key" 2>/dev/null || true)" == "1" ]]; then
  echo "[OK] GhostTools auto-start default is enabled"
else
  echo "[MISSING] GhostTools auto-start default is not enabled"
  missing=1
fi

if [[ "$(/usr/bin/defaults read "$domain" "$autoupdate_key" 2>/dev/null || true)" == "1" ]]; then
  echo "[OK] GhostTools auto-update default is enabled"
else
  echo "[MISSING] GhostTools auto-update default is not enabled"
  missing=1
fi

if [[ -f "$plist" ]] &&
  [[ "$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:0' "$plist" 2>/dev/null || true)" == "$exe" ]] &&
  [[ "$(/usr/libexec/PlistBuddy -c 'Print :RunAtLoad' "$plist" 2>/dev/null || true)" == "true" ]]; then
  echo "[OK] GhostTools LaunchAgent points at /Applications"
else
  echo "[MISSING] GhostTools LaunchAgent is absent or does not point at /Applications"
  missing=1
fi

scheme_handler_ok() {
  local scheme="$1"
  local handler
  handler="$(/usr/bin/osascript -l JavaScript -e '
    function run(argv) {
      ObjC.import("AppKit");
      var url = $.NSURL.URLWithString(argv[0] + "://ghostvm.invalid/");
      var app = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL(url);
      return ObjC.unwrap($.NSBundle.bundleWithURL(app).bundleIdentifier);
    }
  ' "$scheme" 2>/dev/null)" || return 1
  [[ "$handler" == "$domain" ]]
}

for scheme in http https; do
  if scheme_handler_ok "$scheme"; then
    echo "[OK] GhostTools is default handler for $scheme"
  else
    echo "[MISSING] GhostTools is not the default handler for $scheme"
    missing=1
  fi
done
GUESTSH
        fi
        cat <<'GUESTSH'

gui_session_state="$(/usr/bin/osascript -l JavaScript -e '
  function run() {
    ObjC.import("CoreGraphics");
    var ref = $.CGSessionCopyCurrentDictionary();
    var session = ObjC.deepUnwrap(ObjC.castRefToObject(ref));
    if (!session || !session.kCGSessionLoginDoneKey || !session.kCGSSessionOnConsoleKey) {
      return "no-console-session";
    }
    var locked = session.CGSSessionScreenIsLocked;
    if (locked === true || locked === 1) return "locked";
    if (locked === undefined || locked === false || locked === 0) return "unlocked";
    return "unknown-lock-state";
  }
' 2>/dev/null)" || gui_session_state="unknown"
if [[ "$gui_session_state" == "unlocked" ]]; then
  echo "[OK] Console GUI session is logged in and unlocked"
else
  echo "[MISSING] Console GUI session is $gui_session_state; unlock the guest before UI tests"
  missing=1
fi

for consent_process in CoreServicesUIAgent UserNotificationCenter "Setup Assistant"; do
  blocking_windows="$(/usr/bin/osascript -e '
    on run argv
      set processName to item 1 of argv
      tell application "System Events"
        if exists process processName then
          if processName is "Setup Assistant" then
            return "onboarding process is still running"
          end if
          return count of windows of process processName
        end if
        return 0
      end tell
    end run
  ' "$consent_process" 2>/dev/null)" || blocking_windows="unknown"
  if [[ "$blocking_windows" == "0" ]]; then
    echo "[OK] No $consent_process automation gate remains"
  else
    echo "[MISSING] $consent_process gate: $blocking_windows; inspect the guest before UI tests"
    missing=1
  fi
done

if [[ $missing -eq 0 ]]; then echo "Guest console checks complete"; fi
exit "$missing"
GUESTSH
    )"

    if ghosttools_prompt_report="$(guest_capture 120 /bin/zsh -lc "$ghosttools_prompt_check" 2>&1)" &&
        [[ "$ghosttools_prompt_report" == *"Guest console checks complete"* ]]; then
        while IFS= read -r line; do
            [[ -n "$line" ]] && say "$line"
        done <<<"$ghosttools_prompt_report"
        check_ok "Requested console and system-alert checks passed"
    else
        check_warn "Requested console or system-alert checks did not pass"
        if [[ -n "$ghosttools_prompt_report" ]]; then
            printf '%s\n' "$ghosttools_prompt_report" | sed 's/^/  /' >&2
        fi
        say "  Unlock the guest and inspect CoreServicesUIAgent, UserNotificationCenter, and Setup Assistant; complete onboarding and resolve blocking browser/account alerts before UI tests."
        if [[ $REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR -eq 1 ]]; then
            say "  For a GhostTools setup failure, inspect its installation, auto-start, auto-update and default-browser configuration. Do not approve an unrelated alert."
        fi
    fi
fi

if [[ $REQUIRE_XCODE_UI_TESTING -eq 1 ]]; then
    if xcode_report="$(guest_capture 120 /usr/bin/xcodebuild -version 2>&1)" &&
        [[ "$xcode_report" == *"Xcode "* && "$xcode_report" == *"Build version "* ]]; then
        check_ok "xcodebuild is usable"
    else
        check_warn "xcodebuild could not be verified (missing tools or failed guest request)"
        [[ -z "$xcode_report" ]] || printf '%s\n' "$xcode_report" >&2
        say "  If Xcode is missing, install/select it, then run scripts/ghostvm_prepare_headless_automation.sh --xcode-ui-testing."
    fi

    if automation_status="$(guest_capture 30 /usr/bin/automationmodetool 2>&1)" &&
        [[ "$automation_status" == *"DOES NOT REQUIRE"* ]]; then
        check_ok "Automation Mode does not require user authentication"
    else
        check_warn "Automation Mode without authentication could not be verified"
        if [[ -n "$automation_status" ]]; then
            say "  automationmodetool output:"
            printf '%s
' "$automation_status" | sed 's/^/    /' >&2
        fi
        say "  Fix: run scripts/ghostvm_prepare_xcode_ui_testing.sh, optionally with GHOSTVM_GUEST_SUDO_PASSWORD for disposable guests, or inside the guest run:"
        say "    sudo /Users/Shared/ghostvm-safe-testing/ghostvm_guest_bootstrap_xcode_ui_testing.sh"
    fi

    devtools_rc=0
    devtools_status="$(guest_capture 30 /usr/sbin/DevToolsSecurity -status 2>&1)" || devtools_rc=$?
    if [[ "$devtools_rc" == 0 && "$devtools_status" == *"currently enabled."* ]]; then
        check_ok "DevToolsSecurity is enabled"
    elif [[ "$devtools_rc" == 75 ]]; then
        check_warn "Guest transport did not confirm the DevToolsSecurity check; developer mode is unknown"
        printf '%s\n' "$devtools_status" >&2
    else
        check_warn "DevToolsSecurity could not be verified as enabled"
        if [[ -n "$devtools_status" ]]; then
            say "  DevToolsSecurity output: $devtools_status"
        fi
        say "  If disabled, enable developer mode inside the disposable guest with sudo /usr/sbin/DevToolsSecurity -enable."
    fi
fi

if [[ $missing -eq 0 ]]; then
    say "[guest-ready] OK"
    exit 0
fi

exit 1
