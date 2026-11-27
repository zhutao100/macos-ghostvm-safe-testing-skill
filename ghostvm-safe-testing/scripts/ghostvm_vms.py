#!/usr/bin/env python3
"""List prepared VM targets, or print one target's connection details."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

INVENTORY = Path(__file__).resolve().parents[1] / "config/local-vms.json"
REQUIRED = ("name", "bundle_path", "snapshot")
OPTIONAL = (
    "macos",
    "build",
    "guest_user",
    "guest_uid",
    "ghostvm_app",
    "disk_format",
    "xcode",
    "xcode_ui",
    "python",
    "python_path",
    "python_app_network",
    "ghosttools_shell_network",
)


def load_inventory(path: Path) -> dict[str, dict[str, str | int]]:
    rows = json.loads(path.read_text(encoding="utf-8"))["vms"]
    if not isinstance(rows, list):
        raise ValueError("'vms' must be a list")
    targets = {}
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not all(
            isinstance(row.get(key), str) and row[key] for key in REQUIRED
        ):
            raise ValueError(f"target {index} needs nonempty {', '.join(REQUIRED)}")
        name = row["name"]
        if name in targets:
            raise ValueError(f"duplicate target {name!r}")
        target = {key: row[key] for key in REQUIRED}
        target.update(
            (key, row[key])
            for key in OPTIONAL
            if key in row and isinstance(row[key], int if key == "guest_uid" else str)
        )
        for key in ("bundle_path", "ghostvm_app"):
            if key in target:
                location = Path(target[key]).expanduser()
                if not location.is_absolute():
                    raise ValueError(f"{name!r}: {key} must be an absolute or home-relative path")
                target[key] = str(location)
        targets[name] = target
    return targets


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?", help="print only this target as JSON")
    args = parser.parse_args()
    try:
        targets = load_inventory(INVENTORY)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        parser.exit(
            1,
            f"Cannot read {INVENTORY}: {exc}\n"
            "Use config/local-vms.example.json as the template, or use vmctl list.\n",
        )
    if args.name is not None:
        if args.name not in targets:
            parser.exit(1, f"Unknown VM {args.name!r}. Run without a name to list targets.\n")
        print(json.dumps(targets[args.name], indent=2))
        return 0

    print("VM\tmacOS\tSnapshot\tXcode UI\tPython\tLAN (app/shell)\tRuntime")
    for target in targets.values():
        app = target.get("python_app_network", "-")
        shell = target.get("ghosttools_shell_network", "-")
        runtime = target.get("ghostvm_app")
        print(
            target["name"],
            target.get("macos", "-"),
            target["snapshot"],
            target.get("xcode_ui", "-"),
            target.get("python", "-"),
            f"{app}/{shell}",
            Path(runtime).name if runtime else "default",
            sep="\t",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
