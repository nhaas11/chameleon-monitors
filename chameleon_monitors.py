#!/usr/bin/env python3
"""Chameleon Monitors: choose which monitor an app opens on.

Part of Chameleon Tweaks. A KWin script adds "Always Open on …" to every window's menu (Extensions). Choosing
a monitor saves an ordinary KDE window rule (kwinrulesrc): "Screen: apply initially" for the app's window class.
KWin scripts can't write settings, so the script asks this program over D-Bus (--service, started by D-Bus
when needed). Without arguments it opens a small window that lists the remembered apps.

Rules are written with kwriteconfig6, KDE's own tool, so the rest of kwinrulesrc (your other rules) stays
exactly as it is. Our rules are recognised by their description: "<App> on <monitor> (Chameleon Monitors)".
"""
import configparser
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QObject, QTimer, pyqtClassInfo, pyqtSlot
from PyQt6.QtDBus import QDBusAbstractAdaptor, QDBusConnection, QDBusMessage

APP_NAME = "Chameleon Monitors"
VERSION = "0.1"
SCRIPT_ID = "chameleon-monitors"
DBUS_NAME = "tech.gumshoe.ChameleonMonitors"
MARK = " (Chameleon Monitors)"
DESCRIPTION_RE = re.compile(r"^(?P<app>.*) on (?P<monitor>[^ ]+) \(Chameleon Monitors\)$")
SCREEN_APPLY_INITIALLY = "3"     # KWin rule policy: set when the window opens; you can still move it
MATCH_EXACT = "1"
MONITOR_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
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


def remembered(path: Path | None = None) -> list[dict]:
    """Our rules: [{"id", "app", "monitor", "wmclass", "screen"}], in kwinrulesrc order."""
    parser = read_config(path or rules_file())
    result = []
    for group in parser.sections():
        description = parser.get(group, "Description", fallback="")
        match = DESCRIPTION_RE.match(description)
        if not match or not parser.has_option(group, "wmclass"):
            continue
        result.append({"id": group, "app": match["app"], "monitor": match["monitor"],
                       "wmclass": parser.get(group, "wmclass"), "screen": parser.get(group, "screen", fallback="")})
    return result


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


def remember(window_class: str, app: str, index: int, monitor: str, path: Path | None = None) -> str:
    """Save (or update) the rule that opens this app on this monitor. Returns the rule's id."""
    path = path or rules_file()
    if not valid_class(window_class):
        raise ValueError("unusable window class")
    if not MONITOR_RE.match(monitor) or not 0 <= index < 16:
        raise ValueError("unusable monitor")
    existing = next((r for r in remembered(path) if r["wmclass"] == window_class), None)
    app = " ".join((app or (existing["app"] if existing else "") or window_class).split())[:80]
    rule_id = existing["id"] if existing else str(uuid.uuid4())
    for key, value in (("Description", f"{app} on {monitor}{MARK}"), ("screen", str(index)),
                       ("screenrule", SCREEN_APPLY_INITIALLY), ("wmclass", window_class),
                       ("wmclassmatch", MATCH_EXACT)):
        kwrite(path, rule_id, key, value)
    key, rules = rule_order(read_config(path))
    if rule_id not in rules:
        write_order(path, key, rules + [rule_id])
    return rule_id


def forget(window_class: str, path: Path | None = None) -> int:
    """Remove our rules for this app (never anyone else's). Returns how many."""
    path = path or rules_file()
    ours = [r for r in remembered(path) if r["wmclass"] == window_class]
    parser = read_config(path)
    for rule in ours:
        for key in list(parser.options(rule["id"])):
            kwrite(path, rule["id"], key, None)
    if ours:
        key, rules = rule_order(read_config(path))
        write_order(path, key, [r for r in rules if r not in {o["id"] for o in ours}])
    return len(ours)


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


def sync_script(path: Path | None = None, reload: bool = False) -> None:
    """Give the KWin script the current choices (for its check marks), and reload KWin's rules."""
    mirror = json.dumps({r["wmclass"]: r["monitor"] for r in remembered(path)}, sort_keys=True)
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
        self.idle.start()
        try:
            remember(window_class, desktop_name(desktop_file), int(index), monitor)
            # the script already knows (it changed its own check marks): only KWin's rules need reloading
            sync_script(reload=False)
            return "ok"
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            return f"error: {error}"

    @pyqtSlot(str, result=str)
    def Forget(self, window_class: str) -> str:
        self.idle.start()
        try:
            forget(window_class)
            sync_script(reload=False)
            return "ok"
        except (OSError, subprocess.SubprocessError) as error:
            return f"error: {error}"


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
    from PyQt6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                                 QPushButton, QScrollArea, QVBoxLayout, QWidget)

    class Window(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(APP_NAME)
            self.resize(620, 480)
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
            how = QLabel("Choose a monitor right from the app's window: <b>right-click its title bar</b>, open "
                         "<b>Extensions</b> and pick <b>Always Open on …</b> The window moves there, and the app "
                         "opens on that monitor from then on. <b>Open on Any Monitor</b> undoes it.")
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
            heading = QLabel("<b>Remembered apps</b>")
            box_layout.addWidget(heading)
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
            self.load()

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
            if not rules:
                empty = QLabel("No apps yet. Right-click a window's title bar to choose its monitor.")
                empty.setWordWrap(True)
                empty.setStyleSheet("color: palette(placeholder-text);")
                column.addWidget(empty)
            for rule in rules:
                row = QHBoxLayout()
                text = QLabel(f"<b>{_html(rule['app'])}</b><br>"
                              f"<span style='color: gray'>{_html(rule['wmclass'])}</span>")
                row.addWidget(text, 1)
                choice = QComboBox()
                choice.setToolTip("The monitor this app opens on")
                for screen in screens:
                    choice.addItem(screen["label"], screen)
                current = next((i for i, m in enumerate(screens) if m["name"] == rule["monitor"]), -1)
                if current < 0:                  # its monitor isn't connected now: show it, keep it
                    choice.addItem(f"{rule['monitor']} (not connected)", None)
                    current = choice.count() - 1
                choice.setCurrentIndex(current)
                choice.currentIndexChanged.connect(lambda _i, r=rule, c=choice: self.change(r, c.currentData()))
                row.addWidget(choice)
                remove = QPushButton("Remove")
                remove.clicked.connect(lambda _=False, r=rule: self.remove(r))
                row.addWidget(remove)
                column.addLayout(row)
            column.addStretch(1)
            self.scroll.setWidget(holder)

        def change(self, rule: dict, screen: dict | None) -> None:
            if not screen or screen["name"] == rule["monitor"]:
                return
            try:
                remember(rule["wmclass"], rule["app"], screen["index"], screen["name"])
                sync_script(reload=True)          # the menu's check marks follow
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                QMessageBox.warning(self, APP_NAME, f"Couldn't change the monitor: {error}")
            QTimer.singleShot(0, self.load)       # not while the drop-down that sent this is in use

        def remove(self, rule: dict) -> None:
            try:
                forget(rule["wmclass"])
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
