// SPDX-License-Identifier: MIT
// Chameleon Monitors: "Always Open on …" in the window menu (Extensions), for monitors and virtual desktops.
//
// Choosing a monitor or desktop moves the window there now, and asks the Chameleon Monitors helper (over D-Bus) to
// save a normal KDE window rule, so the app opens there from then on. KWin scripts can't write settings
// themselves; the helper also keeps a copy of the choices in this script's settings ("Remembered") for the
// check marks.

const SERVICE = "tech.gumshoe.ChameleonMonitors";
const PATH = "/";
const IFACE = "tech.gumshoe.ChameleonMonitors";
const MAX_MONITORS = 6;
const MAX_DESKTOPS = 20;

// window class -> {monitor: name, desktop: id}, e.g. {"firefox": {"monitor": "DP-1", "desktop": "7ee6…"}}
let remembered = {};
try {
    const saved = JSON.parse(readConfig("Remembered", "{}")) || {};
    for (const windowClass in saved) {
        const value = saved[windowClass];
        // version 0.1 saved only a monitor name
        remembered[windowClass] = typeof value === "string" ? { monitor: value } : (value || {});
    }
} catch (error) {
    remembered = {};
}

function choice(windowClass) {
    return remembered[windowClass] || {};
}

function setChoice(windowClass, key, value) {
    const entry = Object.assign({}, choice(windowClass));
    if (value === undefined) {
        delete entry[key];
    } else {
        entry[key] = value;
    }
    if (entry.monitor === undefined && entry.desktop === undefined) {
        delete remembered[windowClass];
    } else {
        remembered[windowClass] = entry;
    }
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
            checked: choice(windowClass).monitor === screen.name,
            triggered: function () {
                workspace.sendClientToScreen(window, screen);
                setChoice(windowClass, "monitor", screen.name);
                save(windowClass, String(window.desktopFileName || ""), screen.name);
            }
        };
    });
}

registerUserActionsMenu(function (window) {
    if (!eligible(window) || choice(String(window.resourceClass)).monitor === undefined) {
        return null;
    }
    const windowClass = String(window.resourceClass);
    return {
        text: "Open on Any Monitor",
        triggered: function () {
            setChoice(windowClass, "monitor", undefined);
            callDBus(SERVICE, PATH, IFACE, "Forget", windowClass);
        }
    };
});

for (let slot = 0; slot < MAX_DESKTOPS; ++slot) {
    registerUserActionsMenu(function (window) {
        if (!eligible(window)) {
            return null;
        }
        const desktops = workspace.desktops;
        if (desktops.length < 2 || slot >= desktops.length) {
            return null;
        }
        const desktop = desktops[slot];
        const windowClass = String(window.resourceClass);
        return {
            text: "Always Open on " + desktop.name,
            checkable: true,
            checked: choice(windowClass).desktop === desktop.id,
            triggered: function () {
                window.desktops = [desktop];
                setChoice(windowClass, "desktop", desktop.id);
                callDBus(SERVICE, PATH, IFACE, "RememberDesktop", windowClass,
                         String(window.desktopFileName || ""), String(desktop.id), String(desktop.name));
            }
        };
    });
}

registerUserActionsMenu(function (window) {
    if (!eligible(window) || choice(String(window.resourceClass)).desktop === undefined) {
        return null;
    }
    const windowClass = String(window.resourceClass);
    return {
        text: "Open on Any Desktop",
        triggered: function () {
            setChoice(windowClass, "desktop", undefined);
            callDBus(SERVICE, PATH, IFACE, "ForgetDesktop", windowClass);
        }
    };
});

// When the monitors' priority order changes, the saved rules must point at the same monitors again
workspace.screenOrderChanged.connect(function () {
    for (const windowClass in remembered) {
        const monitor = remembered[windowClass].monitor;
        if (monitor !== undefined && priorityIndex(monitor) >= 0) {
            save(windowClass, "", monitor);
        }
    }
});
