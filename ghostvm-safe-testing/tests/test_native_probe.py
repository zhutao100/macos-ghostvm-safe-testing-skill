from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/guest_native_probe.py"
spec = importlib.util.spec_from_file_location("native_probe", SCRIPT)
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class NativeProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.receipt = self.root / "receipt"

    def test_semantic_evidence_and_service_errors_remain_distinct(self):
        for receipt, code, status in (
            ({"verified": "native_read"}, 0, "native_read"),
            ({"verified": "action_readback"}, 0, "action_readback"),
            ({"verified": "native_read"}, 9, "command_failed"),
            ({"verified": "discovery"}, 0, "discovery_only"),
            ({"verified": "discovery", "error": "unknown"}, 0, "invalid_receipt"),
            ({"error": "-10000: Sender process is not authenticated"}, 0, "sender_rejected"),
            ({"osstatus": -10000}, 0, "native_error"),
            ({"osstatus": -609}, 1, "native_error"),
            ({"osstatus": -1743}, 0, "automation_denied"),
            ({"error": "Not authorized to send Apple events to Finder"}, 1, "automation_denied"),
            ({"error": "Approval denied via MCP elicitation"}, 0, "approval_denied"),
            ({"error": "Permission request canceled for target"}, 0, "approval_cancelled"),
            ({"error": "Accessibility permission is required"}, 1, "accessibility_required"),
            ({"error": "Screen recording permission is required"}, 1, "screen_recording_required"),
            ({"error": "invalid configuration: unknown field 'version'"}, 0, "config_mismatch"),
            ({"error": "Runtime app is missing"}, 0, "runtime_missing"),
        ):
            with self.subTest(receipt=receipt, code=code):
                self.receipt.write_text(json.dumps(receipt))
                self.assertEqual(probe.verdict(self.receipt, code)[0], status)

    def test_only_read_a_bounded_regular_receipt(self):
        self.assertEqual(probe.verdict(self.receipt, 0)[0], "missing_receipt")
        self.assertEqual(probe.verdict(self.receipt, 7)[0], "command_failed")
        for raw in (b"", b"x" * 8193, b'{"osstatus":true}', b"[]"):
            self.receipt.write_bytes(raw)
            self.assertEqual(probe.verdict(self.receipt, 0)[0], "invalid_receipt")
        other = self.receipt.rename(self.root / "private")
        self.receipt.symlink_to(other)
        self.assertEqual(probe.verdict(self.receipt, 0)[0], "invalid_receipt")
        self.receipt.unlink()
        os.mkfifo(self.receipt)
        self.assertEqual(probe.verdict(self.receipt, 0)[0], "invalid_receipt")

    def test_report_does_not_attribute_concurrent_windows_or_export_error_text(self):
        work = self.root / "input with ' and $"
        work.mkdir()
        artifacts = self.root / "export"
        artifacts.mkdir()
        sample = {"console": "unlocked", "panel_owners": ["CoreServicesUIAgent", "SecurityAgent"]}

        def submit(argv, **kwargs):
            script = Path(argv[-1])
            self.assertEqual(argv, ["/usr/bin/open", "-b", "com.apple.Terminal", str(script)])
            self.assertFalse(script.is_relative_to(artifacts))
            (script.parent / "started").touch()
            (script.parent / "receipt.json").write_text('{"error":"private diagnostic text"}')
            (script.parent / "exit").write_text("0\n")
            return Mock(poll=lambda: 0)

        with (
            patch.object(Path, "cwd", return_value=work),
            patch.object(
                probe,
                "observe_console",
                side_effect=[sample, {"console": "unlocked", "panel_owners": []}],
            ),
            patch.object(subprocess, "Popen", side_effect=submit) as launch,
        ):
            self.assertEqual(probe.supervise("terminal", "private fixture", artifacts), 1)
            launch.assert_called_once()
        probe.finish(self.root, "terminal", "failed")
        text = (self.root / "native_result.json").read_text()
        report = json.loads(text)["observation"]
        self.assertEqual(report["status"], "native_error")
        self.assertEqual(report["before"], sample)
        self.assertEqual(report["last"]["panel_owners"], [])
        self.assertEqual(report["panel_owners_seen"], sample["panel_owners"])
        self.assertTrue(report["started"])
        self.assertNotIn("private", text)

    def test_locked_terminal_is_not_launched_and_missing_observer_is_not_clear(self):
        sample = {"console": "locked", "panel_owners": None}
        with (
            patch.object(Path, "cwd", return_value=self.root / "input"),
            patch.object(probe, "observe_console", return_value=sample),
            patch.object(subprocess, "Popen") as launch,
        ):
            self.assertEqual(probe.supervise("terminal", ":", self.root / "artifacts"), 1)
            launch.assert_not_called()
        report = json.loads((self.root / "native_observation.json").read_text())
        self.assertEqual((report["status"], report["started"]), ("console_unavailable", False))
        with patch.object(
            subprocess, "check_output", side_effect=subprocess.TimeoutExpired("os", 3)
        ):
            unknown = probe.observe_console()
        self.assertEqual(unknown, {"console": "unknown", "panel_owners": None})
        self.assertIn("Observer incomplete", probe.pending_action(unknown))

    def test_physical_host_rejected_before_workload_or_console_probe(self):
        with (
            patch.object(sys, "argv", [str(SCRIPT), "run", "terminal", "/unused"]),
            patch.object(sys, "platform", "darwin"),
            patch.object(os, "getuid", return_value=501),
            patch.object(subprocess, "check_output", return_value="Mac16,5\n"),
            patch.object(probe, "supervise") as supervise,
            patch("sys.stderr"),
            self.assertRaises(SystemExit) as rejection,
        ):
            probe.main()
        self.assertEqual(rejection.exception.code, 125)
        supervise.assert_not_called()
