from __future__ import annotations

import importlib.util
import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/guest_app_evidence.py"
spec = importlib.util.spec_from_file_location("app_evidence", SCRIPT)
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class AppEvidenceTests(unittest.TestCase):
    def test_same_version_replaced_or_missing_helper_fails_identity_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "Sample App.app"
            macos = app / "Contents/MacOS"
            macos.mkdir(parents=True)
            info = {"CFBundleVersion": "1", "CFBundleExecutable": "main"}
            (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
            (macos / "main").write_bytes(b"main")
            sidecar = macos / "helper"
            sidecar.write_bytes(b"original")
            cmd = [sys.executable, str(SCRIPT), "identity", str(app)]
            expected = Path(tmp) / "identity.json"
            expected.write_bytes(
                subprocess.check_output([*cmd, "--member", "Contents/MacOS/helper"])
            )
            self.assertIsNone(json.loads(expected.read_bytes())["bundle_id"])  # Valid for applets.
            cmd += ["--expect", str(expected)]
            self.assertEqual(subprocess.check_output(cmd), expected.read_bytes())
            sidecar.write_bytes(b"replaced")
            for missing in (False, True):
                if missing:
                    sidecar.unlink()
                result = subprocess.run(cmd, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(
                    json.loads(result.stdout)["sha256"]["Contents/MacOS/helper"] is None, missing
                )
            sidecar.symlink_to(expected)
            with self.assertRaisesRegex(ValueError, "bundle-relative"):
                probe.identity(app, ["Contents/MacOS/helper"])

    def test_profile_delta_includes_modes_and_links_but_not_referents_or_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "profile"
            absent = probe.snapshot(root)
            root.mkdir()
            self.assertEqual(
                probe.delta(absent, probe.snapshot(root), True),
                {"created": ["."], "changed": [], "removed": []},
            )
            (root / "mode").touch(mode=0o600)
            (root / "old").touch()
            (root / "data").write_bytes(b"old")
            (root / "link").symlink_to("one")
            (root / "outside").symlink_to(tmp, target_is_directory=True)
            before = probe.snapshot(root)
            (root / "data").write_bytes(b"new")
            (root / "link").unlink()
            (root / "link").symlink_to("two")
            (root / "mode").chmod(0o700)
            (root / "old").rename(root / "added")
            (Path(tmp) / "outside-write").touch()
            after = probe.snapshot(root)
            self.assertEqual(
                probe.delta(before, after, True),
                {"created": ["added"], "changed": ["data", "link", "mode"], "removed": ["old"]},
            )
            self.assertEqual(
                probe.delta(before, after, False), {"created": 1, "changed": 3, "removed": 1}
            )

    def test_guest_only_gate_rejects_physical_mac_before_baseline(self):
        with (
            patch.object(sys, "argv", [str(SCRIPT), "baseline", "/nonexistent"]),
            patch.object(sys, "platform", "darwin"),
            patch.object(subprocess, "check_output", return_value="Mac14,9\n"),
            patch.object(probe, "snapshot") as sample,
        ):
            with self.assertRaisesRegex(ValueError, "requires.*VM"):
                probe.main()
            sample.assert_not_called()
