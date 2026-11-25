"""Guest-only Local Network rehearsal for the selected framework Python.app."""

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Launch Services must start the app. A GhostTools child tests a different principal.
ECHO = """
import json, os, secrets, socket, sys
from pathlib import Path

result = {"prefix": sys.base_prefix}
try:
    group = "239.255.77.77"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rx, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
        rx.bind((group, 0))
        rx.settimeout(2)
        tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 0)
        tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        tx.connect(rx.getsockname())
        interface = socket.inet_aton(tx.getsockname()[0])
        rx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(group) + interface)
        nonce = secrets.token_bytes(16)
        tx.send(nonce)
        if rx.recv(256) != nonce:
            raise ValueError("did not receive this probe's datagram")
except (OSError, ValueError) as exc:
    result["error"] = str(exc)
out = Path(sys.argv[1])
tmp = out.with_suffix(".tmp")
tmp.write_text(json.dumps(result))
os.replace(tmp, out)
"""


def main() -> None:
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise SystemExit("Run in the disposable macOS guest as its logged-in GUI user, not root")
    prefix = Path(sys.base_prefix).resolve()
    app = prefix / "Resources/Python.app"
    if not app.is_dir():
        raise SystemExit(
            f"No framework Python.app under {prefix}; rehearse the job's actual launcher instead"
        )
    with (app / "Contents/Info.plist").open("rb") as stream:
        identifier = plistlib.load(stream)["CFBundleIdentifier"]
    print(f"Guest Python {sys.version.split()[0]}: {app} ({identifier})", flush=True)
    with tempfile.TemporaryDirectory(prefix="ghostvm-python-lan-") as tmp:
        report = Path(tmp) / "result.json"
        subprocess.run(
            ["/usr/bin/open", "-n", "-g", "-a", str(app), "--args", "-I", "-c", ECHO, str(report)],
            check=True,
            timeout=10,
        )
        deadline = time.monotonic() + 12
        while not report.exists():
            if time.monotonic() >= deadline:
                raise SystemExit(
                    "No result from Python.app; inspect the guest console and Python alert"
                )
            time.sleep(0.1)
        result = json.loads(report.read_text())
    if Path(result["prefix"]).resolve() != prefix:
        raise SystemExit(f"Launch Services selected a different Python: {result['prefix']}")
    if "error" in result:
        raise SystemExit(
            f"Local Network echo failed: {result['error']}; check the guest alert, interface and permission"
        )
    print("Python.app Local Network echo OK (own nonce, multicast TTL 0)")


if __name__ == "__main__":
    main()
