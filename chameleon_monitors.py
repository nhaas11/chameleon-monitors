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

from PyQt6.QtCore import QCoreApplication, QObject, QTimer, pyqtClassInfo, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBus, QDBusAbstractAdaptor, QDBusConnection, QDBusMessage

APP_NAME = "Chameleon Monitors"
VERSION = "0.3"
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
def run_window() -> int:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                                 QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                                 QPushButton, QScrollArea, QVBoxLayout, QWidget)

    def monitor_combo(screens: list[dict], current: str | None) -> QComboBox:
        combo = QComboBox()
        combo.addItem("Any monitor", "any")
        for screen in screens:
            combo.addItem(screen["label"], screen)
        index = next((i + 1 for i, m in enumerate(screens) if current and m["name"] == current), 0)
        combo.setCurrentIndex(index)
        return combo

    def desktop_combo(desktops: list[dict], current: str | None) -> QComboBox:
        combo = QComboBox()
        combo.addItem("Any desktop", "any")
        for desktop in desktops:
            combo.addItem(desktop["name"], desktop)
        index = next((i + 1 for i, d in enumerate(desktops) if current and d["id"] == current), 0)
        combo.setCurrentIndex(index)
        return combo

    class AddDialog(QDialog):
        """Add an Open App: pick one of the open apps (full-screen games too) and where it should open."""

        def __init__(self, parent: QWidget, inbox: OpenWindowsInbox) -> None:
            super().__init__(parent)
            self.setWindowTitle("Add an Open App")
            self.resize(560, 460)
            self.screens = monitors()
            self.desktops = virtual_desktops()
            self.rules = {r["wmclass"]: r for r in remembered()}
            layout = QVBoxLayout(self)
            self.status = QLabel("Asking KWin for the open windows…")
            self.status.setWordWrap(True)
            layout.addWidget(self.status)
            self.apps = QListWidget()
            self.apps.currentItemChanged.connect(self.picked)
            layout.addWidget(self.apps, 1)
            form = QFormLayout()
            self.monitor = monitor_combo(self.screens, None)
            self.desktop = desktop_combo(self.desktops, None)
            self.monitor.currentIndexChanged.connect(self.allow_save)
            self.desktop.currentIndexChanged.connect(self.allow_save)
            form.addRow("Open on monitor:", self.monitor)
            form.addRow("Open on desktop:", self.desktop)
            layout.addLayout(form)
            note = QLabel("The app's open windows move there now, and it opens there from then on.")
            note.setWordWrap(True)
            note.setStyleSheet("color: palette(placeholder-text);")
            layout.addWidget(note)
            self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save |
                                            QDialogButtonBox.StandardButton.Cancel)
            self.buttons.accepted.connect(self.accept)
            self.buttons.rejected.connect(self.reject)
            layout.addWidget(self.buttons)
            self.allow_save()
            inbox.received.connect(self.fill)
            self.timeout = QTimer(self, singleShot=True, interval=4000)
            self.timeout.timeout.connect(lambda: self.status.setText(
                "KWin didn't send the list of open windows. Try again, or choose from the app's window menu."))
            service = QDBusConnection.sessionBus().baseService()
            if service and run_once("list", list_script(service)):
                self.timeout.start()
            else:
                self.status.setText("Couldn't ask KWin for the open windows.")

        def fill(self, text: str) -> None:
            if not self.timeout.isActive():
                return                          # an answer to an earlier dialog, or too late
            self.timeout.stop()
            apps = parse_open_windows(text)
            self.apps.clear()
            for found in apps:
                rule = self.rules.get(found["wmclass"])
                item = QListWidgetItem(found["app"] + ("   (remembered)" if rule else ""))
                item.setToolTip(found["wmclass"])
                item.setData(Qt.ItemDataRole.UserRole, found)
                self.apps.addItem(item)
            self.status.setText("Pick an app:" if apps else "No open app windows were found.")

        def picked(self, item) -> None:
            found = item.data(Qt.ItemDataRole.UserRole) if item else None
            rule = self.rules.get(found["wmclass"]) if found else None
            for combo, key, items, field in ((self.monitor, "monitor", self.screens, "name"),
                                             (self.desktop, "desktop", self.desktops, "id")):
                wanted = rule[key] if rule else None
                combo.setCurrentIndex(next((i + 1 for i, x in enumerate(items) if wanted and x[field] == wanted), 0))
            self.allow_save()

        def allow_save(self) -> None:
            chosen = self.monitor.currentData() != "any" or self.desktop.currentData() != "any"
            self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(
                self.apps.currentItem() is not None and chosen)

        def choice(self) -> tuple[dict, tuple | None, tuple | None]:
            found = self.apps.currentItem().data(Qt.ItemDataRole.UserRole)
            screen, desktop = self.monitor.currentData(), self.desktop.currentData()
            monitor = None if screen == "any" else (screen["index"], screen["name"])
            return found, monitor, None if desktop == "any" else (desktop["id"], desktop["name"])

    class Window(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(APP_NAME)
            self.resize(760, 480)
            central = QWidget()
            self.setCentralWidget(central)
            outer = QVBoxLayout(central)
            outer.setContentsMargins(20, 18, 20, 18)
            outer.setSpacing(12)
            title = QLabel(APP_NAME)
            font = title.font()
            font.setPointSizeF(font.pointSizeF() * 1.8)
            font.setBold(True)
            title.setFont(font)
            outer.addWidget(title)
            how = QLabel("Choose a monitor or desktop right from the app's window: <b>right-click its title bar</b>, "
                         "open <b>Extensions</b> and pick <b>Always Open on …</b> The window moves there, and the "
                         "app opens there from then on. <b>Open on Any Monitor</b> and <b>Open on Any Desktop</b> "
                         "undo it. For full-screen games and other windows without a title bar, use <b>Add an Open "
                         "App…</b> below.")
            how.setWordWrap(True)
            outer.addWidget(how)
            self.notice = QLabel()
            self.notice.setWordWrap(True)
            outer.addWidget(self.notice)
            self.enable = QPushButton("Turn On the Window Menu Entries")
            self.enable.clicked.connect(self.turn_on)
            outer.addWidget(self.enable, 0, Qt.AlignmentFlag.AlignLeft)

            box = QFrame()
            box.setObjectName("AppsBox")
            box.setStyleSheet("#AppsBox { border: 2px solid palette(mid); border-radius: 10px; }")
            box_layout = QVBoxLayout(box)
            box_layout.setContentsMargins(12, 10, 4, 10)
            heading_row = QHBoxLayout()
            heading_row.addWidget(QLabel("<b>Remembered apps</b>"), 1)
            add = QPushButton("Add an Open App…")
            add.setToolTip("Choose from the apps that are open now, full-screen games too")
            add.clicked.connect(self.add_open_app)
            heading_row.addWidget(add)
            box_layout.addLayout(heading_row)
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setFrameShape(QFrame.Shape.NoFrame)
            box_layout.addWidget(self.scroll, 1)
            outer.addWidget(box, 1)

            bottom = QHBoxLayout()
            rules = QLabel("These are ordinary KDE window rules: they also appear in System Settings › "
                           "Window Rules, and keep working without this app.")
            rules.setWordWrap(True)
            rules.setStyleSheet("color: palette(placeholder-text);")
            bottom.addWidget(rules, 1)
            open_rules = QPushButton("Open Window Rules")
            open_rules.clicked.connect(lambda: subprocess.Popen(["systemsettings", "kcm_kwinrules"]))
            bottom.addWidget(open_rules)
            outer.addLayout(bottom)
            footer = QLabel(f"{APP_NAME} {VERSION} · part of Chameleon Tweaks")
            footer.setStyleSheet("color: palette(placeholder-text); font-size: small;")
            outer.addWidget(footer)
            self.inbox = OpenWindowsInbox(self)
            WindowAdaptor(self.inbox)
            QDBusConnection.sessionBus().registerObject(WINDOW_PATH, self.inbox)
            self.load()

        def add_open_app(self) -> None:
            dialog = AddDialog(self, self.inbox)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            found, monitor, desktop = dialog.choice()
            # a window title only names a new rule; a remembered app keeps its name unless its real one is known
            known = found["named"] or not any(r["wmclass"] == found["wmclass"] for r in remembered())
            self.apply({"wmclass": found["wmclass"], "app": found["app"] if known else ""},
                       monitor=monitor, desktop=desktop)

        def load(self) -> None:
            enabled = script_enabled()
            self.enable.setVisible(not enabled)
            self.notice.setText("" if enabled else "The window menu entries are turned off "
                                                   "(System Settings › KWin Scripts).")
            self.notice.setVisible(not enabled)
            holder = QWidget()
            column = QVBoxLayout(holder)
            column.setContentsMargins(0, 0, 8, 0)
            rules = remembered()
            screens = monitors()
            desktops = virtual_desktops()
            if not rules:
                empty = QLabel("No apps yet. Right-click a window's title bar to choose its monitor or desktop, "
                               "or click Add an Open App…")
                empty.setWordWrap(True)
                empty.setStyleSheet("color: palette(placeholder-text);")
                column.addWidget(empty)
            for rule in rules:
                row = QHBoxLayout()
                text = QLabel(f"<b>{_html(rule['app'])}</b><br>"
                              f"<span style='color: gray'>{_html(rule['wmclass'])}</span>")
                row.addWidget(text, 1)
                screen_choice = QComboBox()
                screen_choice.setToolTip("The monitor this app opens on")
                screen_choice.addItem("Any monitor", "any")
                for screen in screens:
                    screen_choice.addItem(screen["label"], screen)
                current = 0
                if rule["monitor"]:
                    current = next((i + 1 for i, m in enumerate(screens) if m["name"] == rule["monitor"]), -1)
                    if current < 0:              # its monitor isn't connected now: show it, keep it
                        screen_choice.addItem(f"{rule['monitor']} (not connected)", None)
                        current = screen_choice.count() - 1
                screen_choice.setCurrentIndex(current)
                screen_choice.currentIndexChanged.connect(
                    lambda _i, r=rule, c=screen_choice: self.change_monitor(r, c.currentData()))
                row.addWidget(screen_choice)
                desktop_choice = QComboBox()
                desktop_choice.setToolTip("The virtual desktop this app opens on")
                desktop_choice.addItem("Any desktop", "any")
                for desktop in desktops:
                    desktop_choice.addItem(desktop["name"], desktop)
                current = 0
                if rule["desktop"]:
                    current = next((i + 1 for i, d in enumerate(desktops) if d["id"] == rule["desktop"]), -1)
                    if current < 0:              # that desktop was removed: show it, keep it
                        desktop_choice.addItem(f"{rule['desktop_name']} (removed)", None)
                        current = desktop_choice.count() - 1
                desktop_choice.setCurrentIndex(current)
                desktop_choice.currentIndexChanged.connect(
                    lambda _i, r=rule, c=desktop_choice: self.change_desktop(r, c.currentData()))
                row.addWidget(desktop_choice)
                remove = QPushButton("Remove")
                remove.clicked.connect(lambda _=False, r=rule: self.remove(r))
                row.addWidget(remove)
                column.addLayout(row)
            column.addStretch(1)
            self.scroll.setWidget(holder)

        def change_monitor(self, rule: dict, screen) -> None:
            if screen is None:
                return
            monitor = None if screen == "any" else (screen["index"], screen["name"])
            self.apply(rule, monitor=monitor)

        def change_desktop(self, rule: dict, desktop) -> None:
            if desktop is None:
                return
            self.apply(rule, desktop=None if desktop == "any" else (desktop["id"], desktop["name"]))

        def apply(self, rule: dict, **change) -> None:
            try:
                update(rule["wmclass"], rule["app"], **change)
                sync_script(reload=True)          # the menu's check marks follow
                # and the app's open windows go there now, as they do from the window menu
                monitor, desktop = change.get("monitor"), change.get("desktop")
                move_open_windows(rule["wmclass"], monitor[1] if monitor else None, desktop[0] if desktop else None)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, APP_NAME, f"Couldn't save the change: {error}")
            QTimer.singleShot(0, self.load)       # not while the drop-down that sent this is in use

        def remove(self, rule: dict) -> None:
            try:
                forget_all(rule["wmclass"])
                sync_script(reload=True)
            except (OSError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, APP_NAME, f"Couldn't remove the rule: {error}")
            self.load()

        def turn_on(self) -> None:
            try:
                enable_script()
            except (OSError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, APP_NAME, f"Couldn't turn it on: {error}")
            self.load()

        def changeEvent(self, event) -> None:
            super().changeEvent(event)
            if event.type() == event.Type.ActivationChange and self.isActiveWindow():
                self.load()          # rules may have changed from the window menu meanwhile

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Gumshoe.Tech")
    app.setDesktopFileName("chameleon-monitors")
    app.setWindowIcon(QIcon.fromTheme("chameleon-monitors"))
    try:
        sync_script()                # the script's check marks follow the rules, even ones removed elsewhere
    except (OSError, subprocess.SubprocessError):
        pass
    window = Window()
    window.show()
    return app.exec()


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


if __name__ == "__main__":
    sys.exit(run_service() if "--service" in sys.argv[1:] else run_window())
