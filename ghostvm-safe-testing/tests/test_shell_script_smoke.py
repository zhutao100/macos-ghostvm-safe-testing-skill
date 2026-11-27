from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
INSTALL_WRAPPER_SH = SCRIPTS_DIR / "install_vmctl_wrapper.sh"
DOCTOR_SH = SCRIPTS_DIR / "ghostvm_doctor.sh"
EXEC_SH = SCRIPTS_DIR / "ghostvm_exec.sh"
GUEST_READY_SH = SCRIPTS_DIR / "ghostvm_guest_ready.sh"


class TestShellScriptSmoke(unittest.TestCase):
    def test_xcode_readiness_requires_completed_enabled_developer_mode(self) -> None:
        source = GUEST_READY_SH.read_text()
        start = source.index("if [[ $REQUIRE_XCODE_UI_TESTING -eq 1 ]]; then")
        check = source[start : source.index("if [[ $missing -eq 0 ]]", start)]
        harness = r"""
set -eu
REQUIRE_XCODE_UI_TESTING=1; missing=0
check_ok() { :; }; check_warn() { echo "$*"; missing=1; }; say() { echo "$*"; }
guest_capture() {
    case "$2" in
        /usr/bin/xcodebuild) echo 'Xcode 26.4 Build version 17E';;
        /usr/bin/automationmodetool) echo 'DOES NOT REQUIRE';;
        /usr/sbin/DevToolsSecurity) [[ "$3" == -status ]]; echo "$REPORT"; return "$RC";;
        *) return 1;;
    esac
}
""" + check + '\nexit "$missing"\n'
        for report, rc, expected in (
            ("Developer mode is currently enabled.", 0, 0),
            ("Developer mode is currently disabled.", 0, 1),
            ("Developer mode is currently enabled.", 1, 1),
            ("No completed guest result", 75, 1),
        ):
            with self.subTest(report=report, rc=rc):
                proc = subprocess.run(
                    ["bash", "-c", harness],
                    env={**os.environ, "REPORT": report, "RC": str(rc)},
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(proc.returncode, expected, proc.stderr)
                if rc == 75:
                    self.assertIn("developer mode is unknown", proc.stdout)
                    self.assertNotIn("-enable", proc.stdout)

    def test_guest_ready_help_includes_default_python_and_xcode_profile(self) -> None:
        proc = subprocess.run(
            ["bash", str(GUEST_READY_SH), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("functional Python 3", proc.stdout)
        self.assertIn("--xcode-ui-testing", proc.stdout)
        self.assertIn("--require-ghosttools-prompts-clear", proc.stdout)

    def test_missing_socket_recovers_only_a_stopped_clone_using_its_own_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / "Candidate copy.GhostVM"
            bundle.mkdir()
            calls = root / "calls"
            vmctl = root / "vmctl"
            vmctl.write_text(
                '#!/bin/bash\nprintf "%s\\n" "$1" >> "$CALLS"\n'
                'case "$1" in socket) exit 1;; status) echo "State: $STATE";; *) exit 2;; esac\n'
            )
            vmctl.chmod(0o755)
            for state in ("stopped", "running"):
                with self.subTest(state=state):
                    calls.write_text("")
                    proc = subprocess.run(
                        ["bash", GUEST_READY_SH, "--bundle", bundle],
                        env={
                            **os.environ,
                            "PATH": f"{root}:{os.environ['PATH']}",
                            "CALLS": str(calls),
                            "STATE": state,
                        },
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    self.assertEqual(proc.returncode, 1)
                    self.assertEqual(calls.read_text().splitlines(), ["socket", "status"])
                    self.assertNotIn("ghostvm_doctor.sh", proc.stderr)
                    if state == "stopped":
                        self.assertIn(r"Candidate\ copy.GhostVM", proc.stderr)
                        self.assertIn('vmctl snapshot "$clone_bundle" list', proc.stderr)
                        self.assertIn(
                            'ghostvm_safe_test.sh --bundle "$clone_bundle" --snapshot "$clone_snapshot"',
                            proc.stderr,
                        )
                        self.assertIn(
                            '--ro "$input" --rw "$artifacts" --keep-running --cmd', proc.stderr
                        )
                        self.assertIn("automation_state.json", proc.stderr)
                    else:
                        self.assertIn("GhostVMHelper", proc.stderr)
                        self.assertNotIn("ghostvm_safe_test.sh", proc.stderr)

    def test_guest_ready_uses_native_handler_lookup(self) -> None:
        text = GUEST_READY_SH.read_text(encoding="utf-8")
        self.assertIn("URLForApplicationToOpenURL", text)
        self.assertNotIn("com.apple.launchservices.secure.plist", text)
        self.assertIn("CoreServicesUIAgent UserNotificationCenter", text)
        self.assertIn('UserNotificationCenter "Setup Assistant"', text)
        self.assertIn('return "onboarding process is still running"', text)
        self.assertIn("count of windows of process processName", text)
        self.assertIn('blocking_windows="unknown"', text)
        self.assertIn(
            'guest_capture 120 /bin/zsh -lc "$ghosttools_prompt_check"',
            text,
        )

    def test_console_requires_both_completed_checks_and_successful_guest_exit(self) -> None:
        text = GUEST_READY_SH.read_text()
        start = text.index("    if ghosttools_prompt_report=")
        end = text.index("\nfi\n", start)
        harness = (
            "set -eu\nghosttools_prompt_check=fixture\nmissing=0\nREQUIRE_GHOSTTOOLS_PROMPTS_CLEAR=1\n"
            'guest_capture() { echo "$REPORT"; return "$STATUS"; }\n'
            "check_ok() { :; }; check_warn() { missing=1; }; say() { :; }\n"
            + text[start:end]
            + '\nexit "$missing"'
        )
        for report, status, expected in [
            ("", 0, 1),
            ("Guest console checks complete", 1, 1),
            ("Guest console checks complete", 0, 0),
        ]:
            with self.subTest(report=report, status=status):
                result = subprocess.run(
                    ["bash", "-c", harness],
                    env={**os.environ, "REPORT": report, "STATUS": str(status)},
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_guest_ready_requires_unlocked_console_acknowledgement(self) -> None:
        text = GUEST_READY_SH.read_text()
        self.assertIn("CGSessionCopyCurrentDictionary", text)
        self.assertIn("ObjC.castRefToObject(ref)", text)
        self.assertIn("CGSSessionScreenIsLocked", text)
        start = text.index('if [[ "$gui_session_state" == "unlocked" ]]')
        end = text.index("\nfi", start) + len("\nfi")
        program = (
            'set -euo pipefail\nmissing=0\ngui_session_state="$SESSION_STATE"\n'
            + text[start:end]
            + '\nexit "$missing"\n'
        )
        for value, expected in (
            ("unlocked", 0),
            ("locked", 1),
            ("no-console-session", 1),
            ("unknown", 1),
            ("", 1),
        ):
            with self.subTest(value=value):
                proc = subprocess.run(
                    ["bash", "-c", program],
                    env={**os.environ, "SESSION_STATE": value},
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(proc.returncode, expected, proc.stderr)

    def test_install_vmctl_wrapper_creates_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            ghostvm_app = root / "GhostVM.app"
            embedded_vmctl = (
                ghostvm_app
                / "Contents"
                / "PlugIns"
                / "Helpers"
                / "vmctl.app"
                / "Contents"
                / "MacOS"
                / "vmctl"
            )
            embedded_vmctl.parent.mkdir(parents=True, exist_ok=True)
            embedded_vmctl.write_text(
                "#!/usr/bin/env bash\n" "set -euo pipefail\n" 'echo "argv0=$0" >&2\n' "exit 0\n",
                encoding="utf-8",
            )
            embedded_vmctl.chmod(0o755)

            dest_dir = root / "bin"
            dest_dir.mkdir()

            proc = subprocess.run(
                [
                    "bash",
                    str(INSTALL_WRAPPER_SH),
                    "--ghostvm-app",
                    str(ghostvm_app),
                    "--dest",
                    str(dest_dir),
                    "--force",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            wrapper = dest_dir / "vmctl"
            self.assertTrue(wrapper.exists(), msg="expected wrapper to be created")
            self.assertFalse(wrapper.is_symlink(), msg="wrapper must not be a symlink")

            mode = wrapper.stat().st_mode
            self.assertTrue(mode & stat.S_IXUSR, msg="wrapper must be executable")

            # The wrapper should be runnable and should exec the embedded vmctl by absolute path.
            env = dict(os.environ)
            env["PATH"] = f"{dest_dir}{os.pathsep}{env.get('PATH', '')}"
            proc2 = subprocess.run(
                ["vmctl", "--help"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc2.returncode, 0, msg=proc2.stderr)
            self.assertIn(str(embedded_vmctl), proc2.stderr)

    def test_doctor_distinguishes_selected_snapshot_from_bootable_clone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "Dev.GhostVM"
            snapshot = bundle / "Snapshots" / "automation-ready"
            snapshot.mkdir(parents=True)
            vmctl = root / "vmctl"
            vmctl.write_text(
                '#!/bin/sh\n[ "$*" = "--help" ] || { echo "unexpected vmctl $*" >&2; exit 1; }\n'
            )
            vmctl.chmod(0o755)
            env = {**os.environ, "PATH": f"{root}{os.pathsep}{os.environ['PATH']}"}
            good = "{}"
            bad = '{"sharedFolders":[{"path":"' + str(root / "absent") + '"}]}'
            for live, saved, static, error in [
                (bad, good, True, None),
                (good, bad, True, "selected snapshot"),
                (bad, good, False, "current clone"),
                (good, None, True, "config.json"),
            ]:
                with self.subTest(live=live, saved=saved, static=static):
                    current = bundle / "config.json"
                    selected = snapshot / "config.json"
                    current.write_text(live)
                    if saved is None:
                        selected.unlink(missing_ok=True)
                    else:
                        selected.write_text(saved)
                    cmd = [
                        "bash",
                        str(DOCTOR_SH),
                        "--bundle",
                        str(bundle),
                        "--snapshot",
                        snapshot.name,
                    ]
                    proc = subprocess.run(
                        cmd + (["--no-start"] if static else []),
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(proc.returncode == 0, error is None, proc.stderr)
                    if error is not None:
                        self.assertIn(error, proc.stderr)
                    self.assertNotIn("unexpected vmctl", proc.stderr)
                    self.assertEqual(current.read_text(), live)
                    self.assertEqual(selected.read_text() if selected.exists() else None, saved)

    def test_doctor_runs_without_python_argv_crash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # Minimal fake VM bundle with config + snapshot dir.
            bundle = root / "Dev.GhostVM"
            bundle.mkdir()
            (bundle / "config.json").write_text("{}\n", encoding="utf-8")
            (bundle / "Snapshots" / "clean-state").mkdir(parents=True)
            (bundle / "Snapshots" / "clean-state" / "config.json").write_text("{}\n")

            # Provide a fake non-symlink `vmctl` on PATH.
            bin_dir = root / "fake-bin"
            bin_dir.mkdir()
            vmctl = bin_dir / "vmctl"
            vmctl.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "if [[ ${1:-} == --help ]]; then\n"
                "  exit 0\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            vmctl.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"

            proc = subprocess.run(
                [
                    "bash",
                    str(DOCTOR_SH),
                    "--bundle",
                    str(bundle),
                    "--snapshot",
                    "clean-state",
                    "--no-start",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_doctor_retries_exec_on_transient_connection_reset(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # Minimal fake VM bundle with config + snapshot dir.
            bundle = root / "Dev.GhostVM"
            bundle.mkdir()
            (bundle / "config.json").write_text("{}\n", encoding="utf-8")
            (bundle / "Snapshots" / "clean-state").mkdir(parents=True)
            (bundle / "Snapshots" / "clean-state" / "config.json").write_text("{}\n")

            state_dir = root / "state"
            state_dir.mkdir()

            # Provide a fake non-symlink `vmctl` on PATH that:
            # - starts a long-lived process (so doctor can `kill -0` it)
            # - returns a socket path once "running"
            # - fails the first exec attempt with connection reset, then succeeds
            bin_dir = root / "fake-bin"
            bin_dir.mkdir()
            vmctl = bin_dir / "vmctl"
            vmctl.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "STATE_DIR=${GHOSTVM_TEST_STATE_DIR:?}\n"
                'RUN_FLAG="$STATE_DIR/running"\n'
                'EXEC_ATTEMPTS="$STATE_DIR/exec_attempts"\n'
                "\n"
                'case "${1:-}" in\n'
                "  --help)\n"
                "    exit 0\n"
                "    ;;\n"
                "  start)\n"
                "    # Mark running, then block until stop clears it.\n"
                "    printf '1' >\"$RUN_FLAG\"\n"
                '    while [[ -f "$RUN_FLAG" ]]; do\n'
                "      sleep 0.05\n"
                "    done\n"
                "    exit 0\n"
                "    ;;\n"
                "  stop)\n"
                '    rm -f "$RUN_FLAG" >/dev/null 2>&1 || true\n'
                "    exit 0\n"
                "    ;;\n"
                "  socket)\n"
                '    if [[ -f "$RUN_FLAG" ]]; then\n'
                "      printf '%s\\n' '/tmp/dev.sock'\n"
                "      exit 0\n"
                "    fi\n"
                "    exit 1\n"
                "    ;;\n"
                "  remote)\n"
                "    shift\n"
                "    while [[ ${1:-} == --socket || ${1:-} == --json ]]; do\n"
                "      if [[ $1 == --socket ]]; then shift 2; else shift; fi\n"
                "    done\n"
                "    sub=${1:-}\n"
                "    shift || true\n"
                '    case "$sub" in\n'
                "      health)\n"
                "        printf '%s\\n' '{\"status\":\"ok\"}'\n"
                "        exit 0\n"
                "        ;;\n"
                "      exec)\n"
                "        n=0\n"
                '        if [[ -f "$EXEC_ATTEMPTS" ]]; then\n'
                "          n=$(cat \"$EXEC_ATTEMPTS\" 2>/dev/null || printf '0')\n"
                "        fi\n"
                "        n=$((n+1))\n"
                '        printf \'%s\' "$n" >"$EXEC_ATTEMPTS"\n'
                "        if [[ $n -lt 2 ]]; then\n"
                "          printf '%s\\n' 'Error: Error Domain=NSPOSIXErrorDomain Code=54 \"Connection reset by peer\"' >&2\n"
                "          exit 1\n"
                "        fi\n"
                "        if [[ $n -eq 2 ]]; then\n"
                '          printf \'%s\\n\' \'{"exitCode":13,"stdout":"","stderr":"not ready"}\'\n'
                "          exit 0\n"
                "        fi\n"
                '        printf \'%s\\n\' \'{"status":"ok","exitCode":0,"stdout":"ok\\n","stderr":""}\'\n'
                "        exit 0\n"
                "        ;;\n"
                "      *)\n"
                "        exit 0\n"
                "        ;;\n"
                "    esac\n"
                "    ;;\n"
                "  *)\n"
                "    exit 0\n"
                "    ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            vmctl.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
            env["GHOSTVM_TEST_STATE_DIR"] = str(state_dir)
            proc = subprocess.run(
                [
                    "bash",
                    str(DOCTOR_SH),
                    "--bundle",
                    str(bundle),
                    "--snapshot",
                    "clean-state",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            self.assertEqual((state_dir / "exec_attempts").read_text(), "3")

    def test_exec_builds_json_shell_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            capture = root / "req.json"

            bin_dir = root / "fake-bin"
            bin_dir.mkdir()
            curl = bin_dir / "curl"
            curl.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "CAPTURE_PATH=${GHOSTVM_TEST_CAPTURE_REQ:?}\n"
                "body_file=''\n"
                "req_file=''\n"
                "while [[ $# -gt 0 ]]; do\n"
                '  case "$1" in\n'
                '    -o) body_file="$2"; shift 2 ;;\n'
                "    --data-binary)\n"
                '      v="$2"; shift 2\n'
                '      req_file="${v#@}"\n'
                "      ;;\n"
                "    *) shift ;;\n"
                "  esac\n"
                "done\n"
                'cp "$req_file" "$CAPTURE_PATH"\n'
                'printf \'%s\' \'{"stdout":"ok","stderr":"","exitCode":0}\' >"$body_file"\n'
                "printf '200'\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
            env["GHOSTVM_TEST_CAPTURE_REQ"] = str(capture)

            proc = subprocess.run(
                [
                    "bash",
                    str(EXEC_SH),
                    "--socket",
                    "/tmp/dev.sock",
                    "--timeout",
                    "00123",
                    "--",
                    "echo",
                    "hello",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            req = json.loads(capture.read_text(encoding="utf-8"))
            self.assertEqual(req["command"], "/bin/bash")
            self.assertEqual(req["timeout"], 123)
            self.assertEqual(req["args"][:2], ["-lc", "echo hello"])

    def test_exec_builds_json_argv_mode_preserves_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            capture = root / "req.json"

            bin_dir = root / "fake-bin"
            bin_dir.mkdir()
            curl = bin_dir / "curl"
            curl.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                "CAPTURE_PATH=${GHOSTVM_TEST_CAPTURE_REQ:?}\n"
                "body_file=''\n"
                "req_file=''\n"
                "while [[ $# -gt 0 ]]; do\n"
                '  case "$1" in\n'
                '    -o) body_file="$2"; shift 2 ;;\n'
                "    --data-binary)\n"
                '      v="$2"; shift 2\n'
                '      req_file="${v#@}"\n'
                "      ;;\n"
                "    *) shift ;;\n"
                "  esac\n"
                "done\n"
                'cp "$req_file" "$CAPTURE_PATH"\n'
                'printf \'%s\' \'{"stdout":"ok","stderr":"","exitCode":0}\' >"$body_file"\n'
                "printf '200'\n",
                encoding="utf-8",
            )
            curl.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
            env["GHOSTVM_TEST_CAPTURE_REQ"] = str(capture)

            proc = subprocess.run(
                [
                    "bash",
                    str(EXEC_SH),
                    "--socket",
                    "/tmp/dev.sock",
                    "--timeout",
                    "45",
                    "--argv",
                    "/Volumes/My Shared Files/guest_run.sh",
                    "--flag",
                ],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            req = json.loads(capture.read_text(encoding="utf-8"))
            self.assertEqual(req["command"], "/bin/bash")
            self.assertEqual(req["timeout"], 45)
            self.assertEqual(
                req["args"][:4],
                ["-lc", 'exec "$@"', "_", "/Volumes/My Shared Files/guest_run.sh"],
            )
            self.assertIn("--flag", req["args"])

    def test_exec_rejects_invalid_timeouts_before_connecting(self) -> None:
        for value in ("0", "-1", "not-a-number"):
            with self.subTest(value=value):
                process = subprocess.run(
                    [
                        "bash",
                        str(EXEC_SH),
                        "--socket",
                        "/tmp/unused.sock",
                        "--timeout",
                        value,
                        "--argv",
                        "/bin/true",
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(process.returncode, 2)
                self.assertIn("positive integer", process.stderr)

    def test_exec_rejects_missing_guest_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bin_dir = Path(directory)
            curl = bin_dir / "curl"
            curl.write_text(
                "#!/bin/bash\n"
                "while [[ $# -gt 0 ]]; do\n"
                "  if [[ $1 == -o ]]; then body=$2; shift 2; else shift; fi\n"
                "done\n"
                "printf '{}' >\"$body\"\n"
                "printf 200\n"
            )
            curl.chmod(0o755)
            process = subprocess.run(
                [
                    "bash",
                    str(EXEC_SH),
                    "--socket",
                    "/tmp/unused.sock",
                    "--argv",
                    "/bin/true",
                ],
                env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(process.returncode, 2)
            self.assertIn("integer exitCode", process.stderr)


if __name__ == "__main__":
    unittest.main()
