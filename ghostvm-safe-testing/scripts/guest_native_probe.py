#!/usr/bin/env python3
"""Run one native fixture under the selected guest launcher. The safe runner owns the deadline."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AUTOMATION_DENIED = (
    "automation_denied",
    "Inspect Automation for the named sender and receiver in the guest.",
)


def observe_console() -> dict:
    try:
        output = subprocess.check_output(
            [
                "/usr/bin/osascript",
                "-l",
                "JavaScript",
                Path(__file__).with_name("guest_console.js"),
            ],
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        return json.loads(output)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"console": "unknown", "panel_owners": None}


def read_object(path: Path) -> dict:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError
        raw = stream.read(8193)
        if len(raw) > 8192:
            raise ValueError
        result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError
    return result


def publish_json(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream)
        stream.write("\n")
    Path(stream.name).replace(path)


def verdict(path: Path, code: int) -> tuple[str, str]:
    """Only inspect the fixture's designated result, never its transcript or a system log."""
    try:
        result = read_object(path)
    except FileNotFoundError:
        if code:
            return (
                "command_failed",
                "Inspect the fixture in the guest; no native result was supplied.",
            )
        return (
            "missing_receipt",
            "Check the returned data for this call; process exit is not proof.",
        )
    except (OSError, ValueError, RecursionError):
        return "invalid_receipt", "Write one small JSON object from the actual call."

    if result.keys() == {"verified"}:
        proof = result["verified"]
        if code:
            return (
                "command_failed",
                "Resolve the nonzero workload exit before accepting the receipt.",
            )
        if proof in ("native_read", "action_readback"):
            return proof, "Complete only for the fixture assertion at this stage."
        if proof == "discovery":
            return "discovery_only", "Call a representative native operation and check its data."
    elif result.keys() == {"osstatus"} and type(result["osstatus"]) is int:
        if result["osstatus"] == -1743:
            return AUTOMATION_DENIED
        return (
            "native_error",
            "Inspect the actual native reply; an OSStatus alone may be ambiguous.",
        )
    elif result.keys() == {"error"} and isinstance(result["error"], str):
        message = result["error"].casefold()
        for fragment, status, action in (
            (
                "sender process is not authenticated",
                "sender_rejected",
                "Compare the same read through the supported client; this is a service reply, not an OS grant.",
            ),
            ("not authorized to send apple events", *AUTOMATION_DENIED),
            (
                "accessibility permission is required",
                "accessibility_required",
                "Inspect Accessibility for the actual client in the guest.",
            ),
            (
                "screen recording permission is required",
                "screen_recording_required",
                "Inspect Screen Recording for the actual client in the guest.",
            ),
            (
                "approval denied via",
                "approval_denied",
                "Record the app decision, not a successful read.",
            ),
            (
                "permission request canceled",
                "approval_cancelled",
                "Record the cancellation, not a successful read.",
            ),
            (
                "runtime app is missing",
                "runtime_missing",
                "Check the actual helper location and profile under this launcher.",
            ),
            (
                "invalid configuration: unknown field",
                "config_mismatch",
                "Compare the resolved executable, build and profile with the pinned input.",
            ),
        ):
            if fragment in message:
                return status, action
        return (
            "native_error",
            "Inspect the actual native reply in the guest; no specific gate was identified.",
        )
    return "invalid_receipt", "Use exactly one of verified, error or integer osstatus."


def pending_action(sample: dict) -> str:
    if sample["console"] in ("locked", "no-console-session"):
        return "Inspect the guest login session; unlock or finish onboarding there."
    if sample["panel_owners"]:
        return (
            "Inspect visible panels in the guest; match the named sender and target before acting."
        )
    if sample["console"] == "unknown" or sample["panel_owners"] is None:
        return (
            "Observer incomplete. Inspect the guest console; do not infer that prompts are clear."
        )
    return "No attributed gate. Inspect the guest and the intended launcher; do not resubmit."


def finish(directory: Path, launcher: str, reason: str) -> int:
    """Seal the host disposition separately from the last atomic guest sample."""
    status = None
    try:
        observation = read_object(directory / "native_observation.json")
        status = observation.get("status")
        if (
            observation.get("launcher") != launcher
            or not isinstance(status, str)
            or not status.isascii()
            or not status.replace("_", "").isalpha()
            or len(status) > 32
        ):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        observation = None
    complete_proof = (
        observation is not None
        and status in ("native_read", "action_readback")
        and observation.get("started") is True
        and observation.get("workload_exit") == 0
    )
    incomplete = reason in ("passed", "failed") and (
        not observation
        or status in ("awaiting_start", "running", "launch_uncertain")
        or (reason == "passed") != complete_proof
    )
    if incomplete:
        reason = "launch_uncertain"
    if reason == "deadline":
        action = "Review the last guest sample. Arrange an attended read-only check if attribution is needed."
    elif reason == "launch_uncertain":
        action = "Do not resubmit. Check for an existing result or side effect before another run."
    else:
        action = observation.get("next")
    result = {"launcher": launcher, "runner": reason, "next": action, "observation": observation}
    publish_json(directory / "native_result.json", result)
    print(
        f"[runner] native {reason}: {status if observation else 'no_observation'}; see native_result.json",
        file=sys.stderr,
    )
    return 125 if incomplete else 0


def make_job(job: Path, cwd: Path, artifacts: Path, command: str) -> Path:
    quote = shlex.quote
    script = job / "run.command"
    script.write_text(
        "#!/bin/sh\numask 077\n"
        f"cd {quote(str(job))} || exit 125\n"
        # Paths for the exit trap must remain valid after changing cwd.
        "job=$PWD\n"
        'trap \'rc=$?; printf "%s\\n" "$rc" >"$job/exit.tmp" && /bin/mv "$job/exit.tmp" "$job/exit"\' EXIT\n'
        ': >"$job/started"\n'
        'export GHOSTVM_NATIVE_RESULT="$job/receipt.json"\n'
        f"export GHOSTVM_ARTIFACT_DIR={quote(str(artifacts))}\n"
        f"cd {quote(str(cwd))} || exit 125\n"
        f"/bin/zsh -lc {quote(command)}\n"
    )
    script.chmod(0o700)
    return script


def supervise(launcher: str, command: str, artifacts: Path) -> int:
    cwd = Path.cwd()
    job = cwd.parent / "native-job"
    job.mkdir(mode=0o700)  # A safe run owns a fresh workspace. Never replay an existing job.
    script = make_job(job, cwd, artifacts, command)
    before = last = observe_console()
    report = artifacts.parent / "native_observation.json"
    previous = None
    seen: set[str] | None = None

    def publish(status: str, action: str, code: int | None = None) -> None:
        nonlocal previous, seen
        if last["panel_owners"] is not None:
            if seen is None:
                seen = set()
            seen.update(last["panel_owners"])
        sample = dict(
            launcher=launcher,
            status=status,
            next=action,
            before=before,
            last=last,
            panel_owners_seen=sorted(seen) if seen is not None else None,
            started=(job / "started").exists(),
            workload_exit=code,
        )
        if previous != sample:
            publish_json(report, sample)
            previous = sample

    if launcher == "terminal" and before["console"] in ("locked", "no-console-session"):
        publish("console_unavailable", pending_action(before))
        return 1
    publish("awaiting_start", pending_action(before))
    argv = (
        ["/usr/bin/open", "-b", "com.apple.Terminal", str(script)]
        if launcher == "terminal"
        else ["/bin/sh", str(script)]
    )
    with (job / "launcher.log").open("xb") as log:
        proc = subprocess.Popen(
            argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL
        )
        next_sample = time.monotonic() + 5
        while True:
            submitted = proc.poll()
            if (job / "exit").exists():
                code = int((job / "exit").read_text())
                status, action = verdict(job / "receipt.json", code)
                last = observe_console()
                publish(status, action, code)
                return 0 if status in ("native_read", "action_readback") else 1
            started = (job / "started").exists()
            if submitted is not None and (launcher == "ghosttools" or (submitted and not started)):
                # A local completion marker can appear between poll() and inspection.
                if (job / "exit").exists():
                    continue
                last = observe_console()
                publish(
                    "launch_uncertain",
                    "No completion marker. Stop this clone; do not replay the launch.",
                )
                return 125
            if time.monotonic() >= next_sample:
                last = observe_console()
                next_sample = time.monotonic() + 5
            publish("running" if started else "awaiting_start", pending_action(last))
            time.sleep(0.25)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    run = sub.add_parser("run", help="guest only; the safe runner owns launch and cleanup")
    run.add_argument("launcher", choices=("ghosttools", "terminal"))
    run.add_argument("command_file", type=Path)
    seal = sub.add_parser("finish", help="combine the host disposition and last guest observation")
    seal.add_argument("directory", type=Path)
    seal.add_argument("launcher", choices=("ghosttools", "terminal"))
    seal.add_argument("reason", choices=("passed", "failed", "deadline", "launch_uncertain"))
    args = parser.parse_args()
    try:
        if args.mode == "finish":
            return finish(args.directory, args.launcher, args.reason)
        if (
            sys.platform != "darwin"
            or os.getuid() == 0
            or not subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.model"], text=True)
            .strip()
            .startswith("VirtualMac")
        ):
            parser.exit(125, "Use the safe runner in a disposable macOS VM as the console user.\n")
        return supervise(
            args.launcher, args.command_file.read_text(), Path(os.environ["GHOSTVM_ARTIFACT_DIR"])
        )
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(
            f"Native fixture supervisor failed ({type(exc).__name__}); do not replay.",
            file=sys.stderr,
        )
        return 125


if __name__ == "__main__":
    raise SystemExit(main())
