#!/usr/bin/env python3
"""Chameleon Monitors: choose which monitor and virtual desktop an app opens on.

Part of Chameleon Tweaks. A KWin script adds "Always Open on …" to every window's menu (Extensions). Choosing
a monitor or desktop saves an ordinary KDE window rule (kwinrulesrc): "Screen" and/or "Virtual Desktop", "apply
initially", for the app's window class (one rule per app).
KWin scripts can't write settings, so the script asks this program over D-Bus (--service, started by D-Bus
when needed). Without arguments it opens a small window that lists the remembered apps.

Rules are written with kwriteconfig6, KDE's own tool, so the rest of kwinrulesrc (your other rules) stays
exactly as it is. Our rules are recognised by their description, e.g. "<App> on DP-1, desktop “Desktop 2” (Chameleon
Monitors)".
"""
import configparser
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QObject, QTimer, pyqtClassInfo, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBus, QDBusAbstractAdaptor, QDBusConnection, QDBusMessage

APP_NAME = "Chameleon Monitors"
VERSION = "0.4"
SCRIPT_ID = "chameleon-monitors"
DBUS_NAME = "tech.gumshoe.ChameleonMonitors"
MARK = " (Chameleon Monitors)"
# "<App> on DP-1 (…)", "<App> on desktop “Work” (…)" or "<App> on DP-1, desktop “Work” (…)"
DESCRIPTION_RE = re.compile(r"^(?P<app>.*?) on (?:(?P<monitor>[A-Za-z0-9._-]+)(?:, )?)?"
                            r"(?:desktop “(?P<desktop>[^”]*)”)? \(Chameleon Monitors\)$")
APPLY_INITIALLY = "3"            # KWin rule policy: set when the window opens; you can still move it
MATCH_EXACT = "1"
MONITOR_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
DESKTOP_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
IDLE_QUIT_MS = 30_000


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def rules_file() -> Path:
    return config_dir() / "kwinrulesrc"


def read_config(path: Path) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(strict=False, interpolation=None, delimiters=("=",))
    parser.optionxform = str                 # KDE keys are case-sensitive
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        pass
    return parser


def kwrite(path: Path, group: str, key: str, value: str | None) -> None:
    """Change one key with KDE's own tool (None deletes it; a group without keys disappears)."""
    command = ["kwriteconfig6", "--file", str(path), "--group", group, "--key", key]
    command += ["--delete"] if value is None else ["--", value]
    subprocess.run(command, check=True, capture_output=True, timeout=20)


def valid_class(window_class: str) -> bool:
    return 0 < len(window_class) <= 200 and not any(c in window_class for c in "\n\r[]")


KEEP = object()        # update(): leave this part of the rule as it is


def remembered(path: Path | None = None) -> list[dict]:
    """Our rules, in kwinrulesrc order: [{"id", "app", "wmclass", "monitor", "screen", "desktop", "desktop_name"}].
    "monitor" (a name) and "desktop" (KWin's id for a virtual desktop) are None when not chosen."""
    parser = read_config(path or rules_file())
    names = {d["id"]: d["name"] for d in virtual_desktops()}
    result = []
    for group in parser.sections():
        match = DESCRIPTION_RE.match(parser.get(group, "Description", fallback=""))
        if not match or not parser.has_option(group, "wmclass"):
            continue
        monitor = match["monitor"] if parser.has_option(group, "screenrule") else None
        desktop = parser.get(group, "desktops", fallback="").split(",")[0] or None
        desktop = desktop if parser.has_option(group, "desktopsrule") else None
        if not monitor and not desktop:
            continue
        result.append({"id": group, "app": match["app"], "wmclass": parser.get(group, "wmclass"),
                       "monitor": monitor, "screen": parser.get(group, "screen", fallback=""),
                       "desktop": desktop, "desktop_name": names.get(desktop) or match["desktop"] or desktop})
    return result


def describe(app: str, monitor: str | None, desktop_name: str | None) -> str:
    """The rule's description, as System Settings shows it: "Firefox on DP-1, desktop “Work” (Chameleon Monitors)"."""
    places = []
    if monitor:
        places.append(monitor)
    if desktop_name:
        places.append("desktop “" + desktop_name.replace("”", "").replace("“", "") + "”")
    return f"{app} on {', '.join(places)}{MARK}"


def rule_order(parser: configparser.RawConfigParser) -> tuple[str, list[str]]:
    """The key that lists the rules (Plasma 6: Order; older files: rules) and its entries."""
    for key in ("Order", "rules"):
        if parser.has_option("General", key):
            return key, [r for r in parser.get("General", key).split(",") if r]
    return "Order", []


def write_order(path: Path, key: str, rules: list[str]) -> None:
    kwrite(path, "General", key, ",".join(rules))
    if key == "rules":                       # the old layout also keeps a count
        kwrite(path, "General", "count", str(len(rules)))


def delete_rule(path: Path, rule_id: str) -> None:
    for key in list(read_config(path).options(rule_id)):
        kwrite(path, rule_id, key, None)
    key, rules = rule_order(read_config(path))
    if rule_id in rules:
        write_order(path, key, [r for r in rules if r != rule_id])


def update(window_class: str, app: str = "", monitor=KEEP, desktop=KEEP, path: Path | None = None) -> str | None:
    """Set or clear where this app opens. monitor: (index, name) or None; desktop: (id, name) or None.
    The app keeps one rule for both; with neither left, the rule goes. Returns the rule's id, or None."""
    path = path or rules_file()
    if not valid_class(window_class):
        raise ValueError("unusable window class")
    if monitor not in (KEEP, None):
        index, name = monitor
        if not MONITOR_RE.match(name) or not 0 <= index < 16:
            raise ValueError("unusable monitor")
    if desktop not in (KEEP, None):
        ident, name = desktop
        if not DESKTOP_ID_RE.match(ident) or not 0 < len(name) <= 80 or "\n" in name:
            raise ValueError("unusable desktop")
    existing = next((r for r in remembered(path) if r["wmclass"] == window_class), None)
    old_monitor = (int(existing["screen"] or 0), existing["monitor"]) if existing and existing["monitor"] else None
    old_desktop = (existing["desktop"], existing["desktop_name"]) if existing and existing["desktop"] else None
    new_monitor = old_monitor if monitor is KEEP else monitor
    new_desktop = old_desktop if desktop is KEEP else desktop
    if not new_monitor and not new_desktop:
        if existing:
            delete_rule(path, existing["id"])
        return None
    app = " ".join((app or (existing["app"] if existing else "") or window_class).split())[:80]
    rule_id = existing["id"] if existing else str(uuid.uuid4())
    kwrite(path, rule_id, "Description", describe(app, new_monitor and new_monitor[1], new_desktop and new_desktop[1]))
    kwrite(path, rule_id, "screen", str(new_monitor[0]) if new_monitor else None)
    kwrite(path, rule_id, "screenrule", APPLY_INITIALLY if new_monitor else None)
    kwrite(path, rule_id, "desktops", new_desktop[0] if new_desktop else None)
    kwrite(path, rule_id, "desktopsrule", APPLY_INITIALLY if new_desktop else None)
    kwrite(path, rule_id, "wmclass", window_class)
    kwrite(path, rule_id, "wmclassmatch", MATCH_EXACT)
    key, rules = rule_order(read_config(path))
    if rule_id not in rules:
        write_order(path, key, rules + [rule_id])
    return rule_id


def remember(window_class: str, app: str, index: int, monitor: str, path: Path | None = None) -> str:
    """Open this app on this monitor (index: KWin's priority order). Returns the rule's id."""
    return update(window_class, app, monitor=(index, monitor), path=path)


def remember_desktop(window_class: str, app: str, desktop_id: str, name: str, path: Path | None = None) -> str:
    """Open this app on this virtual desktop. Returns the rule's id."""
    return update(window_class, app, desktop=(desktop_id, name), path=path)


def forget(window_class: str, path: Path | None = None) -> int:
    """Stop choosing a monitor for this app (its desktop stays). Returns 1 if there was one."""
    had = any(r["wmclass"] == window_class and r["monitor"] for r in remembered(path or rules_file()))
    if had:
        update(window_class, monitor=None, path=path)
    return int(had)


def forget_desktop(window_class: str, path: Path | None = None) -> int:
    """Stop choosing a desktop for this app (its monitor stays). Returns 1 if there was one."""
    had = any(r["wmclass"] == window_class and r["desktop"] for r in remembered(path or rules_file()))
    if had:
        update(window_class, desktop=None, path=path)
    return int(had)


def forget_all(window_class: str, path: Path | None = None) -> int:
    """Remove our rules for this app (never anyone else's). Returns how many."""
    path = path or rules_file()
    ours = [r for r in remembered(path) if r["wmclass"] == window_class]
    for rule in ours:
        delete_rule(path, rule["id"])
    return len(ours)


def virtual_desktops(kwinrc: Path | None = None) -> list[dict]:
    """The virtual desktops, in order: [{"id", "name"}] (from kwinrc, where KWin keeps them)."""
    parser = read_config(kwinrc or config_dir() / "kwinrc")
    result = []
    number = 1
    while parser.has_option("Desktops", f"Id_{number}"):
        ident = parser.get("Desktops", f"Id_{number}")
        name = parser.get("Desktops", f"Name_{number}", fallback="").strip() or f"Desktop {number}"
        if DESKTOP_ID_RE.match(ident):
            result.append({"id": ident, "name": name})
        number += 1
    return result


def desktop_name(desktop_file: str) -> str:
    """The app's name from its menu entry, e.g. org.kde.dolphin -> Dolphin."""
    if not desktop_file or "/" in desktop_file or desktop_file.startswith("."):
        return ""
    data_dirs = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")]
    data_dirs += (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    data_dirs += [str(Path.home() / ".local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share"]
    for folder in data_dirs:
        path = Path(folder) / "applications" / f"{desktop_file}.desktop"
        try:
            in_main = False
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.startswith("["):
                    in_main = line.strip() == "[Desktop Entry]"
                elif in_main and line.startswith("Name="):
                    return line[5:].strip()
        except OSError:
            continue
    return ""


STEAM_GAME_RE = re.compile(r"^steam_app_(\d{1,12})$")
VDF_VALUE_RE = re.compile(r'^\s*"(?P<key>[^"]*)"\s+"(?P<value>(?:[^"\\]|\\.)*)"\s*$')


def steam_libraries(home: Path | None = None) -> list[Path]:
    """Steam's steamapps folders: the main one and any other libraries listed in libraryfolders.vdf."""
    home = home or Path.home()
    roots = [home / ".local/share/Steam", home / ".steam/steam",
             home / ".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    found = []
    for root in roots:
        steamapps = root / "steamapps"
        candidates = [steamapps]
        try:
            for line in (steamapps / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace").splitlines():
                match = VDF_VALUE_RE.match(line)
                if match and match["key"] == "path":
                    candidates.append(Path(match["value"].replace("\\\\", "\\")) / "steamapps")
        except OSError:
            pass
        for folder in candidates:
            try:
                resolved = folder.resolve()
            except OSError:
                continue
            if resolved not in found and folder.is_dir():
                found.append(resolved)
    return found


def steam_game_name(window_class: str, home: Path | None = None) -> str:
    """A Steam game's name from its window class: steam_app_8800 -> "Sid Meier's Civilization IV: Beyond the Sword"."""
    match = STEAM_GAME_RE.match(window_class or "")
    if not match:
        return ""
    for steamapps in steam_libraries(home):
        try:
            text = (steamapps / f"appmanifest_{match[1]}.acf").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            found = VDF_VALUE_RE.match(line)
            if found and found["key"] == "name":
                return found["value"].replace('\\"', '"').strip()
    return ""


def known_name(window_class: str, desktop_file: str = "") -> str:
    """The app's menu name or Steam game name; "" if neither is known (then a rule keeps the name it has)."""
    return desktop_name(desktop_file) or steam_game_name(window_class)


def app_name(window_class: str, desktop_file: str = "", caption: str = "") -> str:
    """What to call an app: its menu name, a Steam game's name, its window title, or else its window class."""
    name = known_name(window_class, desktop_file) or caption or window_class
    return " ".join(name.split())[:80]


def parse_open_windows(text: str, skip: tuple[str, ...] = (SCRIPT_ID,)) -> list[dict]:
    """KWin's list of open windows (JSON from the one-time script) -> one entry per app, sorted by name:
    [{"wmclass", "app", "named", "monitor", "desktop"}] ("named": the app's real name is known, not just a window
    title; "monitor"/"desktop": where its first window is now)."""
    try:
        windows = json.loads(text)
    except ValueError:
        return []
    apps = {}
    for window in windows if isinstance(windows, list) else []:
        if not isinstance(window, dict):
            continue
        window_class = window.get("windowClass")
        if not isinstance(window_class, str) or not valid_class(window_class) or window_class in skip or window_class in apps:
            continue
        desktops = window.get("desktops") if isinstance(window.get("desktops"), list) else []
        apps[window_class] = {"wmclass": window_class,
                              "app": app_name(window_class, str(window.get("desktopFile") or ""),
                                              str(window.get("caption") or "")),
                              "named": bool(known_name(window_class, str(window.get("desktopFile") or ""))),
                              "monitor": str(window.get("monitor") or "") or None,
                              "desktop": str(desktops[0]) if len(desktops) == 1 else None}
    return sorted(apps.values(), key=lambda a: a["app"].casefold())


def parse_monitors(text: str) -> list[dict]:
    """kscreen-doctor -j -> [{"name", "index", "label"}] in priority order; index is what window rules use."""
    try:
        outputs = json.loads(text).get("outputs", [])
    except (ValueError, AttributeError):
        return []
    active = [o for o in outputs if isinstance(o, dict) and o.get("enabled") and o.get("connected")
              and MONITOR_RE.match(str(o.get("name", "")))]
    active.sort(key=lambda o: (o.get("priority") or 99))
    by_position = sorted(active, key=lambda o: ((o.get("pos") or {}).get("x", 0), (o.get("pos") or {}).get("y", 0)))
    xs = [(o.get("pos") or {}).get("x", 0) for o in by_position]
    names = {2: ["Left Monitor", "Right Monitor"], 3: ["Left Monitor", "Middle Monitor", "Right Monitor"]}
    result = []
    for index, output in enumerate(active):
        place = by_position.index(output)
        if len(set(xs)) == len(xs) and len(active) in names:
            label = names[len(active)][place]
        else:
            label = f"Monitor {place + 1}"
        result.append({"name": output["name"], "index": index, "label": f"{label} ({output['name']})",
                       "place": place})
    return sorted(result, key=lambda m: m["place"])          # listed left to right, like the window menu


def monitors() -> list[dict]:
    try:
        text = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_monitors(text)


# ----- telling KWin -----
def kwin(path: str, interface: str, method: str, *args) -> None:
    """Send KWin a request without waiting for an answer (never freezes, even when KWin doesn't reply)."""
    message = QDBusMessage.createMethodCall("org.kde.KWin", path, interface, method)
    message.setArguments(list(args))
    QDBusConnection.sessionBus().send(message)


# Rules act when an app opens; this moves the windows that are already open (a one-time KWin script)
MOVE_SCRIPT = """// Chameleon Monitors: move one app's open windows, then this script is unloaded
const want = %s;
workspace.windowList().forEach(function (window) {
    if (String(window.resourceClass) !== want.windowClass || !window.normalWindow) {
        return;
    }
    if (want.monitor) {
        const screen = workspace.screens.filter(function (s) { return s.name === want.monitor; })[0];
        if (screen) {
            workspace.sendClientToScreen(window, screen);
        }
    }
    if (want.desktop) {
        const desktop = workspace.desktops.filter(function (d) { return d.id === want.desktop; })[0];
        if (desktop) {
            window.desktops = [desktop];
        }
    }
});
"""


def move_script(window_class: str, monitor: str | None = None, desktop: str | None = None) -> str:
    """The one-time script's code; the values go in as JSON, so nothing in them can become code."""
    return MOVE_SCRIPT % json.dumps({"windowClass": window_class, "monitor": monitor, "desktop": desktop})


def move_open_windows(window_class: str, monitor: str | None = None, desktop: str | None = None) -> bool:
    """Ask KWin to move this app's open windows now. False when KWin couldn't be asked."""
    if not monitor and not desktop:
        return True
    return run_once("move", move_script(window_class, monitor, desktop))


# The open windows, for "Add an Open App": the script sends KWin's list back to the window over D-Bus
LIST_SCRIPT = """// Chameleon Monitors: send the list of open windows back to the Chameleon Monitors window, once
const reply = %s;
const found = [];
workspace.windowList().forEach(function (window) {
    if (!window.normalWindow || window.specialWindow || window.skipTaskbar || !window.resourceClass) {
        return;
    }
    found.push({
        windowClass: String(window.resourceClass),
        desktopFile: String(window.desktopFileName || ""),
        caption: String(window.caption || ""),
        monitor: window.output ? String(window.output.name) : "",
        desktops: (window.desktops || []).map(function (d) { return String(d.id); })
    });
});
callDBus(reply.service, reply.path, reply.iface, "OpenWindows", JSON.stringify(found));
"""
WINDOW_PATH = "/Window"
WINDOW_IFACE = DBUS_NAME + ".Window"


def list_script(service: str) -> str:
    """The list script's code, answering to this D-Bus connection (values go in as JSON, never as code)."""
    return LIST_SCRIPT % json.dumps({"service": service, "path": WINDOW_PATH, "iface": WINDOW_IFACE})


def run_once(kind: str, code: str) -> bool:
    """Run a one-time KWin script; it's unloaded and its file deleted a few seconds later. False if KWin
    couldn't be asked."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    name = f"{SCRIPT_ID}-{kind}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    script = runtime / f"{name}.js"

    def clean_up() -> None:
        kwin("/Scripting", "org.kde.kwin.Scripting", "unloadScript", name)
        script.unlink(missing_ok=True)

    try:
        script.write_text(code, encoding="utf-8")
    except OSError:
        return False
    bus = QDBusConnection.sessionBus()
    load = QDBusMessage.createMethodCall("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript")
    load.setArguments([str(script), name])
    reply = bus.call(load, QDBus.CallMode.Block, 3000)           # wait at most 3 seconds for its number
    number = int(reply.arguments()[0]) if reply.type() == QDBusMessage.MessageType.ReplyMessage \
        and reply.arguments() else -1
    if number < 0:                                               # not loaded (or KWin didn't answer)
        script.unlink(missing_ok=True)
        return False
    # Not /Scripting/Script<number>.run: KWin numbers scripts by how many are loaded, so the number can be
    # one an already running script has, and then this one never runs. start() runs every loaded script
    # that isn't running yet (the others are left as they are).
    kwin("/Scripting", "org.kde.kwin.Scripting", "start")
    # KWin reads and runs the file in the background: unload it and delete the file a little later
    QTimer.singleShot(5000, clean_up)
    return True


def sync_script(path: Path | None = None, reload: bool = False) -> None:
    """Give the KWin script the current choices (for its check marks), and reload KWin's rules."""
    choices = {}
    for rule in remembered(path):
        choice = {"monitor": rule["monitor"], "desktop": rule["desktop"]}
        choices[rule["wmclass"]] = {k: v for k, v in choice.items() if v}
    mirror = json.dumps(choices, sort_keys=True)
    kwinrc = config_dir() / "kwinrc"
    if read_config(kwinrc).get(f"Script-{SCRIPT_ID}", "Remembered", fallback=None) != mirror:
        kwrite(kwinrc, f"Script-{SCRIPT_ID}", "Remembered", mirror)
        reload = True
    kwin("/KWin", "org.kde.KWin", "reconfigure")
    if reload:                      # the script reads its settings when it starts
        kwin("/Scripting", "org.kde.kwin.Scripting", "unloadScript", SCRIPT_ID)
        kwin("/Scripting", "org.kde.kwin.Scripting", "start")


def script_enabled() -> bool:
    value = read_config(config_dir() / "kwinrc").get("Plugins", f"{SCRIPT_ID}Enabled", fallback="")
    return value.strip().lower() not in ("false", "0", "no")


def enable_script() -> None:
    kwrite(config_dir() / "kwinrc", "Plugins", f"{SCRIPT_ID}Enabled", "true")
    kwin("/Scripting", "org.kde.kwin.Scripting", "start")


# ----- the D-Bus helper the KWin script calls -----
@pyqtClassInfo("D-Bus Interface", DBUS_NAME)
class Adaptor(QDBusAbstractAdaptor):
    def __init__(self, owner: QObject, idle: QTimer) -> None:
        super().__init__(owner)
        self.idle = idle

    @pyqtSlot(str, str, str, str, result=str)
    def Remember(self, window_class: str, desktop_file: str, index: str, monitor: str) -> str:
        return self._run(lambda: remember(window_class, known_name(window_class, desktop_file), int(index), monitor))

    @pyqtSlot(str, result=str)
    def Forget(self, window_class: str) -> str:
        return self._run(forget, window_class)

    @pyqtSlot(str, str, str, str, result=str)
    def RememberDesktop(self, window_class: str, desktop_file: str, desktop_id: str, name: str) -> str:
        return self._run(lambda: remember_desktop(window_class, known_name(window_class, desktop_file), desktop_id, name))

    @pyqtSlot(str, result=str)
    def ForgetDesktop(self, window_class: str) -> str:
        return self._run(forget_desktop, window_class)

    def _run(self, action, *args) -> str:
        self.idle.start()
        try:
            action(*args)
            # the script already knows (it changed its own check marks): only KWin's rules need reloading
            sync_script(reload=False)
            return "ok"
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            return f"error: {error}"


class OpenWindowsInbox(QObject):
    """Where the window receives KWin's list of open windows."""
    received = pyqtSignal(str)


@pyqtClassInfo("D-Bus Interface", WINDOW_IFACE)
class WindowAdaptor(QDBusAbstractAdaptor):
    def __init__(self, inbox: OpenWindowsInbox) -> None:
        super().__init__(inbox)
        self.inbox = inbox

    @pyqtSlot(str)
    def OpenWindows(self, text: str) -> None:
        if len(text) <= 1_000_000:
            self.inbox.received.emit(text)


def run_service() -> int:
    app = QCoreApplication(sys.argv)
    idle = QTimer(singleShot=True, interval=IDLE_QUIT_MS)
    idle.timeout.connect(app.quit)                  # D-Bus starts it again when needed
    owner = QObject()
    Adaptor(owner, idle)
    bus = QDBusConnection.sessionBus()
    if not bus.registerObject("/", owner) or not bus.registerService(DBUS_NAME):
        print("Chameleon Monitors: the D-Bus name is taken or the session bus is missing", file=sys.stderr)
        return 1
    idle.start()
    return app.exec()


# ----- the window -----
def monitor_options(screens: list[dict], current: str | None) -> tuple[list[dict], int]:
    """The Monitor menu for one app: [{"text", "value"}] and the chosen entry. value: a monitor's name, "any",
    or "" for a monitor that isn't connected now (shown so the choice isn't lost)."""
    options = [{"text": "Any monitor", "value": "any"}] + [{"text": m["label"], "value": m["name"]} for m in screens]
    if not current:
        return options, 0
    index = next((i + 1 for i, m in enumerate(screens) if m["name"] == current), -1)
    if index < 0:
        options.append({"text": f"{current} (not connected)", "value": ""})
        index = len(options) - 1
    return options, index


def desktop_options(desktops: list[dict], current: str | None, current_name: str | None) -> tuple[list[dict], int]:
    """The Desktop menu for one app, like monitor_options (value: a desktop's id, "any" or "")."""
    options = [{"text": "Any desktop", "value": "any"}] + [{"text": d["name"], "value": d["id"]} for d in desktops]
    if not current:
        return options, 0
    index = next((i + 1 for i, d in enumerate(desktops) if d["id"] == current), -1)
    if index < 0:
        options.append({"text": f"{current_name or current} (removed)", "value": ""})
        index = len(options) - 1
    return options, index


class Backend(QObject):
    """What the QML window (qml/Main.qml, Kirigami and Kirigami Addons) shows and does."""

    changed = pyqtSignal()
    # text, kind (positive, error, information)
    message = pyqtSignal(str, str)
    # KWin's open apps for "Add an Open App": [{"wmclass", "app", "named", "remembered"}], or "" + a reason
    openApps = pyqtSignal("QVariantList", str)

    def __init__(self) -> None:
        super().__init__()
        self._rules: list[dict] = []
        self._enabled = True
        self._monitor_choices: list[dict] = []
        self._desktop_choices: list[dict] = []
        self.inbox = OpenWindowsInbox(self)
        WindowAdaptor(self.inbox)
        QDBusConnection.sessionBus().registerObject(WINDOW_PATH, self.inbox)
        self.inbox.received.connect(self._received)
        self.wait = QTimer(self, singleShot=True, interval=4000)
        self.wait.timeout.connect(lambda: self.openApps.emit(
            [], "KWin didn't send the list of open windows. Try again, or choose from the app's window menu."))
        self.reload()

    @pyqtProperty("QVariantList", notify=changed)
    def rules(self) -> list:
        return self._rules

    @pyqtProperty(bool, notify=changed)
    def scriptEnabled(self) -> bool:
        return self._enabled

    @pyqtProperty("QVariantList", notify=changed)
    def monitorChoices(self) -> list:
        return self._monitor_choices

    @pyqtProperty("QVariantList", notify=changed)
    def desktopChoices(self) -> list:
        return self._desktop_choices

    @pyqtProperty(str, constant=True)
    def appName(self) -> str:
        return APP_NAME

    @pyqtProperty(str, constant=True)
    def version(self) -> str:
        return VERSION

    @pyqtSlot()
    def reload(self) -> None:
        screens, desktops = monitors(), virtual_desktops()
        rows = []
        for rule in remembered():
            m_options, m_index = monitor_options(screens, rule["monitor"])
            d_options, d_index = desktop_options(desktops, rule["desktop"], rule["desktop_name"])
            rows.append({"wmclass": rule["wmclass"], "app": rule["app"], "monitorOptions": m_options,
                         "monitorIndex": m_index, "desktopOptions": d_options, "desktopIndex": d_index})
        enabled = script_enabled()
        choices = (monitor_options(screens, None)[0], desktop_options(desktops, None, None)[0])
        if rows != self._rules or enabled != self._enabled or choices != (self._monitor_choices, self._desktop_choices):
            self._rules, self._enabled = rows, enabled
            self._monitor_choices, self._desktop_choices = choices
            self.changed.emit()

    def _apply(self, window_class: str, app: str, **change) -> None:
        try:
            update(window_class, app, **change)
            sync_script(reload=True)          # the window menu's check marks follow
            # the app's open windows go there now, as they do from the window menu
            monitor, desktop = change.get("monitor"), change.get("desktop")
            move_open_windows(window_class, monitor[1] if monitor else None, desktop[0] if desktop else None)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            self.message.emit(f"Couldn't save the change: {error}", "error")
        QTimer.singleShot(0, self.reload)     # not while the menu that sent this is still closing

    def _monitor(self, value: str):
        screen = next((m for m in monitors() if m["name"] == value), None)
        return KEEP if not value or (value != "any" and not screen) else \
            None if value == "any" else (screen["index"], screen["name"])

    def _desktop(self, value: str):
        desktop = next((d for d in virtual_desktops() if d["id"] == value), None)
        return KEEP if not value or (value != "any" and not desktop) else \
            None if value == "any" else (desktop["id"], desktop["name"])

    @pyqtSlot(str, str)
    def setMonitor(self, window_class: str, value: str) -> None:
        monitor = self._monitor(value)
        if monitor is not KEEP:
            self._apply(window_class, "", monitor=monitor)

    @pyqtSlot(str, str)
    def setDesktop(self, window_class: str, value: str) -> None:
        desktop = self._desktop(value)
        if desktop is not KEEP:
            self._apply(window_class, "", desktop=desktop)

    @pyqtSlot(str)
    def remove(self, window_class: str) -> None:
        try:
            forget_all(window_class)
            sync_script(reload=True)
        except (OSError, subprocess.SubprocessError) as error:
            self.message.emit(f"Couldn't remove the rule: {error}", "error")
        self.reload()

    @pyqtSlot()
    def turnOn(self) -> None:
        try:
            enable_script()
        except (OSError, subprocess.SubprocessError) as error:
            self.message.emit(f"Couldn't turn it on: {error}", "error")
        self.reload()

    @pyqtSlot()
    def openWindowRules(self) -> None:
        subprocess.Popen(["systemsettings", "kcm_kwinrules"])

    @pyqtSlot()
    def askForOpenApps(self) -> None:
        """Ask KWin for the open windows; the answer comes as openApps."""
        service = QDBusConnection.sessionBus().baseService()
        if service and run_once("list", list_script(service)):
            self.wait.start()
        else:
            self.openApps.emit([], "Couldn't ask KWin for the open windows.")

    def _received(self, text: str) -> None:
        if not self.wait.isActive():
            return                            # an answer to an earlier request, or too late
        self.wait.stop()
        ours = {r["wmclass"] for r in remembered()}
        apps = [dict(found, remembered=found["wmclass"] in ours) for found in parse_open_windows(text)]
        self.openApps.emit(apps, "" if apps else "No open app windows were found.")

    @pyqtSlot(str, str, bool, str, str)
    def addApp(self, window_class: str, app: str, named: bool, monitor_value: str, desktop_value: str) -> None:
        monitor, desktop = self._monitor(monitor_value), self._desktop(desktop_value)
        change = {k: v for k, v in (("monitor", monitor), ("desktop", desktop)) if v is not KEEP}
        if not any(v is not None for v in change.values()):
            return
        # a window title only names a new rule; a remembered app keeps its name unless its real one is known
        known = named or not any(r["wmclass"] == window_class for r in remembered())
        self._apply(window_class, app if known else "", **change)
        self.message.emit(f"{app} will open there from now on.", "positive")


def run_window() -> int:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QIcon
    from PyQt6.QtQml import QQmlApplicationEngine
    from PyQt6.QtWidgets import QApplication

    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "org.kde.desktop")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Gumshoe.Tech")
    app.setDesktopFileName("chameleon-monitors")
    app.setWindowIcon(QIcon.fromTheme("chameleon-monitors"))
    try:
        sync_script()                # the script's check marks follow the rules, even ones removed elsewhere
    except (OSError, subprocess.SubprocessError):
        pass
    backend = Backend()
    engine = QQmlApplicationEngine()
    engine.setInitialProperties({"backend": backend})
    engine.load(QUrl.fromLocalFile(str(qml_file())))
    if not engine.rootObjects():
        print("The window couldn't be loaded. Are kf6-kirigami-imports and kirigami-addons6 installed?",
              file=sys.stderr)
        return 1
    return app.exec()


def qml_file() -> Path:
    return Path(__file__).resolve().with_name("qml") / "Main.qml"


if __name__ == "__main__":
    sys.exit(run_service() if "--service" in sys.argv[1:] else run_window())
