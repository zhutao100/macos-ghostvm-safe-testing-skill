from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SAFE_TEST_SH = Path(__file__).resolve().parents[1] / "scripts" / "ghostvm_safe_test.sh"
SKILL_MD = Path(__file__).resolve().parents[1] / "SKILL.md"


class TestSafeTestOrdering(unittest.TestCase):
    def test_snapshot_selection_before_stopping_a_running_clone(self) -> None:
        prep = SAFE_TEST_SH.with_name("ghostvm_prepare_headless_automation.sh")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / "Owned clone.GhostVM"
            name = "python candidate"
            (bundle / "Snapshots" / name).mkdir(parents=True)
            (bundle / "Snapshots" / name / "config.json").write_text("{}")
            source = root / "input"
            source.mkdir()
            calls, running = root / "calls", root / "running"
            vmctl = root / "vmctl"
            vmctl.write_text("""#!/bin/bash
printf '%s\\n' "$*" >> "$CALLS"
case "$1:$3" in
  snapshot:list) printf '%s\\n' "$INVENTORY"; exit "$LIST_RC";;
  socket:*) test -f "$RUNNING";;
  stop:*) rm -f "$RUNNING";;
  snapshot:revert) exit 71;; # End the positive case before any real setup.
  *) exit 1;;
esac
""")
            vmctl.chmod(0o755)
            for tool in (SAFE_TEST_SH, prep):
                for selected, listing, rc, valid in [
                    ("", name, 0, False),
                    ("clean-state", name, 0, False),
                    ("python", name, 0, False),
                    ("No snapshots.", "No snapshots.", 0, False),
                    (name, name, 1, False),
                    (name, f"other snapshot\n{name}", 0, True),
                ]:
                    with self.subTest(tool=tool.name, selected=selected, rc=rc):
                        calls.write_text("")
                        running.touch()
                        output = root / "artifacts"
                        args = ["/bin/bash", tool, "--bundle", bundle]
                        if tool == SAFE_TEST_SH:
                            args += ["--ro", source, "--rw", output, "--cmd", ":"]
                            if selected != "clean-state":  # Exercise the runner's actual default.
                                args += ["--snapshot", selected]
                        else:
                            args += ["--base-snapshot", selected, "--snapshot", "new-candidate"]
                        result = subprocess.run(
                            args,
                            env={
                                **os.environ,
                                "PATH": f"{root}:{os.environ['PATH']}",
                                "CALLS": str(calls),
                                "RUNNING": str(running),
                                "INVENTORY": listing,
                                "LIST_RC": str(rc),
                            },
                            capture_output=True,
                            text=True,
                            timeout=8,
                        )
                        self.assertNotEqual(result.returncode, 0)
                        history = calls.read_text().splitlines()
                        listed = f"snapshot {bundle} list"
                        if valid:
                            self.assertLess(history.index(listed), history.index(f"stop {bundle}"))
                            self.assertEqual(history[-1], f"snapshot {bundle} revert {name}")
                            self.assertFalse(running.exists())
                        elif tool == prep and selected == "":
                            self.assertEqual(history, [])
                            self.assertTrue(running.exists())
                            self.assertIn("--base-snapshot requires a name", result.stderr)
                        else:
                            self.assertEqual(set(history), {listed})
                            self.assertTrue(running.exists())
                            if tool == SAFE_TEST_SH:
                                self.assertFalse(output.exists())
                            self.assertIn("vmctl snapshot", result.stderr)
                            self.assertIn("list", result.stderr)
                            self.assertIn("Could not list" if rc else "not found", result.stderr)

    def test_snapshot_revert_happens_before_config_edit(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        i_revert = text.find("[runner] reverting snapshot")
        i_guard = text.find("[runner] applying temporary automation guards")
        i_config = text.find("[runner] configuring shared folders")
        self.assertNotEqual(i_revert, -1, "expected revert log marker")
        self.assertNotEqual(i_guard, -1, "expected guard log marker")
        self.assertNotEqual(i_config, -1, "expected configure log marker")
        self.assertLess(
            i_revert,
            i_guard,
            "safe runner must save guard state after snapshot revert",
        )
        self.assertLess(
            i_guard,
            i_config,
            "safe runner must save guard state before editing run-specific shares",
        )

    def test_launch_checks_host_api_and_completion_artifact(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        self.assertNotIn('if ! "$EXEC_SH"', text)
        self.assertIn('if "$EXEC_SH"', text)
        self.assertIn('rc="$(<"$HOST_RUN_DIR/exit_code")"', text)

    def test_guest_run_script_captures_exit_code_on_failure(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        m = re.search(
            r'cat >"\$GUEST_RUN_SCRIPT_HOST" <<GUESTSH\n(.*?)\nGUESTSH\n',
            text,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(m, "expected guest_run.sh heredoc")
        guest = m.group(1)

        # Guard against `set -e` causing early exit before exporting artifacts.
        i_cmd = guest.find('/bin/zsh -lc "\\$CMD"')
        self.assertNotEqual(i_cmd, -1, "expected user command invocation in guest script")
        self.assertIn("set +e", guest[:i_cmd])
        self.assertIn("EXIT_CODE=\\$?", guest[i_cmd : i_cmd + 200])
        self.assertIn("trap 'job_exit=\\$?", guest)
        self.assertIn('/bin/mv -f "\\$RUN_DIR/exit_code.tmp" "\\$RUN_DIR/exit_code"', guest)
        self.assertIn('/bin/mv -f "\\$RUN_DIR/job_started.tmp" "\\$RUN_DIR/job_started"', guest)

    def test_safe_runner_detects_virtiofs_mountpoint(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        self.assertIn("AppleVirtIOFS", text)

    def test_safe_runner_waits_for_health_after_socket(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        self.assertIn("[runner] waiting for host /health", text)
        self.assertIn("Host /health failed after waiting for the helper", text)

    def test_guest_local_copy_is_made_writable_before_running(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        i_copy = text.find('/usr/bin/ditto "\\$RO_VOL" "\\$INPUT_DIR"')
        i_writable = text.find('/bin/chmod -R u+w "\\$INPUT_DIR"')
        i_cd = text.find('cd "\\$INPUT_DIR"')
        self.assertNotEqual(i_copy, -1, "expected guest-local input copy")
        self.assertNotEqual(i_writable, -1, "expected guest-local write-bit normalization")
        self.assertNotEqual(i_cd, -1, "expected guest-local working directory")
        self.assertLess(i_copy, i_writable)
        self.assertLess(i_writable, i_cd)

    def test_kept_running_refresh_restores_guest_write_bits(self) -> None:
        text = SKILL_MD.read_text(encoding="utf-8")
        i_refresh = text.find('rsync -a --delete "/Volumes/My Shared Files/<ro-leaf>/"')
        i_writable = text.find(
            '/bin/chmod -R u+w "/Users/Shared/ghostvm-safe-testing/<run-id>/input"',
            i_refresh,
        )
        self.assertNotEqual(i_refresh, -1, "expected kept-running refresh guidance")
        self.assertNotEqual(
            i_writable,
            -1,
            "kept-running refresh must restore guest-local owner write bits",
        )
        self.assertLess(i_refresh, i_writable)

    def test_restore_failure_is_not_silently_marked_restored(self) -> None:
        text = SAFE_TEST_SH.read_text(encoding="utf-8")
        self.assertIn('if python3 "$GUARD_PY" restore --state "$AUTOMATION_STATE"', text)
        self.assertIn('say "[runner] error: failed to restore automation state', text)
        self.assertNotIn("warning: failed to restore automation state", text)


if __name__ == "__main__":
    unittest.main()
