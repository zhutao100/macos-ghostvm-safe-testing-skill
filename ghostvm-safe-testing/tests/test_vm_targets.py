from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class TestVMTargets(unittest.TestCase):
    def test_inventory_lists_and_selects_only_workload_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "config").mkdir()
            (root / "scripts").mkdir()
            script = root / "scripts/ghostvm_vms.py"
            shutil.copyfile(SCRIPTS / script.name, script)
            inventory = root / "config/local-vms.json"
            first = {
                "name": "stable",
                "bundle_path": "~/VMs/Stable Guest.GhostVM",
                "snapshot": "prepared",
                "macos": "26.7.2",
                "xcode_ui": "passed",
                "python_app_network": "passed_cold",
                "ghosttools_shell_network": "failed_cold",
                "guest": {"password": "do-not-print"},
            }
            second = {"name": "alternate", "bundle_path": "/VMs/Other.GhostVM", "snapshot": "other"}
            inventory.write_text(json.dumps({"vms": [first, second]}))

            def run(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, script, *args],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

            summary = run()
            self.assertEqual(summary.returncode, 0, summary.stderr)
            self.assertIn("passed_cold/failed_cold", summary.stdout)
            self.assertNotIn("bundle_path", summary.stdout)
            self.assertIn("alternate", summary.stdout)
            selected = run("stable")
            self.assertEqual(selected.returncode, 0, selected.stderr)
            expected = {key: value for key, value in first.items() if key != "guest"}
            expected["bundle_path"] = str(Path(first["bundle_path"]).expanduser())
            self.assertEqual(json.loads(selected.stdout), expected)
            self.assertNotIn("do-not-print", selected.stdout)
            self.assertIn("Unknown VM", run("missing").stderr)

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS cp -cR")
    def test_clone_preserves_source_and_cleans_up_if_snapshot_creation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source = root / "Source Guest.GhostVM"
            selected = source / "Snapshots/prepared"
            selected.mkdir(parents=True)
            (selected / "config.json").write_text("{}")
            (selected / "disk.img").write_text("checkpoint disk")
            (source / "disk.img").write_text("current disk")
            calls = root / "calls"
            vmctl = root / "vmctl"
            vmctl.write_text("""#!/bin/bash
printf '%s\\n' "$*" >> "$CALLS"
case "$1" in
  --help|discard-suspend) : ;;
  status) echo "State: $SOURCE_STATE" ;;
  snapshot) exit "$CREATE_RC" ;;
  *) exit 1 ;;
esac
""")
            vmctl.chmod(0o755)

            for state, create_rc in [("running", 0), ("stopped", 1), ("suspended", 0)]:
                with self.subTest(state=state, create_rc=create_rc):
                    calls.write_text("")
                    result = subprocess.run(
                        ["/bin/bash", SCRIPTS / "ghostvm_clone_snapshot.sh", source, "prepared"],
                        env=os.environ
                        | {
                            "PATH": f"{root}:{os.environ['PATH']}",
                            "CALLS": str(calls),
                            "SOURCE_STATE": state,
                            "CREATE_RC": str(create_rc),
                        },
                        capture_output=True,
                        text=True,
                        timeout=6,
                    )
                    self.assertEqual((source / "disk.img").read_text(), "current disk")
                    history = calls.read_text().splitlines()
                    self.assertEqual(history[:2], ["--help", f"status {source}"])
                    clones = list(root.glob("Source Guest-test-*.GhostVM"))
                    if state == "running":
                        self.assertEqual(len(history), 2)
                        self.assertIn("will not stop it", result.stderr)
                    elif create_rc:
                        self.assertEqual(len(history), 4)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        clone = Path(result.stdout.rstrip("\n"))
                        self.assertEqual(clones, [clone])
                        self.assertEqual((clone / "disk.img").read_text(), "checkpoint disk")
                        self.assertEqual(
                            history[2:],
                            [
                                f"discard-suspend {clone}",
                                f"snapshot {clone} create prepared",
                            ],
                        )
                        continue
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(clones, [])
