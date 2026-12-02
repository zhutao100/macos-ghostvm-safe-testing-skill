#!/usr/bin/env python3
"""Fingerprint a macOS app without opening it; compare scoped profile samples inside a guest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO


def sha256(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def identity(app: Path, members: list[str]) -> dict:
    app = app.resolve(strict=True)
    with (app / "Contents/Info.plist").open("rb") as plist:
        info = plistlib.load(plist)
    main = "Contents/MacOS/" + info["CFBundleExecutable"]
    files: dict[str, str | None] = {}
    for name in sorted({main, *members}):
        path = (app / name).resolve()
        if Path(name).is_absolute() or ".." in Path(name).parts or not path.is_relative_to(app):
            raise ValueError(f"expected a bundle-relative member: {name}")
        if not path.exists():
            files[name] = None
        elif path.is_file():
            with path.open("rb") as stream:
                files[name] = sha256(stream)
        else:
            raise ValueError(f"not a regular bundle member: {name}")
    return {
        "bundle_id": info.get("CFBundleIdentifier"),
        "version": info.get("CFBundleShortVersionString"),
        "build": info.get("CFBundleVersion"),
        "sha256": files,
    }


def walk_error(error: OSError) -> None:
    if not isinstance(error, FileNotFoundError):
        raise error


def snapshot(root: Path) -> dict:
    try:
        mode = root.lstat().st_mode
    except FileNotFoundError:
        return {}
    if not stat.S_ISDIR(mode):
        raise ValueError("profile must be a directory, not a file or symlink")
    rows = {".": [mode]}
    for directory, dirs, files, fd in os.fwalk(root, follow_symlinks=False, onerror=walk_error):
        relative = Path(directory).relative_to(root)
        for name in dirs + files:
            try:
                mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                row = [mode]
                if stat.S_ISLNK(mode):
                    target = os.fsencode(os.readlink(name, dir_fd=fd))
                    row.append(hashlib.sha256(target).hexdigest())
                elif stat.S_ISREG(mode):
                    # The app may replace a file with a link or FIFO between stat and open.
                    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
                        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                            raise ValueError(
                                f"file type changed during sampling: {relative / name}"
                            )
                        row.append(sha256(stream))
                rows[str(relative / name)] = row
            except FileNotFoundError:
                continue
    return rows


def delta(before: dict, after: dict, paths: bool) -> dict:
    changes = {
        "created": after.keys() - before.keys(),
        "changed": {p for p in before.keys() & after.keys() if before[p] != after[p]},
        "removed": before.keys() - after.keys(),
    }
    return {key: sorted(values) if paths else len(values) for key, values in changes.items()}


def require_guest() -> None:
    if sys.platform != "darwin" or not subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", "hw.model"], text=True
    ).strip().startswith("VirtualMac"):
        raise ValueError("profile sampling requires an Apple Silicon macOS VM")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    app = cmds.add_parser(
        "identity", help="read a bundle; return nonzero for a missing member or mismatch"
    )
    app.add_argument("app", type=Path)
    selection = app.add_mutually_exclusive_group()
    selection.add_argument(
        "--member", action="append", help="additional relative file to hash (repeatable)"
    )
    selection.add_argument(
        "--expect", type=Path, help="compare the same members as this saved identity JSON"
    )
    base = cmds.add_parser(
        "baseline", help="save a private guest baseline; print only its temporary filename"
    )
    base.add_argument("profile", type=Path)
    diff = cmds.add_parser(
        "diff", help="resample the same profile and emit counts relative to baseline"
    )
    diff.add_argument("baseline", type=Path)
    diff.add_argument(
        "--paths", action="store_true", help="emit relative path lists instead of counts"
    )
    args = parser.parse_args()

    if args.command == "identity":
        expected = json.loads(args.expect.read_text()) if args.expect else None
        members = list(expected["sha256"]) if args.expect else args.member or []
        actual = identity(args.app, members)
        print(json.dumps(actual, sort_keys=True))
        if None in actual["sha256"].values() or (args.expect and expected != actual):
            print("missing bundle member or identity mismatch", file=sys.stderr)
            return 1
        return 0

    require_guest()
    if args.command == "baseline":
        root = args.profile.expanduser().absolute()
        scratch = Path("/private/tmp")
        if scratch.is_relative_to(root.resolve()) or root.resolve() == Path.home().resolve():
            raise ValueError("select an application profile, not the home or guest scratch tree")
        rows = snapshot(root)
        with tempfile.NamedTemporaryFile(
            mode="w", dir=scratch, prefix="ghostvm-baseline-", delete=False
        ) as state:
            json.dump({"profile": str(root), "entries": rows}, state)
        print(state.name)
    else:
        state = json.loads(args.baseline.read_text())
        print(json.dumps(delta(state["entries"], snapshot(Path(state["profile"])), args.paths)))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        ValueError,
        KeyError,
        plistlib.InvalidFileException,
        subprocess.CalledProcessError,
    ) as error:
        sys.exit(str(error))
