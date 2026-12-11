// SPDX-License-Identifier: MIT
// Chameleon Monitors: "Always Open on …" in the window menu (Extensions).
//
// Choosing a monitor moves the window there now, and asks the Chameleon Monitors helper (over D-Bus) to save a
// normal KDE window rule, so the app opens on that monitor from then on. KWin scripts can't write settings
// themselves; the helper also keeps a copy of the choices in this script's settings ("Remembered") for the
// check marks.

const SERVICE = "tech.gumshoe.ChameleonMonitors";
const PATH = "/";
const IFACE = "tech.gumshoe.ChameleonMonitors";
const MAX_MONITORS = 6;

let remembered = {};       // window class -> monitor name, e.g. {"firefox": "DP-1"}
try {
    remembered = JSON.parse(readConfig("Remembered", "{}")) || {};
} catch (error) {
    remembered = {};
}

function sortedScreens() {
    // Left to right (then top to bottom), the way they're arranged in System Settings
    return workspace.screens.slice().sort(function (a, b) {
        return a.geometry.x - b.geometry.x || a.geometry.y - b.geometry.y;
    });
}

function label(screen, sorted) {
    const xs = sorted.map(function (s) { return s.geometry.x; });
    const distinct = xs.every(function (x, i) { return xs.indexOf(x) === i; });
    const position = sorted.indexOf(screen);
    let name = "Monitor " + (position + 1);
    if (distinct && sorted.length === 2) {
        name = ["Left Monitor", "Right Monitor"][position];
    } else if (distinct && sorted.length === 3) {
        name = ["Left Monitor", "Middle Monitor", "Right Monitor"][position];
    }
    return name + " (" + screen.name + ")";
}

// Window rules count monitors in KWin's priority order (System Settings > Display), not left to right
function priorityIndex(screenName) {
    const order = workspace.screenOrder;
    for (let i = 0; i < order.length; ++i) {
        if (order[i].name === screenName) {
            return i;
        }
    }
    return -1;
}

function eligible(window) {
    return window && window.normalWindow && !window.specialWindow && window.resourceClass;
}

function save(windowClass, desktopFile, screenName) {
    callDBus(SERVICE, PATH, IFACE, "Remember", windowClass, desktopFile,
             String(priorityIndex(screenName)), screenName);
}

for (let slot = 0; slot < MAX_MONITORS; ++slot) {
    registerUserActionsMenu(function (window) {
        if (!eligible(window)) {
            return null;
        }
        const sorted = sortedScreens();
        if (sorted.length < 2 || slot >= sorted.length) {
            return null;
        }
        const screen = sorted[slot];
        const windowClass = String(window.resourceClass);
        return {
            text: "Always Open on " + label(screen, sorted),
            checkable: true,
            checked: remembered[windowClass] === screen.name,
            triggered: function () {
                workspace.sendClientToScreen(window, screen);
                remembered[windowClass] = screen.name;
                save(windowClass, String(window.desktopFileName || ""), screen.name);
            }
        };
    });
}

registerUserActionsMenu(function (window) {
    if (!eligible(window) || !(String(window.resourceClass) in remembered)) {
        return null;
    }
    const windowClass = String(window.resourceClass);
    return {
        text: "Open on Any Monitor",
        triggered: function () {
            delete remembered[windowClass];
            callDBus(SERVICE, PATH, IFACE, "Forget", windowClass);
        }
    };
});

// When the monitors' priority order changes, the saved rules must point at the same monitors again
workspace.screenOrderChanged.connect(function () {
    for (const windowClass in remembered) {
        if (priorityIndex(remembered[windowClass]) >= 0) {
            save(windowClass, "", remembered[windowClass]);
        }
    }
});
