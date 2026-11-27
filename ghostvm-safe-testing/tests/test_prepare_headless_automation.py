from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ghostvm_prepare_headless_automation.sh"


class TestPrepareHeadlessAutomationScript(unittest.TestCase):
    def test_system_bash_prepares_python_candidate_with_empty_or_repeated_options(self) -> None:
        # Use the real preparation and snapshot selection code, but do not mount a disk or start a VM.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "Dev.GhostVM"
            bundle.mkdir()
            intended = {
                "networkConfig": {"mode": "bridged", "bridgeInterfaceIdentifier": "en0"},
                "portForwards": [{"hostPort": 4444, "guestPort": 44}],
                "sharedFolders": [{"path": str(root / "persistent"), "readOnly": True}],
            }
            config = bundle / "config.json"
            config.write_text(json.dumps(intended))
            script = root / SCRIPT.name
            shutil.copyfile(SCRIPT, script)
            shutil.copyfile(SCRIPT.with_name("ghostvm_snapshots.sh"), root / "ghostvm_snapshots.sh")
            log = root / "calls.jsonl"
            fake = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
name, args = Path(sys.argv[0]).name, sys.argv[1:]
with Path(os.environ['CALLS']).open('a') as out:
    print(json.dumps([name, *args]), file=out)
if name == 'vmctl':
    up = Path(os.environ['CALLS']).with_suffix('.running')
    if args[0] == 'socket':
        if not up.exists(): sys.exit(1)
        print('fake.sock')
    elif args[0] == 'start':
        up.touch()
        until = time.monotonic() + 15
        while up.exists() and time.monotonic() < until: time.sleep(0.05)
    elif args[0] == 'stop': up.unlink(missing_ok=True)
    elif args[0] == 'snapshot' and args[2] == 'create':
        (Path(args[1])/args[3]).write_bytes((Path(args[1])/'config.json').read_bytes())
elif name == 'hdiutil': sys.exit(1)
elif name == 'ghostvm_exec.sh' and '/usr/bin/dns-sd' in args:
    if os.environ.get('FAIL_BROWSE'): sys.exit(1)
    print('ghosttools-browse-ran')
elif name == 'ghostvm_automation_guard.py':
    state = Path(args[args.index('--state')+1])
    config = Path(os.environ['CONFIG'])
    if args[0] == 'apply':
        state.write_bytes(config.read_bytes())
        config.write_text(json.dumps({'networkConfig': {'mode':'nat'}, 'portForwards':[], 'sharedFolders':[]}))
    else:
        if os.environ.get('FAIL_RESTORE'): sys.exit(1)
        config.write_bytes(state.read_bytes())
        state.unlink()
"""
            for name in (
                "vmctl",
                "hdiutil",
                "ghostvm_guest_privacy_seed.py",
                "ghostvm_guest_tune_automation.py",
                "ghostvm_automation_guard.py",
                "ghostvm_exec.sh",
                "ghostvm_remote_exec.py",
                "ghostvm_guest_bootstrap_xcode_ui_testing.sh",
                "ghostvm_guest_ready.sh",
            ):
                tool = root / name
                tool.write_text(fake)
                tool.chmod(0o755)
            env = os.environ | {
                "PATH": f"{root}:{os.environ['PATH']}",
                "TMPDIR": td,
                "CALLS": str(log),
                "CONFIG": str(config),
            }
            interpreter = "/Guest Tools/Python/bin/python3"
            for extra in (
                [],
                [
                    "--cidr",
                    "192.0.2.0/24",
                    "--user",
                    "one user",
                    "--user",
                    "two",
                    "--tcc-client",
                    "/Guest Tools/App",
                ],
                ["--xcode-ui-testing"],
            ):
                log.write_text("")
                result = subprocess.run(
                    [
                        "/bin/bash",
                        str(script),
                        "--bundle",
                        str(bundle),
                        "--snapshot",
                        "candidate",
                        "--verify-python-local-network",
                        interpreter,
                        *extra,
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads((bundle / "candidate").read_bytes()), intended)
                self.assertEqual(json.loads(config.read_bytes()), intended)
                calls = [json.loads(line) for line in log.read_text().splitlines()]
                seed = next(
                    args for name, *args in calls if name == "ghostvm_guest_privacy_seed.py"
                )
                pos = seed.index("--bundle")
                self.assertEqual(seed[pos + 1], str(bundle))
                expected = (
                    [*extra, "--xcode-app", "/Applications/Xcode.app"]
                    if "--xcode-ui-testing" in extra
                    else extra
                )
                self.assertEqual(seed[:pos] + seed[pos + 2 :], expected)
                tune = next(
                    args for name, *args in calls if name == "ghostvm_guest_tune_automation.py"
                )
                self.assertEqual(
                    [tune[i + 1] for i, v in enumerate(tune) if v == "--user"],
                    [extra[i + 1] for i, v in enumerate(extra) if v == "--user"],
                )
                ready = [
                    "ghostvm_guest_ready.sh",
                    "--bundle",
                    str(bundle),
                    "--python",
                    interpreter,
                    "--python-network-only",
                ]
                self.assertLess(
                    calls.index(ready),
                    calls.index(["vmctl", "snapshot", str(bundle), "create", "candidate"]),
                )

            blocked = subprocess.run(
                [
                    "/bin/bash",
                    str(script),
                    "--bundle",
                    str(bundle),
                    "--snapshot",
                    "blocked",
                    "--verify-python-local-network",
                    interpreter,
                ],
                env=env | {"FAIL_RESTORE": "1"},
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("could not restore", blocked.stderr)
            self.assertFalse((bundle / "blocked").exists())

            config.write_text(
                json.dumps(intended)
            )  # Start the next case from its own restored clone.
            prime = [
                "/bin/bash",
                str(script),
                "--bundle",
                str(bundle),
                "--prime-ghosttools-local-network",
                "--skip-local-network",
                "--skip-tcc",
                "--skip-safari-js-apple-events",
                "--skip-automation-tuning",
            ]
            for fail in ("", "1"):
                log.write_text("")
                result = subprocess.run(
                    prime,
                    env=env | {"FAIL_BROWSE": fail},
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode == 0, not fail, result.stderr)
                calls = [json.loads(line) for line in log.read_text().splitlines()]
                (browse,) = [c for c in calls if c[0] == "ghostvm_exec.sh"]
                self.assertEqual(
                    browse[-4:], ["/usr/bin/dns-sd", "-B", "_services._dns-sd._udp", "local."]
                )
                self.assertLess(
                    calls.index(browse),
                    calls.index(["vmctl", "stop", str(bundle)], calls.index(browse)),
                )
                self.assertFalse(
                    any(c[0] == "ghostvm_guest_ready.sh" or "create" in c for c in calls)
                )
                self.assertEqual(json.loads(config.read_bytes()), intended)
                if not fail:
                    self.assertIn("not a permission or readiness check", result.stderr)

    def test_help_includes_offline_seed_flags(self) -> None:
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("offline guest-disk seeding", proc.stdout)
        self.assertIn("--replace-snapshot", proc.stdout)
        self.assertIn("fails without deleting it", proc.stdout)
        self.assertIn("--appleevent-target", proc.stdout)
        self.assertIn("--tcc-client", proc.stdout)
        self.assertIn("--tcc-service", proc.stdout)
        self.assertIn("--skip-safari-js-apple-events", proc.stdout)
        self.assertIn("--verify-python-local-network", proc.stdout)
        self.assertIn("--xcode-ui-testing", proc.stdout)
        self.assertIn("Xcode Helper.app", proc.stdout)
        self.assertIn("xcrun", proc.stdout)
        self.assertIn("automationmodetool", proc.stdout)
        self.assertIn("GHOSTVM_GUEST_SUDO_PASSWORD", proc.stdout)

    def test_ambiguous_network_priming_stops_before_any_vm_operation(self) -> None:
        proc = subprocess.run(
            [
                "bash",
                str(SCRIPT),
                "--bundle",
                "/nonexistent/Dev.GhostVM",
                "--snapshot",
                "untouched",
                "--replace-snapshot",
                "--prime-local-network",
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("dns-sd under GhostTools, not Python.app; no VM changes made", proc.stderr)
        self.assertIn("--prime-ghosttools-local-network", proc.stderr)
        self.assertNotIn("[prep]", proc.stderr)

    def test_shell_priming_cannot_be_a_python_gate_or_snapshot_verdict(self) -> None:
        for flags in (
            ["--verify-python-local-network", "/usr/bin/python3"],
            ["--snapshot", "candidate"],
            ["--replace-snapshot"],
        ):
            result = subprocess.run(
                [
                    "/bin/bash",
                    str(SCRIPT),
                    "--vm",
                    "untouched",
                    *flags,
                    "--prime-ghosttools-local-network",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("interactive GhostTools browse only", result.stderr)
            self.assertNotIn("[prep]", result.stderr)

    def test_python_preparation_is_candidate_only_before_vm_contact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "Dev.GhostVM"
            target = bundle / "snapshots" / "automation-ready"
            target.mkdir(parents=True)
            sentinel = target / "original"
            sentinel.write_text("published")
            calls = root / "calls"
            vmctl = root / "vmctl"
            vmctl.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >>"$CALLS"\nexit 1\n')
            vmctl.chmod(0o755)
            env = {**os.environ, "PATH": f"{root}:{os.environ['PATH']}", "CALLS": str(calls)}
            python = ["--verify-python-local-network", "/Guest/Python/bin/python3"]
            for flags in ([*python, "--replace-snapshot"], ["--replace-snapshot", *python]):
                with self.subTest(flags=flags):
                    proc = subprocess.run(
                        [
                            "/bin/bash",
                            str(SCRIPT),
                            "--bundle",
                            str(bundle),
                            "--snapshot",
                            target.name,
                            *flags,
                        ],
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(proc.returncode, 1)
                    self.assertIn("candidate-only", proc.stderr)
                    self.assertIn("cold", proc.stderr)
                    self.assertFalse(
                        calls.exists(), "even listing snapshots is too late for this check"
                    )
                    self.assertEqual(sentinel.read_text(), "published")

    def test_python_network_verification_requires_guest_interpreter_path(self) -> None:
        for args in ([], ["python3"]):
            result = subprocess.run(
                ["bash", str(SCRIPT), "--verify-python-local-network", *args],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("absolute guest interpreter path", result.stderr)

    def test_offline_seed_happens_before_vm_start(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        i_seed = text.find("[prep] applying offline guest-disk seed")
        i_start = text.find("[prep] starting VM via GhostVMHelper (background)")
        self.assertNotEqual(i_seed, -1, "expected offline seed marker")
        self.assertNotEqual(i_start, -1, "expected VM start marker")
        self.assertLess(i_seed, i_start)

    def test_guard_applies_before_vm_start_and_snapshot_create(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("apply_automation_guard\nSTARTED_BY_SCRIPT=1", text)
        self.assertIn('apply_automation_guard\n    create_snapshot "$SNAPSHOT_NAME"', text)

    def test_snapshot_replacement_requires_explicit_flag(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        i_guard = text.find("REPLACE_SNAPSHOT -eq 1")
        i_delete = text.find("[prep] deleting existing snapshot:")
        i_create = text.find("[prep] creating snapshot:")
        self.assertNotEqual(i_guard, -1, "expected replacement flag guard")
        self.assertNotEqual(i_delete, -1, "expected snapshot delete marker")
        self.assertNotEqual(i_create, -1, "expected snapshot create marker")
        self.assertLess(i_guard, i_delete)
        self.assertLess(i_delete, i_create)
        self.assertIn("already exists. Choose a new --snapshot name", text)

    def test_target_snapshot_preflight_happens_before_stopping_vm(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        i_preflight = text.find('preflight_target_snapshot "$SNAPSHOT_NAME"')
        i_stop = text.find("stop_vm_if_running", i_preflight)
        self.assertNotEqual(i_preflight, -1, "expected target snapshot preflight")
        self.assertNotEqual(i_stop, -1, "expected VM stop after preflight")
        self.assertLess(i_preflight, i_stop)

    def test_existing_snapshot_fails_before_stop_without_replace_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "Dev.GhostVM"
            bundle.mkdir()

            calls = root / "vmctl.calls"
            bin_dir = root / "bin"
            bin_dir.mkdir()
            vmctl = bin_dir / "vmctl"
            vmctl.write_text(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'printf "%s\\n" "$*" >>"${GHOSTVM_TEST_CALLS:?}"\n'
                "if [[ ${1:-} == snapshot && ${3:-} == list ]]; then\n"
                "  printf '%s\\n' automation-ready\n"
                "  exit 0\n"
                "fi\n"
                "if [[ ${1:-} == socket ]]; then\n"
                "  exit 1\n"
                "fi\n"
                "exit 0\n",
                encoding="utf-8",
            )
            vmctl.chmod(0o755)

            env = dict(os.environ)
            env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
            env["GHOSTVM_TEST_CALLS"] = str(calls)

            proc = subprocess.run(
                [
                    "bash",
                    str(SCRIPT),
                    "--bundle",
                    str(bundle),
                    "--snapshot",
                    "automation-ready",
                ],
                env=env,
                capture_output=True,
                text=True,
            )

            self.assertEqual(proc.returncode, 1)
            self.assertIn("already exists", proc.stderr)

            recorded = calls.read_text(encoding="utf-8")
            self.assertIn("snapshot", recorded)
            self.assertIn("list", recorded)
            self.assertNotIn("delete", recorded)
            self.assertNotIn("stop", recorded)

    def test_waits_for_host_health_after_socket(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("[prep] waiting for host /health", text)
        self.assertIn("Host /health failed after waiting for the helper", text)

    def test_xcode_ui_testing_forces_bootstrap_before_snapshot(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        guard = 'PRIME_GHOSTTOOLS_NETWORK -eq 0 && -z "$PYTHON_NETWORK_INTERPRETER" && $XCODE_UI_TESTING -eq 0'
        self.assertIn(guard, text)
        i_bootstrap = text.find("run_xcode_ui_testing_bootstrap")
        i_stop = text.find("[prep] stopping VM (snapshot requires stopped VM)")
        self.assertNotEqual(i_bootstrap, -1, "expected Xcode UI testing bootstrap")
        self.assertNotEqual(i_stop, -1, "expected snapshot stop marker")
        self.assertLess(i_bootstrap, i_stop)


if __name__ == "__main__":
    unittest.main()
