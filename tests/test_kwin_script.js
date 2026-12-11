// Tests for the KWin script, with a pretend KWin: node tests/test_kwin_script.js
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const code = fs.readFileSync(path.join(__dirname, "../kwin/contents/code/main.js"), "utf8");

function makeKWin(config, screens, order, desktops) {
    const callbacks = [];
    const calls = [];
    const moved = [];
    const orderListeners = [];
    const kwin = {
        readConfig: (key, fallback) => (key in config ? config[key] : fallback),
        registerUserActionsMenu: (callback) => callbacks.push(callback),
        callDBus: (...args) => calls.push(args.slice(3)),
        workspace: {
            screens: screens,
            screenOrder: order,
            desktops: desktops || [],
            sendClientToScreen: (window, screen) => moved.push([window.resourceClass, screen.name]),
            screenOrderChanged: { connect: (f) => orderListeners.push(f) },
        },
        console: console,
    };
    vm.createContext(kwin);
    vm.runInContext(code, kwin);
    const menu = (window) => callbacks.map((cb) => cb(window)).filter((item) => item && typeof item === "object");
    return { kwin, menu, calls, moved, orderListeners };
}

const left = { name: "DP-1", geometry: { x: 0, y: 0 } };
const right = { name: "HDMI-A-1", geometry: { x: 2560, y: 0 } };
const firefox = { resourceClass: "firefox", desktopFileName: "firefox", normalWindow: true, specialWindow: false };

// Two monitors, the right one has priority 1 (the user's layout); nothing remembered yet
let k = makeKWin({}, [right, left], [right, left]);
let items = k.menu(firefox);
assert.deepStrictEqual(items.map((i) => i.text),
    ["Always Open on Left Monitor (DP-1)", "Always Open on Right Monitor (HDMI-A-1)"]);
assert.ok(items.every((i) => i.checkable && !i.checked));

// Choosing the left monitor: the window moves, and the rule uses the priority index (1), not left-to-right (0)
items[0].triggered();
assert.deepStrictEqual(k.moved, [["firefox", "DP-1"]]);
assert.deepStrictEqual(k.calls, [["Remember", "firefox", "firefox", "1", "DP-1"]]);
items = k.menu(firefox);
assert.deepStrictEqual(items.map((i) => i.text).slice(-1), ["Open on Any Monitor"]);
assert.strictEqual(items[0].checked, true);
assert.strictEqual(items[1].checked, false);

// Monitor priority changes: the saved rule is pointed at the same monitor again
k.kwin.workspace.screenOrder = [left, right];
k.orderListeners.forEach((f) => f());
assert.deepStrictEqual(k.calls[1], ["Remember", "firefox", "", "0", "DP-1"]);

// Open on Any Monitor forgets it
items[2].triggered();
assert.deepStrictEqual(k.calls[2], ["Forget", "firefox"]);
assert.strictEqual(k.menu(firefox).length, 2);

// Check marks come from the saved settings when the script starts; damaged settings are ignored
k = makeKWin({ Remembered: '{"firefox": "HDMI-A-1"}' }, [left, right], [left, right]);
assert.deepStrictEqual(k.menu(firefox).map((i) => i.checked), [false, true, undefined]);
k = makeKWin({ Remembered: "not json" }, [left, right], [left, right]);
assert.strictEqual(k.menu(firefox).length, 2);

// Virtual desktops: "Always Open on Desktop 2" moves the window and saves the desktop's id
const d1 = { id: "id-1", name: "Desktop 1" };
const d2 = { id: "id-2", name: "Work" };
const kate = { resourceClass: "kate", desktopFileName: "org.kde.kate", normalWindow: true, specialWindow: false };
k = makeKWin({}, [left, right], [left, right], [d1, d2]);
items = k.menu(kate);
assert.deepStrictEqual(items.map((i) => i.text), ["Always Open on Left Monitor (DP-1)",
    "Always Open on Right Monitor (HDMI-A-1)", "Always Open on Desktop 1", "Always Open on Work"]);
items[3].triggered();
assert.strictEqual(kate.desktops.length, 1);
assert.strictEqual(kate.desktops[0], d2);
assert.deepStrictEqual(k.calls, [["RememberDesktop", "kate", "org.kde.kate", "id-2", "Work"]]);
// Monitor too: both are remembered, each with its own "Any" entry
k.menu(kate)[1].triggered();
items = k.menu(kate);
assert.deepStrictEqual(items.map((i) => i.text), ["Always Open on Left Monitor (DP-1)",
    "Always Open on Right Monitor (HDMI-A-1)", "Open on Any Monitor", "Always Open on Desktop 1",
    "Always Open on Work", "Open on Any Desktop"]);
assert.deepStrictEqual(items.map((i) => i.checked), [false, true, undefined, false, true, undefined]);
items[5].triggered();                                          // Any Desktop: the monitor stays
assert.deepStrictEqual(k.calls.slice(-1), [["ForgetDesktop", "kate"]]);
assert.deepStrictEqual(k.menu(kate).map((i) => i.text).slice(-3),
    ["Open on Any Monitor", "Always Open on Desktop 1", "Always Open on Work"]);

// Saved choices from version 0.2 (objects) and 0.1 (a monitor name) both load
k = makeKWin({ Remembered: '{"kate": {"desktop": "id-1"}, "firefox": "DP-1"}' }, [left, right], [left, right], [d1, d2]);
assert.deepStrictEqual(k.menu(kate).map((i) => i.checked), [false, false, true, false, undefined]);
assert.deepStrictEqual(k.menu(firefox).map((i) => i.checked), [true, false, undefined, false, false]);

// One desktop: no desktop entries
k = makeKWin({}, [left, right], [left, right], [d1]);
assert.strictEqual(k.menu(kate).length, 2);

// Not offered: one monitor, panels and other special windows, windows without a class
k = makeKWin({}, [left], [left]);
assert.strictEqual(k.menu(firefox).length, 0);
k = makeKWin({}, [left, right], [left, right]);
assert.strictEqual(k.menu({ resourceClass: "plasmashell", normalWindow: false }).length, 0);
assert.strictEqual(k.menu({ resourceClass: "x", normalWindow: true, specialWindow: true }).length, 0);
assert.strictEqual(k.menu({ resourceClass: "", normalWindow: true }).length, 0);
assert.strictEqual(k.menu(null).length, 0);

// Three monitors side by side get Left / Middle / Right; stacked ones get numbers
const middle = { name: "DP-2", geometry: { x: 2560, y: 0 } };
const far = { name: "DP-3", geometry: { x: 5120, y: 0 } };
k = makeKWin({}, [far, left, middle], [left, middle, far]);
assert.deepStrictEqual(k.menu(firefox).map((i) => i.text), ["Always Open on Left Monitor (DP-1)",
    "Always Open on Middle Monitor (DP-2)", "Always Open on Right Monitor (DP-3)"]);
const top = { name: "A", geometry: { x: 0, y: 0 } };
const below = { name: "B", geometry: { x: 0, y: 1440 } };
k = makeKWin({}, [below, top], [top, below]);
assert.deepStrictEqual(k.menu(firefox).map((i) => i.text), ["Always Open on Monitor 1 (A)", "Always Open on Monitor 2 (B)"]);

console.log("All KWin script tests passed");
