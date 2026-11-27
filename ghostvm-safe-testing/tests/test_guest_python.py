from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ghostvm_guest_ready.sh"


class TestPythonSnapshotGate(unittest.TestCase):
    def test_cold_check_rejects_an_unselected_interpreter_before_vm_contact(self) -> None:
        self.check_interpreter_before_vm_contact("--python-network-only")

    def test_developer_network_check_requires_the_same_interpreter_before_vm_contact(self) -> None:
        self.check_interpreter_before_vm_contact(
            "--require-python-local-network",
            "--require-ghosttools-prompts-clear",
            "--require-xcode-ui-testing",
        )

    def check_interpreter_before_vm_contact(self, *profile: str) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "Guest.GhostVM"
            bundle.mkdir()
            contacted = root / "contacted"
            vmctl = root / "vmctl"
            vmctl.write_text('#!/bin/sh\ntouch "$CONTACTED"\nexit 1\n')
            vmctl.chmod(0o755)
            for selection in ([], ["--python", "python3"], ["--python", "./bin/python"]):
                with self.subTest(selection=selection):
                    contacted.unlink(missing_ok=True)
                    proc = subprocess.run(
                        [
                            "/bin/bash",
                            SCRIPT,
                            "--bundle",
                            bundle,
                            *profile,
                            *selection,
                        ],
                        env=os.environ
                        | {"PATH": f"{root}:{os.environ['PATH']}", "CONTACTED": str(contacted)},
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertFalse(
                        contacted.exists(), "vmctl was contacted without an absolute Python path"
                    )
                    self.assertIn("--python /absolute/guest/interpreter", proc.stderr)

    def test_readiness_profiles_run_only_their_checks_and_require_completed_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "Guest.GhostVM"
            bundle.mkdir()
            script = root / SCRIPT.name
            shutil.copyfile(SCRIPT, script)
            shutil.copyfile(
                SCRIPT.with_name("guest_python_local_network.py"),
                root / "guest_python_local_network.py",
            )
            mock = """#!/usr/bin/env python3
from pathlib import Path
import os,sys
name,args=Path(sys.argv[0]).name,sys.argv[1:]
root=Path(os.environ['FAKE_GUEST'])
if name=='vmctl' and args[0]=='socket': print('fixture.sock')
elif name=='uuidgen': print('test-job')
elif name=='ghostvm_exec.sh':
    cmd=args[args.index('--argv')+1]
    if cmd=='/bin/zsh':
        real=args[args.index('_')+2:]
        if real[0]=='/bin/sh': kind='clt'; msg='/Applications/Xcode.app/Contents/Developer\\nRosetta=absent'
        elif real[0] in ('python3','/fixture/python') and 'Native stdlib imports' in real[2]:
            kind='python'; msg=f'{real[0]} {real[3]} Native stdlib imports and XML/SQLite operations OK'
        elif real[0]=='/fixture/python': kind='echo'; msg='Python.app Local Network echo OK'
        elif real[0]=='/bin/zsh': kind='console'; msg='Guest console checks complete'
        elif real[0]=='/usr/bin/xcodebuild': kind='xcode'; msg='Xcode 26.4\\nBuild version 17E'
        elif real[0]=='/usr/bin/automationmodetool': kind='automation'; msg='DOES NOT REQUIRE'
        elif real[0]=='/usr/sbin/DevToolsSecurity': kind='devtools'; msg='Developer mode is currently enabled.'
        else: raise ValueError(real)
        with (root/'calls').open('a') as log: print(kind,file=log)
        bad=kind==os.environ.get('FAIL_GATE')
        (root/'report').write_text((kind+' failed' if bad else msg)+'\\nGUEST_EXIT='+str(int(bad)))
    elif cmd=='/bin/sh': print((root/'report').read_text())
"""
            for name in ("vmctl", "ghostvm_exec.sh", "uuidgen"):
                tool = root / name
                tool.write_text(mock)
                tool.chmod(0o755)
            env = os.environ | {"FAKE_GUEST": tmp, "PATH": f"{root}:{os.environ['PATH']}"}

            def run(*args, failure=""):
                (root / "calls").write_text("")
                proc = subprocess.run(
                    [
                        "/bin/bash",
                        str(script),
                        "--bundle",
                        str(bundle),
                        *args,
                    ],
                    env=env | {"FAIL_GATE": failure},
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return proc, (root / "calls").read_text().splitlines()

            default, calls = run()
            self.assertEqual(default.returncode, 0, default.stderr)
            self.assertEqual(calls, ["python", "clt"])
            self.assertIn("python3 3.0 Native stdlib imports", default.stderr)
            self.assertIn("[OPTIONAL] Rosetta not detected", default.stderr)

            bad_python, _ = run(failure="python")
            self.assertEqual(bad_python.returncode, 1, bad_python.stderr)

            no_python, calls = run("--skip-python", failure="python")
            self.assertEqual(no_python.returncode, 0, no_python.stderr)
            self.assertEqual(calls, ["clt"])

            rosetta, _ = run("--skip-python", "--require-rosetta")
            self.assertEqual(rosetta.returncode, 1, rosetta.stderr)
            self.assertIn("Rosetta missing (required)", rosetta.stderr)

            xcode, calls = run("--xcode-ui-testing", failure="console")
            self.assertEqual(xcode.returncode, 1, xcode.stderr)
            self.assertEqual(calls, ["python", "clt", "console", "xcode", "automation", "devtools"])
            self.assertIn("Requested console or system-alert checks did not pass", xcode.stderr)

            python = ("--python", "/fixture/python")
            full, calls = run(
                *python,
                "--require-python-local-network",
                "--require-ghosttools-prompts-clear",
                failure="clt",
            )
            self.assertNotEqual(full.returncode, 0)
            self.assertIn("Xcode Command Line Tools could not be verified", full.stderr)
            self.assertIn("Python.app Local Network echo OK", full.stderr)
            self.assertIn("Guest console checks complete", full.stderr)
            self.assertEqual(calls, ["python", "clt", "echo", "console"])
            self.assertIn("/fixture/python 3.0 Native stdlib imports", full.stderr)
            for failed in ("", "echo", "console"):
                proc, calls = run(*python, "--python-network-only", failure=failed)
                self.assertEqual(proc.returncode, int(bool(failed)), proc.stderr)
                self.assertEqual(calls, ["echo", "console"])


class TestGuestPython(unittest.TestCase):
    def check_program(self) -> str:
        text = SCRIPT.read_text()
        match = re.search(r"python_check=\"\$\(\s*cat <<'PY'\n(.*?)\nPY", text, re.DOTALL)
        self.assertIsNotNone(match)
        return match.group(1)

    def test_checks_functional_native_stdlib(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", self.check_program(), "3.10"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("XML/SQLite operations OK", proc.stdout)

    def test_old_version_is_a_failure(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", self.check_program(), "999.0"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("select a modern guest interpreter", proc.stderr)

    def test_broken_expat_is_a_failure(self) -> None:
        program = "import sys; sys.modules['pyexpat'] = None\n" + self.check_program()
        proc = subprocess.run(
            [sys.executable, "-c", program, "3.10"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("pyexpat", proc.stderr)

    def test_skip_python_rejects_an_explicit_requirement(self) -> None:
        proc = subprocess.run(
            ["/bin/bash", SCRIPT, "--skip-python", "--require-python", "3.13"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--skip-python cannot be combined", proc.stderr)

    def capture_function(self) -> str:
        text = SCRIPT.read_text()
        start = text.index("guest_capture()")
        return text[start : text.index("\n}\n", start) + 3]

    def stdlib_result_check(self) -> str:
        text = SCRIPT.read_text()
        start = text.index("    python_status=0")
        return text[start : text.index("\nfi\n", start)]

    def test_python_requires_success_and_functional_acknowledgement(self) -> None:
        harness = (
            "set -euo pipefail\n"
            "EXEC_SH=fake_exec\nsock_path=unused\nGUEST_PYTHON=unused\n"
            "python_check=unused\nREQUIRE_PYTHON=3.13\nmissing=0\n"
            'guest_capture() { printf "%s" "$FAKE_REPORT"; return "$FAKE_STATUS"; }\n'
            'check_ok() { :; }\ncheck_warn() { echo "$*" >&2; missing=1; }\nsay() { :; }\n'
            + self.stdlib_result_check()
            + '\nexit "$missing"\n'
        )
        acknowledgement = "Native stdlib imports and XML/SQLite operations OK"
        for report, status, expected in (
            (acknowledgement, 0, 0),
            ("", 0, 1),
            (acknowledgement, 1, 1),
            ("No completed guest result", 75, 1),
        ):
            with self.subTest(report=report, status=status):
                proc = subprocess.run(
                    ["bash", "-c", harness],
                    env={**os.environ, "FAKE_REPORT": report, "FAKE_STATUS": str(status)},
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                self.assertEqual(proc.returncode, expected, proc.stderr)
                if status == 75:
                    self.assertIn("interpreter status is unknown", proc.stderr)
                    self.assertNotIn("broken stdlib", proc.stderr)

    def test_stdlib_result_survives_lost_launch_and_poll_replies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            harness = r"""
set -eu
EXEC_SH=fake; sock_path=sock; GUEST_PYTHON='selected python'; python_check=imports; REQUIRE_PYTHON=3.14
uuidgen() { echo guest-job; }; sleep() { :; }
fake() {
    case "$7" in
        -lc)
            [[ "${11}" == 'selected python' && "${12}" == -c && "${13}" == imports && "${14}" == 3.14 ]] || exit 2
            echo launch >>"$CALLS"; echo 'Invalid response from guest (status 408)' >&2; return 1 ;;
        -c)
            if ! grep -q poll "$CALLS"; then echo poll >>"$CALLS"; return 1; fi
            echo completed >>"$CALLS"; printf 'Native stdlib imports and XML/SQLite operations OK\nGUEST_EXIT=0\n' ;;
        -rf) : ;;
        *) return 2 ;;
    esac
}
check_ok() { echo "$*"; }; check_warn() { exit 1; }; say() { :; }
""" + self.capture_function() + self.stdlib_result_check()
            proc = subprocess.run(
                ["bash", "-c", harness],
                capture_output=True,
                text=True,
                env={**os.environ, "CALLS": str(calls)},
                timeout=5,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("operations OK", proc.stdout)
            self.assertEqual(calls.read_text().splitlines(), ["launch", "poll", "completed"])

    def test_rejects_invalid_minimum_before_contacting_vm(self) -> None:
        proc = subprocess.run(
            ["bash", str(SCRIPT), "--vm", "unused", "--require-python", "3;bad"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("major.minor", proc.stderr)

    def test_local_network_requires_opt_in_guest_success_and_echo(self) -> None:
        text = SCRIPT.read_text()
        start = text.index("if [[ $REQUIRE_PYTHON_LOCAL_NETWORK -eq 1 ]]; then")
        end = text.index("\nif [[ $REQUIRE_GHOSTTOOLS_PROMPTS_CLEAR", start)
        harness = """
set -eu
EXEC_SH=fake_exec; sock_path=unused; GUEST_PYTHON=selected; missing=0
guest_capture() { echo "$REPLY"; return "$STATUS"; }
check_ok() { echo ran-echo; }; check_warn() { missing=1; }; say() { :; }
""" + text[start:end] + '\nexit "$missing"'
        ack = "Python.app Local Network echo OK (own nonce, multicast TTL 0)"
        for enabled, status, reply, success in (
            (0, 0, "", True),
            (1, 0, "", False),
            (1, 1, ack, False),
            (1, 0, ack, True),
        ):
            with self.subTest(enabled=enabled, status=status, reply=reply):
                result = subprocess.run(
                    ["bash", "-c", harness, str(SCRIPT)],
                    env={
                        **os.environ,
                        "REQUIRE_PYTHON_LOCAL_NETWORK": str(enabled),
                        "STATUS": str(status),
                        "REPLY": reply,
                    },
                    text=True,
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode == 0, success, result.stderr)
                self.assertEqual("ran-echo" in result.stdout, bool(enabled and success))

    def test_local_network_lost_ack_polls_without_relaunch(self) -> None:
        function = self.capture_function()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "calls"
            harness = r"""
set -eu
EXEC_SH=fake; sock_path=test; GUEST_PYTHON=selected
uuidgen() { echo fixture; }
fake() {
    case "$7" in
        -lc) echo launch >>"$CALLS"; return 1 ;;
        -c) echo poll >>"$CALLS"; printf 'echo received\nGUEST_EXIT=0\n' ;;
        -rf) : ;;
        *) return 1 ;;
    esac
}
""" + function + "\nguest_capture 30 selected -c fixture"
            result = subprocess.run(
                ["bash", "-c", harness, str(SCRIPT)],
                capture_output=True,
                text=True,
                env={**os.environ, "CALLS": str(log)},
                timeout=5,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "echo received")
            self.assertEqual(log.read_text().splitlines(), ["launch", "poll"])
