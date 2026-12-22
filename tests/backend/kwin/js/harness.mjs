// Runs main.js in Node against a fake KWin: QTimer on a manual clock, a fake
// workspace and window objects, and a callDBus that records every call.
// Used by tests/backend/kwin/test_script_logic.py: `node harness.mjs <scenario>`
// prints "ok" or throws. Only the parts of KWin main.js touches are faked.
/* global process, console */
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const MAIN_JS = path.resolve(
    here, "../../../../src/perch/backend/kwin/script/contents/code/main.js");
const PERCH = "io.github.milnet01.Perch";
const PERCH_UNIQUE = ":1.perch";

function signal() {
    const fns = [];
    return {
        connect: (f) => fns.push(f),
        disconnect: (f) => { const i = fns.indexOf(f); if (i >= 0) fns.splice(i, 1); },
        emit: (...a) => fns.slice().forEach((f) => f(...a)),
        count: () => fns.length,
    };
}

export function boot({ windows = [] } = {}) {
    let now = 0;
    const timers = new Set();
    let timersMade = 0;
    class QTimer {
        constructor() {
            timersMade++;
            this.interval = 0; this.singleShot = false; this.active = false;
            this.timeout = signal();
        }
        start() { this.active = true; this.due = now + this.interval; timers.add(this); }
        stop() { this.active = false; timers.delete(this); }
    }
    const calls = [];
    function callDBus(service, objPath, iface, method, ...args) {
        const cb = typeof args[args.length - 1] === "function" ? args.pop() : null;
        calls.push({ service, method, args, cb });
    }
    const workspace = {
        windowAdded: signal(), windowRemoved: signal(),
        screensChanged: signal(), currentDesktopChanged: signal(),
        _windows: windows,
        windowList() { return this._windows.slice(); },
        screens: [{ name: "A", geometry: { x: 0, y: 0, width: 100, height: 100 } }],
        desktops: [{ x11DesktopNumber: 1 }],
        currentDesktop: { x11DesktopNumber: 1 },
        activeWindow: null,
    };
    const printed = [];
    const ctx = vm.createContext({ QTimer, callDBus, workspace, print: (s) => printed.push(s) });
    vm.runInContext(fs.readFileSync(MAIN_JS, "utf8"), ctx, { filename: "main.js" });
    const api = {
        calls, workspace, printed,
        timersMade: () => timersMade,
        advance(ms) {
            const end = now + ms;
            for (;;) {
                let next = null;
                for (const t of timers) if (t.due <= end && (!next || t.due < next.due)) next = t;
                if (!next) break;
                now = next.due;
                if (next.singleShot) next.stop(); else next.due = now + Math.max(next.interval, 1);
                next.timeout.emit();
            }
            now = end;
        },
        /** Answer the script's GetNameOwner lookup, if it made one. */
        resolveOwner() {
            for (const c of calls) {
                if (c.method === "GetNameOwner" && c.cb && !c.answered) {
                    c.answered = true;
                    c.cb(PERCH_UNIQUE);
                }
            }
        },
        to(method) { return calls.filter((c) => c.method === method); },
        polls() { return calls.filter((c) => c.method === "PollCommand"); },
    };
    return api;
}

export function makeWindow(id, extra = {}) {
    return {
        internalId: { toString: () => id },
        resourceName: "app", resourceClass: "App", caption: "t", pid: 1,
        windowType: 0, normalWindow: true, popupWindow: false,
        frameGeometry: { x: 0, y: 0, width: 10, height: 10 },
        output: { name: "A" }, desktops: [{ x11DesktopNumber: 1 }],
        frameGeometryChanged: signal(), captionChanged: signal(),
        fullScreenChanged: signal(), minimizedChanged: signal(),
        maximizedChanged: signal(), desktopsChanged: signal(), outputChanged: signal(),
        ...extra,
    };
}

function assert(cond, msg) { if (!cond) throw new Error(msg); }
const added = (k, id) => k.to("WindowAdded").filter((c) => JSON.parse(c.args[0]).id === id);

const scenarios = {
    // PERC-0186: every call after the lookup goes to Perch's unique name.
    targets_perchs_unique_name() {
        const k = boot();
        k.resolveOwner();
        const toPerch = k.calls.filter((c) => c.method !== "GetNameOwner");
        assert(toPerch.length > 0, "the script never called Perch");
        for (const c of toPerch) {
            assert(c.service === PERCH_UNIQUE && c.service !== PERCH,
                c.method + " went to " + c.service);
        }
        assert(k.to("GetNameOwner").length === 1, "no GetNameOwner lookup");
    },
    // PERC-0193: a window closed while its app id is awaited is never added.
    closed_while_waiting_for_app_id_is_not_added() {
        const k = boot(); k.resolveOwner();
        const w = makeWindow("w1", { resourceName: "", resourceClass: "" });
        k.workspace.windowAdded.emit(w);
        k.workspace.windowRemoved.emit(w);
        k.advance(3000);
        assert(added(k, "w1").length === 0, "WindowAdded sent for a closed window");
    },
    // PERC-0193: a late app id is reported as soon as it arrives.
    late_app_id_is_reported_when_it_arrives() {
        const k = boot(); k.resolveOwner();
        const w = makeWindow("w1", { resourceName: "", resourceClass: "" });
        k.workspace.windowAdded.emit(w);
        k.advance(200);
        w.resourceName = "late";
        k.advance(200);
        const sent = added(k, "w1");
        assert(sent.length === 1, "not reported within 400 ms: " + sent.length);
        assert(JSON.parse(sent[0].args[0]).app_id === "late", "wrong app id");
    },
    // PERC-0246: the first four rows were measured on a virtual KWin; in the
    // fifth, an X11 window, all three names differ.
    an_app_is_named_by_its_app_id() {
        const names = (resourceName, resourceClass, desktopFileName) => {
            const k = boot(); k.resolveOwner();
            k.workspace.windowAdded.emit(
                makeWindow("w1", { resourceName, resourceClass, desktopFileName }));
            const sent = JSON.parse(added(k, "w1")[0].args[0]);
            return sent.app_id + "|" + sent.old_app_id;
        };
        const cases = [
            ["python3.12", "org.example.Probe", "org.example.Probe", "org.example.Probe|python3.12"],
            ["python3.12", "python3", "python3", "python3|python3.12"],
            ["p-x11-id", "p-x11-id", "org.example.Probe", "p-x11-id|"],
            ["p-x11-noid", "p-x11-noid", "python3", "p-x11-noid|"],
            ["Navigator", "firefox", "org.mozilla.firefox", "Navigator|"],
        ];
        for (const [name, cls, desktop, want] of cases) {
            const got = names(name, cls, desktop);
            assert(got === want, "wanted " + want + ", got " + got);
        }
    },
    // PERC-0193: no per-window event goes out before WindowAdded.
    no_geometry_before_window_added() {
        const k = boot(); k.resolveOwner();
        const w = makeWindow("w1", { resourceName: "", resourceClass: "" });
        k.workspace.windowAdded.emit(w);
        w.frameGeometryChanged.emit(); w.captionChanged.emit();
        k.advance(100);
        assert(k.to("WindowGeometryChanged").length === 0, "geometry before WindowAdded");
        assert(k.to("WindowPropertiesChanged").length === 0, "properties before WindowAdded");
    },
    // PERC-0193: a pending geometry report dies with its window.
    no_geometry_after_window_removed() {
        const k = boot(); k.resolveOwner();
        const w = makeWindow("w1");
        k.workspace.windowAdded.emit(w);
        w.frameGeometryChanged.emit();
        k.workspace.windowRemoved.emit(w);
        k.advance(1000);
        assert(k.to("WindowGeometryChanged").length === 0, "geometry after WindowRemoved");
    },
    // PERC-0193: an empty batch is a valid, empty result.
    empty_batch_is_ok() {
        const k = boot(); k.resolveOwner();
        k.polls()[0].cb(JSON.stringify({ seq: 4, batch: [] }));
        const done = k.to("CommandDone").map((c) => JSON.parse(c.args[0]));
        assert(done.length === 1 && done[0].result.ok === true, JSON.stringify(done));
    },
    // A batch reports failure when any step fails; it always said ok.
    a_failed_batch_step_fails_the_batch() {
        const k = boot(); k.resolveOwner();
        k.polls()[0].cb(JSON.stringify({ seq: 5, batch: [{ op: "closeWindow", id: "gone" }] }));
        const done = k.to("CommandDone").map((c) => JSON.parse(c.args[0]));
        assert(done.length === 1 && done[0].result.ok === false, JSON.stringify(done));
    },
    // PERC-0192: KWin drops the callback on an error reply; re-poll anyway.
    repolls_when_a_poll_reply_never_comes() {
        const k = boot(); k.resolveOwner();
        assert(k.polls().length === 1, "no first poll");
        k.advance(15000);
        assert(k.polls().length >= 2, "never polled again");
        // A late reply to the abandoned poll must not start a second chain.
        const before = k.polls().length;
        k.polls()[0].cb(JSON.stringify({ nop: true }));
        assert(k.polls().length === before, "a stale reply re-armed the poll");
        // The live chain still re-arms.
        k.polls()[before - 1].cb(JSON.stringify({ nop: true }));
        assert(k.polls().length === before + 1, "the live poll did not re-arm");
    },
    // PERC-0230: a drag reuses one timer per window, not one per frame.
    a_drag_reuses_one_timer() {
        const k = boot(); k.resolveOwner();
        const w = makeWindow("w1");
        k.workspace.windowAdded.emit(w);
        const before = k.timersMade();
        for (let i = 0; i < 20; i++) { w.frameGeometryChanged.emit(); k.advance(10); }
        k.advance(200);
        assert(k.timersMade() - before <= 1, "timers made: " + (k.timersMade() - before));
        assert(k.to("WindowGeometryChanged").length === 1, "not debounced");
    },
    // PERC-0230: a burst of title changes sends one report.
    property_bursts_are_debounced() {
        const k = boot(); k.resolveOwner();
        const w = makeWindow("w1");
        k.workspace.windowAdded.emit(w);
        for (let i = 0; i < 10; i++) { w.caption = "t" + i; w.captionChanged.emit(); }
        k.advance(200);
        assert(k.to("WindowPropertiesChanged").length === 1,
            "sent " + k.to("WindowPropertiesChanged").length);
    },
    // PERC-0247: one fixed side is enough to make a window not resizable.
    a_window_with_a_fixed_height_is_not_resizable() {
        const size = (width, height) => ({ width, height });
        const reported = (extra) => {
            const k = boot(); k.resolveOwner();
            k.workspace.windowAdded.emit(makeWindow("w1", { resizeable: true, ...extra }));
            return JSON.parse(added(k, "w1")[0].args[0]).resizable;
        };
        assert(reported({ minSize: size(200, 80), maxSize: size(9999, 80) }) === false, "fixed height");
        assert(reported({ minSize: size(200, 80), maxSize: size(200, 9999) }) === false, "fixed width");
        assert(reported({ minSize: size(200, 80), maxSize: size(9999, 9999) }) === true, "both free");
        assert(reported({}) === true, "no limits known");
    },
    // PERC-0247: a placement stays inside the window's limits, decorations
    // added, and the hold that follows aims at the same size.
    a_placement_keeps_to_the_size_limits() {
        const w = makeWindow("w1", {
            minSize: { width: 200, height: 80 }, maxSize: { width: 600, height: 80 },
            frameGeometry: { x: 0, y: 0, width: 304, height: 110 },
            clientGeometry: { x: 2, y: 28, width: 300, height: 80 },
        });
        const k = boot({ windows: [w] }); k.resolveOwner();
        const place = (op) => {
            k.polls()[k.polls().length - 1].cb(JSON.stringify(
                { seq: 1, batch: [{ op: "setFrameGeometry", id: "w1", ...op }] }));
            return w.frameGeometry;
        };
        const big = place({ x: 5, y: 6, w: 997, h: 969 });
        assert(big.x === 5 && big.y === 6 && big.width === 604 && big.height === 110,
            JSON.stringify(big));
        // Pushed away once: the hold puts back the limited size.
        w.clientGeometry = { x: 2, y: 28, width: 600, height: 80 };
        w.frameGeometry = { x: 0, y: 0, width: 604, height: 110 };
        w.frameGeometryChanged.emit(); k.advance(1);
        assert(w.frameGeometry.x === 5 && w.frameGeometry.width === 604,
            "held " + JSON.stringify(w.frameGeometry));
    },
    // PERC-0247: sizes measured on a virtual KWin, which reports 150 for any
    // smaller limit of a decorated Wayland window.
    a_placement_sees_past_kwins_own_minimum() {
        const free = 2147483647;
        const place = (maxHeight, h) => {
            const w = makeWindow("w1", {
                minSize: { width: 150, height: 150 }, maxSize: { width: free, height: maxHeight },
                frameGeometry: { x: 0, y: 0, width: 300, height: 108 },
                clientGeometry: { x: 0, y: 28, width: 300, height: 80 },
            });
            const k = boot({ windows: [w] }); k.resolveOwner();
            k.polls()[k.polls().length - 1].cb(JSON.stringify(
                { seq: 1, batch: [{ op: "setFrameGeometry", id: "w1", x: 0, y: 0, w: 400, h }] }));
            return w.frameGeometry.height;
        };
        assert(place(150, 969) === 108, "a fixed height was stretched to " + place(150, 969));
        assert(place(free, 100) === 100, "a small window was grown to " + place(free, 100));
    },
    // PERC-0230: switching desktops changes no output.
    desktop_switch_sends_no_outputs_changed() {
        const k = boot(); k.resolveOwner();
        k.workspace.currentDesktopChanged.emit();
        assert(k.to("OutputsChanged").length === 0, "OutputsChanged on a desktop switch");
    },
};

const name = process.argv[2];
if (!scenarios[name]) throw new Error("unknown scenario " + name);
scenarios[name]();
console.log("ok");
