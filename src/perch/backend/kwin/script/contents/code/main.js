// Perch — KWin in-process bridge.
//
// Runs inside KWin (Plasma 6). Subscribes to workspace.* signals and reports
// them to the Perch Python process over D-Bus. Listens on a long-poll callback
// chain against PollCommand so Python can push commands into the JS context
// with one D-Bus round-trip of latency. While idle, the only traffic is the
// poll Python answers with a no-op at its heartbeat ceiling.
//
// JSON strings end-to-end: KWin bug 486024 makes typed variadic callDBus
// marshalling unreliable for numeric signatures (i / u). Every arg in and
// out is "s".
//
// Authoritative docs: docs/05-backend-kwin.md. Version in metadata.json
// must match the value the Python side pins.

const SVC = "io.github.milnet01.Perch";
const OBJ = "/KWin";
const IF  = "io.github.milnet01.Perch.KWin1";

const GEOMETRY_DEBOUNCE_MS = 50;
// A window with no app id yet is checked every WM_CLASS_POLL_MS and reported
// as soon as one appears, or with an empty one after WM_CLASS_RETRY_MS.
const WM_CLASS_POLL_MS = 100;
const WM_CLASS_RETRY_MS = 1000;
// How long a placed window is held at its target, and how often it is put
// back within that time. See holdGeometry.
const HOLD_MS = 500;
const HOLD_MAX_REAPPLY = 3;
// KWin runs no callback when a callDBus reply is an error (probed on
// kwin_wayland, Plasma 6, 2026-12-04), so a failed PollCommand would end the
// chain for good. If no reply comes within this long — longer than Python's
// heartbeat ceiling — poll again.
const POLL_WATCHDOG_MS = 8000;

// Perch's unique bus name, looked up once at start. Every call goes to it
// rather than to SVC, so a program that takes SVC after Perch dies hears
// nothing.
var perch = "";

function send(method, payload) {
    callDBus(perch, OBJ, IF, method, payload);
}

// KWin's QJSEngine has no setTimeout / setInterval. QTimer is the timer, and
// its signal is `timeout` — `triggered` is QAction's and is undefined here,
// so connecting to it throws (probed on kwin_wayland, Plasma 6, 2026-09-19).
// A QTimer made here belongs to the JS engine, so it is kept referenced
// until it fires or is cancelled; an unreferenced one may be collected
// before it fires.
const _pendingTimers = [];
function singleShot(ms, fn) {
    const timer = new QTimer();
    timer.interval = ms;
    timer.singleShot = true;
    timer.timeout.connect(function () {
        forgetTimer(timer);
        fn();
    });
    _pendingTimers.push(timer);
    timer.start();
    return timer;
}
function cancelTimer(timer) {
    timer.stop();
    forgetTimer(timer);
}
function forgetTimer(timer) {
    const i = _pendingTimers.indexOf(timer);
    if (i >= 0) _pendingTimers.splice(i, 1);
}

// ── Identity / serialisation ───────────────────────────────────────────────

function winId(w) {
    return w && w.internalId ? w.internalId.toString() : "";
}

function outputName(output) {
    // KWin::Output — exposes .name (QString).
    if (!output) return "";
    return output.name || "";
}

function windowTypeString(w) {
    // WindowType enum is numeric; map to the strings Perch expects.
    // Values: 0=Normal, 1=Desktop, 2=Dock, 3=Toolbar, 4=Menu, 5=Dialog,
    //         6=Override, 7=TopMenu, 8=Utility, 9=Splash, 10=DropdownMenu,
    //         11=PopupMenu, 14=ComboBox, 18=AppletPopup, others unknown.
    // A popup (a tray icon's menu, a panel applet) must read as a menu
    // whatever its type number, so Perch never moves it.
    if (w.popupWindow) return "menu";
    switch (w.windowType) {
        case 0: return "normal";
        case 1: return "desktop";
        case 2: return "dock";
        case 3: return "toolbar";
        case 4: return "menu";
        case 5: return "dialog";
        case 7: return "menu";
        case 8: return "utility";
        case 9: return "splash";
        case 10:
        case 11:
        case 14:
        case 18: return "menu";
        default: return "unknown";
    }
}

function windowStateString(w) {
    if (w.fullScreen) return "fullscreen";
    if (w.minimized) return "minimized";
    // maximizeMode: 0=restore, 1=vertical, 2=horizontal, 3=full.
    if (w.maximizeMode === 3) return "maximized";
    return "normal";
}

// Is the width or the height fixed? KWin calls a window resizeable while
// either side is free, so it says yes to a player of one fixed height.
function hasFixedSide(w) {
    const min = w.minSize, max = w.maxSize;
    return !!min && !!max &&
        (min.width >= max.width || min.height >= max.height);
}

// The app's own id. For a native Wayland window KWin puts it in both
// resourceClass and desktopFileName, and names resourceName after the program
// file, which every Python app shares. KWin has no "is Wayland" property, so
// an X11 window whose two names agree gets that name too.
function appName(w) {
    const cls = w.resourceClass || "";
    return cls && cls === w.desktopFileName ? cls : (w.resourceName || "");
}

function describeWindow(w) {
    const g = w.frameGeometry;
    const app = appName(w);
    const programName = w.resourceName || "";
    return {
        id: winId(w),
        app_id: app,
        // What Perch 2.0.2 and older sent as app_id, when it differs.
        old_app_id: programName === app ? "" : programName,
        wm_class: w.resourceClass || "",
        title: w.caption || "",
        pid: (typeof w.pid === "number") ? w.pid : 0,
        type: windowTypeString(w),
        state: windowStateString(w),
        x: g ? g.x : 0,
        y: g ? g.y : 0,
        w: g ? g.width : 0,
        h: g ? g.height : 0,
        output: outputName(w.output),
        // 0-based; KWin numbers desktops from 1. -1 = on all desktops
        // (KWin gives an empty list).
        desktop: (w.desktops && w.desktops.length > 0) ? (w.desktops[0].x11DesktopNumber - 1) : -1,
        role: w.windowRole || "",
        // A dialog's owner; "" for a top-level window.
        parent: (w.transient && w.transientFor) ? winId(w.transientFor) : "",
        // false when a side is fixed: a password prompt, a mini player. KWin's
        // property is spelled `resizeable`; `w.resizable` is undefined.
        resizable: w.resizeable !== false && !hasFixedSide(w)
    };
}

function describeOutput(output) {
    var g = output.geometry;
    return {
        name: output.name || "",
        x: g ? g.x : 0,
        y: g ? g.y : 0,
        w: g ? g.width : 0,
        h: g ? g.height : 0,
        scale: (typeof output.scale === "number") ? output.scale : 1.0,
        refresh_mhz: (typeof output.refreshRate === "number") ? Math.round(output.refreshRate * 1000) : 0
    };
}

// ── Outbound notifications ─────────────────────────────────────────────────
//
// One record per window, with one reusable timer. Until a window is announced
// (WindowAdded sent) nothing else is sent for it: WindowAdded carries the
// full snapshot. After that, geometry and property changes are coalesced:
// nothing goes out until the window has been quiet for GEOMETRY_DEBOUNCE_MS.
// A record dies with its window, timer included, so nothing is sent after
// WindowRemoved.

const _tracked = {};

function hasAppId(w) {
    return !!(w.resourceName || w.resourceClass);
}

function track(w, announced) {
    const id = winId(w);
    if (!id || _tracked[id]) return null;
    const rec = {
        w: w, id: id, announced: announced, waitedMs: 0,
        geometry: false, properties: false, timer: new QTimer()
    };
    rec.timer.singleShot = true;
    rec.timer.timeout.connect(function () { onWindowTimer(rec); });
    _tracked[id] = rec;
    function geometryChanged() { noteChange(rec, "geometry"); }
    function propertiesChanged() { noteChange(rec, "properties"); }
    if (w.frameGeometryChanged) w.frameGeometryChanged.connect(geometryChanged);
    if (w.outputChanged)        w.outputChanged.connect(geometryChanged);
    if (w.captionChanged)       w.captionChanged.connect(propertiesChanged);
    if (w.fullScreenChanged)    w.fullScreenChanged.connect(propertiesChanged);
    if (w.minimizedChanged)     w.minimizedChanged.connect(propertiesChanged);
    if (w.maximizedChanged)     w.maximizedChanged.connect(propertiesChanged);
    if (w.desktopsChanged)      w.desktopsChanged.connect(propertiesChanged);
    return rec;
}

function announce(rec) {
    rec.announced = true;
    rec.geometry = rec.properties = false;
    send("WindowAdded", JSON.stringify(describeWindow(rec.w)));
}

function onWindowAdded(w) {
    if (!w) return;
    const rec = track(w, false);
    if (!rec) return;
    // Some apps (Java Swing, a handful of Electron builds) set WM_CLASS a
    // tick after map. Wait for it, up to WM_CLASS_RETRY_MS; after that, send
    // an empty app id and let Perch fall back to title-based identity.
    if (hasAppId(w)) {
        announce(rec);
        return;
    }
    rec.timer.interval = WM_CLASS_POLL_MS;
    rec.timer.start();
}

function onWindowTimer(rec) {
    if (_tracked[rec.id] !== rec) return;
    if (!rec.announced) {
        rec.waitedMs += WM_CLASS_POLL_MS;
        if (hasAppId(rec.w) || rec.waitedMs >= WM_CLASS_RETRY_MS) {
            announce(rec);
        } else {
            rec.timer.start();
        }
        return;
    }
    const payload = JSON.stringify(describeWindow(rec.w));
    if (rec.geometry) send("WindowGeometryChanged", payload);
    if (rec.properties) send("WindowPropertiesChanged", payload);
    rec.geometry = rec.properties = false;
}

function noteChange(rec, kind) {
    if (_tracked[rec.id] !== rec || !rec.announced) return;
    rec[kind] = true;
    // Restarting the timer resets it, so a drag sends one report once the
    // window stops moving.
    rec.timer.interval = GEOMETRY_DEBOUNCE_MS;
    rec.timer.start();
}

function onWindowRemoved(w) {
    if (!w) return;
    const id = winId(w);
    releaseHold(id);
    const rec = _tracked[id];
    if (!rec) return;
    delete _tracked[id];
    rec.timer.stop();
    // Perch never heard of a window that closed before it was announced.
    if (rec.announced) send("WindowRemoved", JSON.stringify({ id: id }));
}

function emitOutputsChanged() {
    send("OutputsChanged", "");
}

// ── Command dispatcher ─────────────────────────────────────────────────────

function findWindow(id) {
    const all = workspace.windowList();
    for (var i = 0; i < all.length; i++) {
        if (winId(all[i]) === id) return all[i];
    }
    return null;
}

function findOutput(name) {
    const screens = workspace.screens;
    if (!screens) return null;
    for (var i = 0; i < screens.length; i++) {
        if (screens[i].name === name) return screens[i];
    }
    return null;
}

function runBatch(ops) {
    // Apply every op in-tick so the result lands in a single compositor frame.
    const results = [];
    for (var i = 0; i < ops.length; i++) {
        results.push(runOne(ops[i]));
    }
    return results;
}

function runOne(op) {
    if (!op || typeof op.op !== "string") {
        return { ok: false, error: "missing op" };
    }
    try {
        switch (op.op) {
            case "setFrameGeometry":        return doSetFrameGeometry(op);
            case "setFullScreen":           return doSetFullScreen(op);
            case "setMinimized":            return doSetMinimized(op);
            case "setMaximizeMode":         return doSetMaximizeMode(op);
            case "closeWindow":             return doCloseWindow(op);
            case "queryWindows":            return doQueryWindows();
            case "queryOutputs":            return doQueryOutputs();
            case "queryCurrentDesktop":     return doQueryCurrentDesktop();
            case "queryDesktopCount":       return doQueryDesktopCount();
            case "queryWindow":             return doQueryWindow(op);
            case "queryActiveWindow":       return doQueryActiveWindow();
            case "setDesktop":              return doSetDesktop(op);
            default:                        return { ok: false, error: "unknown op: " + op.op };
        }
    } catch (e) {
        return { ok: false, error: "exception: " + (e && e.message ? e.message : e) };
    }
}

// The least KWin reports as a decorated Wayland window's minimum, even when
// the window's own is smaller. It raises a smaller maximum to match.
const KWIN_MIN_SIDE = 150;

// `wanted` and `current` are frame sizes; `min` and `max` are client sizes, so
// `extra` adds the decorations.
function limitSide(wanted, current, min, max, extra) {
    // A fixed side keeps the size it has: a player 80 high reports 150.
    if (min >= max) return current;
    const low = min === KWIN_MIN_SIDE ? 0 : min + extra;
    return Math.min(Math.max(wanted, low), max + extra);
}

// KWin does not hold a script's frameGeometry to the window's own limits, so
// do it here.
function withinSizeLimits(w, rect) {
    const min = w.minSize, max = w.maxSize;
    if (!min || !max) return rect;
    const frame = w.frameGeometry, client = w.clientGeometry || frame;
    return {
        x: rect.x,
        y: rect.y,
        width: limitSide(rect.width, frame.width, min.width, max.width,
            Math.max(0, frame.width - client.width)),
        height: limitSide(rect.height, frame.height, min.height, max.height,
            Math.max(0, frame.height - client.height)),
    };
}

function doSetFrameGeometry(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    if (op.output) {
        const s = findOutput(op.output);
        if (!s) return { ok: false, error: "unknown_output", output: op.output };
        // Move to the target output first so frameGeometry is applied in the
        // correct coordinate space. Plasma 6 still names this
        // sendClientToScreen (probed 2026-09-19; sendClientToOutput is
        // undefined). Window.output is read-only, so there is no fallback
        // that works: say so rather than silently not moving.
        if (typeof workspace.sendClientToScreen !== "function") {
            return { ok: false, error: "unsupported", detail: "workspace.sendClientToScreen missing" };
        }
        workspace.sendClientToScreen(w, s);
    }
    // KWin's JS sandbox does not export ``Qt.rect``; using it throws
    // "Qt is not defined" and the whole command is rejected. Assigning
    // a plain object with ``x/y/width/height`` works on Plasma 6 —
    // KWin converts it to a ``QRect`` via the QML-property coercion.
    const rect = withinSizeLimits(w, {
        x: op.x | 0,
        y: op.y | 0,
        width: op.w | 0,
        height: op.h | 0,
    });
    w.frameGeometry = rect;
    holdGeometry(w, rect);
    return { ok: true };
}

// A window placed within milliseconds of opening is sometimes moved straight
// back to KWin's own spot about a millisecond later, though KWin accepted the
// move (PERC-0095; seen on Plasma Wayland, not reproduced in a virtual
// KWin). So hold the target for HOLD_MS: if the window leaves it while the
// user is not dragging or resizing it and it has not gone maximised,
// fullscreen or minimised, put it back, at most HOLD_MAX_REAPPLY times. A later
// geometry, maximise, fullscreen, minimise or close command for the same
// window ends the hold, so it never fights Perch itself.
const _holds = {};
function releaseHold(id) {
    const h = _holds[id];
    if (!h) return;
    delete _holds[id];
    cancelTimer(h.timer);
    h.w.frameGeometryChanged.disconnect(h.onChange);
}
function holdGeometry(w, rect) {
    const id = winId(w);
    if (!id || !w.frameGeometryChanged) return;
    releaseHold(id);
    var reapplied = 0;
    function onChange() {
        if (_holds[id] !== hold) return;
        // The user took the window, or it went maximised, fullscreen or
        // minimised by itself (an app restoring its own state): let it.
        if (w.move || w.resize || w.fullScreen || w.minimized ||
            (w.maximizeMode | 0) !== 0) { releaseHold(id); return; }
        const g = w.frameGeometry;
        if (g.x === rect.x && g.y === rect.y &&
            g.width === rect.width && g.height === rect.height) return;
        if (reapplied >= HOLD_MAX_REAPPLY) { releaseHold(id); return; }
        reapplied++;
        // Not from inside KWin's own geometry update: on the next tick.
        singleShot(0, function () {
            if (_holds[id] !== hold) return;
            // Checked again: KWin may report the geometry before the state.
            if (w.fullScreen || w.minimized || (w.maximizeMode | 0) !== 0) {
                releaseHold(id);
                return;
            }
            w.frameGeometry = rect;
        });
    }
    const hold = { w: w, onChange: onChange, timer: null };
    hold.timer = singleShot(HOLD_MS, function () { releaseHold(id); });
    _holds[id] = hold;
    w.frameGeometryChanged.connect(onChange);
}

function doSetFullScreen(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    releaseHold(op.id);
    w.fullScreen = !!op.value;
    return { ok: true };
}

function doSetMinimized(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    releaseHold(op.id);
    w.minimized = !!op.value;
    return { ok: true };
}

function doSetMaximizeMode(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    releaseHold(op.id);
    // setMaximize(vertical:bool, horizontal:bool) — Plasma 6.
    const v = !!op.vertical;
    const h = !!op.horizontal;
    if (typeof w.setMaximize === "function") {
        w.setMaximize(v, h);
    } else {
        // Defensive fallback; should never fire on Plasma 6.
        w.maximizeMode = (v && h) ? 3 : (v ? 1 : (h ? 2 : 0));
    }
    return { ok: true };
}

function doCloseWindow(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    releaseHold(op.id);
    w.closeWindow();
    return { ok: true };
}

function doSetDesktop(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    const target = (op.desktop | 0);
    if (target < 0) {
        // -1 = sticky / all desktops.
        w.onAllDesktops = true;
        return { ok: true };
    }
    w.onAllDesktops = false;
    const desktops = workspace.desktops;
    if (!desktops || target >= desktops.length) {
        return { ok: false, error: "unknown_desktop", desktop: target };
    }
    w.desktops = [desktops[target]];
    return { ok: true };
}

function doQueryWindows() {
    const all = workspace.windowList();
    const out = [];
    for (var i = 0; i < all.length; i++) {
        if (all[i].normalWindow) {
            out.push(describeWindow(all[i]));
        }
    }
    return { ok: true, windows: out };
}

function doQueryOutputs() {
    const screens = workspace.screens || [];
    const out = [];
    for (var i = 0; i < screens.length; i++) {
        out.push(describeOutput(screens[i]));
    }
    return { ok: true, outputs: out };
}

function doQueryCurrentDesktop() {
    const cur = workspace.currentDesktop;
    // currentDesktop is a VirtualDesktop object in Plasma 6; x11DesktopNumber is 1-based.
    const idx = (cur && typeof cur.x11DesktopNumber === "number")
        ? (cur.x11DesktopNumber - 1)
        : 0;
    return { ok: true, desktop: idx };
}

function doQueryDesktopCount() {
    const desktops = workspace.desktops;
    return { ok: true, count: desktops ? desktops.length : 1 };
}

function doQueryWindow(op) {
    const w = findWindow(op.id);
    if (!w) return { ok: false, error: "unknown_window", id: op.id };
    return { ok: true, window: describeWindow(w) };
}

function doQueryActiveWindow() {
    // workspace.activeWindow is null when focus is on the desktop or
    // no normal window is focused. Perch's SnapFocused intent wants a
    // user-manageable window so we filter on normalWindow too — tray
    // menus / docks / tooltips never qualify.
    const w = workspace.activeWindow;
    if (!w || !w.normalWindow) {
        return { ok: true, window: null };
    }
    return { ok: true, window: describeWindow(w) };
}

// ── Long-poll loop ─────────────────────────────────────────────────────────

function runCommand(cmd) {
    var result;
    if (Array.isArray(cmd.batch)) {
        const results = runBatch(cmd.batch);
        var ok = true;
        for (var i = 0; i < results.length; i++) {
            if (!results[i].ok) ok = false;
        }
        result = { ok: ok, batch: results };
    } else if (typeof cmd.op === "string") {
        result = runOne(cmd);
    } else {
        result = { ok: false, error: "malformed command" };
    }
    send("CommandDone", JSON.stringify({ seq: cmd.seq, result: result }));
}

// Each poll has a number; only the reply to the newest one re-arms, so a
// late reply to a poll the watchdog gave up on never starts a second chain.
var pollNumber = 0;
var pollWatchdog = null;

function poll() {
    const mine = ++pollNumber;
    pollWatchdog.stop();
    pollWatchdog.start();
    callDBus(perch, OBJ, IF, "PollCommand", function (reply) {
        try {
            const cmd = JSON.parse(reply);
            // A nop is the heartbeat ceiling or an invalidation: re-arm only.
            if (cmd && !cmd.nop && typeof cmd.seq === "number") runCommand(cmd);
        } catch (e) {
            // Drop the malformed reply and re-arm; Python times the command
            // out. Logged, because silently dropping one hid real bugs.
            print("perch: dropped a command that failed: " + e);
        }
        if (mine === pollNumber) poll();
    });
}

// ── Start ──────────────────────────────────────────────────────────────────

// Version string sent to Python on startup. Must match ``metadata.json``'s
// ``KPlugin.Version`` and ``perch.backend.kwin.BUNDLED_SCRIPT_VERSION``.
// Kept as a literal here because KWin's JS sandbox has no JSON-file reader;
// install-time parity is verified by ``tests/backend/kwin/test_bundled_script.py``.
const SCRIPT_VERSION = "1.2.0";

function start(owner) {
    perch = String(owner);
    workspace.windowAdded.connect(onWindowAdded);
    workspace.windowRemoved.connect(onWindowRemoved);
    workspace.screensChanged.connect(emitOutputsChanged);
    // Windows that already exist are known to Perch through queryWindows,
    // so they count as announced.
    const all = workspace.windowList();
    for (var i = 0; i < all.length; i++) {
        if (all[i]) track(all[i], true);
    }
    pollWatchdog = new QTimer();
    pollWatchdog.interval = POLL_WATCHDOG_MS;
    pollWatchdog.singleShot = true;
    pollWatchdog.timeout.connect(function () {
        print("perch: no reply to PollCommand; polling again");
        poll();
    });
    poll();
    send("ScriptReady", JSON.stringify({ version: SCRIPT_VERSION }));
}

// Perch loads this script just after taking SVC, so SVC's owner now is
// Perch. If the lookup fails, start() never runs and Perch times out waiting
// for ScriptReady.
callDBus("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
    "GetNameOwner", SVC, start);
