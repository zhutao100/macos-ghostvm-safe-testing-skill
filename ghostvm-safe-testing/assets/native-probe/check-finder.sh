#!/bin/bash
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    printf '%s\n' 'check-finder.sh workspace|apple-event (inside a guest --native-probe job)'
    exit 0
fi
: "${GHOSTVM_NATIVE_RESULT:?Use ghostvm_safe_test.sh --native-probe in a disposable guest}"
[[ $(/usr/sbin/sysctl -n hw.model) == VirtualMac* ]] || exit 2

case "${1:-}" in
    workspace)
        # Read the running Finder's identity without sending it an Apple Event.
        answer=$(/usr/bin/osascript -l JavaScript -e '
            ObjC.import("AppKit");
            var apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier("com.apple.finder");
            apps.count && ObjC.unwrap(apps.firstObject.bundleIdentifier) === "com.apple.finder" ? "found" : "missing";
        ')
        [[ $answer == found ]] || exit 1
        printf '%s\n' '{"verified":"native_read"}' >"$GHOSTVM_NATIVE_RESULT"
        ;;
    apple-event)
        # Ask Finder for real data, not a launch acknowledgement. No disk names leave Finder.
        /usr/bin/osascript >"$GHOSTVM_NATIVE_RESULT" <<'APPLESCRIPT'
try
    tell application id "com.apple.finder" to set diskCount to count of disks
    if diskCount > 0 then return "{\"verified\":\"native_read\"}"
    return "{\"error\":\"No Finder disks returned\"}"
on error number n
    return "{\"osstatus\":" & (n as text) & "}"
end try
APPLESCRIPT
        ;;
    *) exit 2 ;;
esac
