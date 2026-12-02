// Run with osascript -l JavaScript in the guest. Do not request access or read window titles.
ObjC.import("CoreGraphics");

function consoleState() {
    var ref = $.CGSessionCopyCurrentDictionary();
    if (!ref) return "unknown";
    var session = ObjC.deepUnwrap(ObjC.castRefToObject(ref));
    if (!session || !session.kCGSessionLoginDoneKey || !session.kCGSSessionOnConsoleKey)
        return "no-console-session";
    var locked = session.CGSSessionScreenIsLocked;
    if (locked === true || locked === 1) return "locked";
    if (locked === undefined || locked === false || locked === 0) return "unlocked";
    return "unknown";
}

function panelOwners() {
    var ref = $.CGWindowListCopyWindowInfo($.kCGWindowListOptionOnScreenOnly, 0);
    if (!ref) return null;
    var windows = ObjC.castRefToObject(ref);
    var known = ["CoreServicesUIAgent", "UserNotificationCenter", "SecurityAgent", "Setup Assistant"];
    var seen = [];
    var readable = false;
    for (var i = 0; i < windows.count; i++) {
        var owner = ObjC.unwrap(windows.objectAtIndex(i).objectForKey("kCGWindowOwnerName"));
        if (typeof owner !== "string") continue;
        readable = true;
        if (known.indexOf(owner) !== -1 && seen.indexOf(owner) === -1) seen.push(owner);
    }
    return readable ? seen.sort() : null;
}

function run(argv) {
    var console = "unknown";
    try { console = consoleState(); } catch (_) {}
    if (argv[0] === "session") return console;
    var owners = null;
    try { owners = panelOwners(); } catch (_) {}
    return JSON.stringify({console: console, panel_owners: owners});
}
