"""Tests for writing and removing window rules (on copies, never the real kwinrulesrc)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chameleon_monitors as cm  # noqa: E402

OTHER_RULE = """[79ee2b48-7b35-406f-8a4f-583aa9da990b]
Description=DR Left
position=0,0
positionrule=3
wmclass=resolve
wmclassmatch=1

[General]
Order=79ee2b48-7b35-406f-8a4f-583aa9da990b
"""


DESK1 = "7ee66d28-858f-4e78-b70e-039d0e468607"
DESK2 = "a669843b-f20f-4f8a-b833-74bf90ced32c"


class RuleTests(unittest.TestCase):
    def setUp(self):
        import os
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name, "kwinrulesrc")
        self.path.write_text(OTHER_RULE)
        # Desktop names come from kwinrc: use a pretend one, never the real settings
        Path(self.tmp.name, "kwinrc").write_text(f"[Desktops]\nId_1={DESK1}\nId_2={DESK2}\nName_2=Work\n")
        self.old_config = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name

    def tearDown(self):
        import os
        if self.old_config is None:
            del os.environ["XDG_CONFIG_HOME"]
        else:
            os.environ["XDG_CONFIG_HOME"] = self.old_config
        self.tmp.cleanup()

    def test_remember_update_forget(self):
        rule = cm.remember("firefox", "Firefox", 1, "HDMI-A-1", self.path)
        parser = cm.read_config(self.path)
        self.assertEqual(parser.get(rule, "screen"), "1")
        self.assertEqual(parser.get(rule, "screenrule"), "3")
        self.assertEqual(parser.get(rule, "wmclass"), "firefox")
        self.assertEqual(parser.get("General", "Order"), f"79ee2b48-7b35-406f-8a4f-583aa9da990b,{rule}")
        self.assertEqual(cm.remembered(self.path),
                         [{"id": rule, "app": "Firefox", "monitor": "HDMI-A-1", "wmclass": "firefox", "screen": "1",
                           "desktop": None, "desktop_name": None}])

        # Choosing another monitor updates the same rule; an empty name keeps the old one
        again = cm.remember("firefox", "", 0, "DP-1", self.path)
        self.assertEqual(again, rule)
        self.assertEqual(cm.remembered(self.path)[0]["monitor"], "DP-1")
        self.assertEqual(cm.remembered(self.path)[0]["app"], "Firefox")
        self.assertEqual(cm.read_config(self.path).get("General", "Order").count(rule), 1)

        self.assertEqual(cm.forget("firefox", self.path), 1)
        self.assertEqual(self.path.read_text().strip(), OTHER_RULE.strip())     # the other rule is untouched
        self.assertEqual(cm.forget("firefox", self.path), 0)

    def test_monitor_and_desktop_share_one_rule(self):
        rule = cm.remember("firefox", "Firefox", 1, "DP-1", self.path)
        self.assertEqual(cm.remember_desktop("firefox", "", DESK2, "Work", self.path), rule)
        parser = cm.read_config(self.path)
        self.assertEqual((parser.get(rule, "desktops"), parser.get(rule, "desktopsrule")), (DESK2, "3"))
        self.assertEqual(parser.get(rule, "screen"), "1")
        self.assertEqual(parser.get(rule, "Description"), "Firefox on DP-1, desktop “Work” (Chameleon Monitors)")
        found = cm.remembered(self.path)[0]
        self.assertEqual((found["monitor"], found["desktop"], found["desktop_name"]), ("DP-1", DESK2, "Work"))

        # "Any monitor": the desktop stays, the monitor keys go
        self.assertEqual(cm.forget("firefox", self.path), 1)
        parser = cm.read_config(self.path)
        self.assertFalse(parser.has_option(rule, "screen") or parser.has_option(rule, "screenrule"))
        self.assertEqual(parser.get(rule, "Description"), "Firefox on desktop “Work” (Chameleon Monitors)")
        found = cm.remembered(self.path)[0]
        self.assertEqual((found["monitor"], found["desktop"]), (None, DESK2))

        # Desktop 1 has no name of its own: "Desktop 1"
        cm.remember_desktop("firefox", "", DESK1, "Desktop 1", self.path)
        self.assertEqual(cm.remembered(self.path)[0]["desktop_name"], "Desktop 1")

        # "Any desktop" too: nothing left, so the rule goes and the file is as it was
        self.assertEqual(cm.forget_desktop("firefox", self.path), 1)
        self.assertEqual(self.path.read_text().strip(), OTHER_RULE.strip())
        self.assertEqual(cm.forget_desktop("firefox", self.path), 0)

    def test_renamed_desktop_shows_its_new_name(self):
        cm.remember_desktop("kate", "Kate", DESK2, "Old name", self.path)
        self.assertEqual(cm.remembered(self.path)[0]["desktop_name"], "Work")      # live name from kwinrc

    def test_reads_version_0_1_rules(self):
        self.path.write_text(OTHER_RULE.replace("Order=79ee2b48-7b35-406f-8a4f-583aa9da990b",
                                                "Order=79ee2b48-7b35-406f-8a4f-583aa9da990b,old") +
                             "\n[old]\nDescription=Notepadqq on HDMI-A-1 (Chameleon Monitors)\nscreen=0\n"
                             "screenrule=3\nwmclass=notepadqq\nwmclassmatch=1\n")
        found = cm.remembered(self.path)
        self.assertEqual([(r["app"], r["monitor"], r["desktop"]) for r in found], [("Notepadqq", "HDMI-A-1", None)])
        cm.remember_desktop("notepadqq", "", DESK1, "Desktop 1", self.path)
        self.assertEqual(cm.read_config(self.path).get("old", "Description"),
                         "Notepadqq on HDMI-A-1, desktop “Desktop 1” (Chameleon Monitors)")
        self.assertEqual(cm.forget_all("notepadqq", self.path), 1)
        self.assertEqual(self.path.read_text().strip(), OTHER_RULE.strip())

    def test_never_touches_other_rules(self):
        self.assertEqual(cm.forget("resolve", self.path), 0)                     # "DR Left" isn't ours
        self.assertEqual(self.path.read_text(), OTHER_RULE)

    def test_no_file_and_old_layout(self):
        self.path.unlink()
        rule = cm.remember("org.kde.dolphin", "Dolphin", 0, "DP-1", self.path)
        self.assertEqual(cm.read_config(self.path).get("General", "Order"), rule)
        self.path.write_text("[General]\ncount=0\nrules=\n")
        rule = cm.remember("kate", "Kate", 0, "DP-1", self.path)
        parser = cm.read_config(self.path)
        self.assertEqual((parser.get("General", "rules"), parser.get("General", "count")), (rule, "1"))

    def test_rejected(self):
        for args in (("ok", "x", "bad id!", "Work"), ("ok", "x", "", "Work"), ("ok", "x", DESK1, ""),
                     ("ok", "x", DESK1, "a\nb")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                cm.remember_desktop(*args, self.path)
        for args in (("", "x", 0, "DP-1"), ("a]b", "x", 0, "DP-1"), ("a\nb", "x", 0, "DP-1"),
                     ("ok", "x", 0, "DP 1"), ("ok", "x", 0, "a;b"), ("ok", "x", -1, "DP-1"), ("ok", "x", 99, "DP-1")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                cm.remember(*args, self.path)
        self.assertEqual(self.path.read_text(), OTHER_RULE)

    def test_odd_names_stay_safe(self):
        rule = cm.remember("weird=class", "A <b>name</b> = with = signs", 0, "DP-1", self.path)
        self.assertEqual(cm.read_config(self.path).get(rule, "wmclass"), "weird=class")
        self.assertEqual(cm.remembered(self.path)[0]["app"], "A <b>name</b> = with = signs")

    def test_move_script(self):
        """The one-time move script moves only that app's windows, and values can't turn into code."""
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node isn't installed")
        nasty = 'x"; moved.push("INJECTED"); "'
        harness = """
const moved = [];
const screens = [{name: "DP-1"}, {name: "HDMI-A-1"}];
const desktops = [{id: "d1"}, {id: "d2"}];
function win(cls, normal) { return {resourceClass: cls, normalWindow: normal, desktops: [desktops[0]]}; }
const windows = [win("obs", true), win("obs", false), win("kate", true), win(%s, true)];
const workspace = {windowList: () => windows, screens: screens, desktops: desktops,
    sendClientToScreen: (w, s) => moved.push(w.resourceClass + ">" + s.name)};
%s
windows.forEach((w) => { if (w.desktops[0].id === "d2") moved.push(w.resourceClass + ">d2"); });
console.log(JSON.stringify(moved));
"""
        import json as _json
        code = "{" + cm.move_script("obs", "HDMI-A-1", "d2") + "}{" + cm.move_script(nasty, None, "d2") + "}"
        out = subprocess.run(["node", "-e", harness % (_json.dumps(nasty), code)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(_json.loads(out.stdout), ["obs>HDMI-A-1", "obs>d2", nasty + ">d2"])

    def test_steam_game_name(self):
        home = Path(self.tmp.name, "home")
        main = home / ".local/share/Steam/steamapps"
        main.mkdir(parents=True)
        other = Path(self.tmp.name, "games/steamapps")
        other.mkdir(parents=True)
        (main / "libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n\t"1"\n\t{{\n\t\t"path"\t\t"{other.parent}"\n\t}}\n}}\n')
        (main / "appmanifest_8800.acf").write_text(
            '"AppState"\n{\n\t"appid"\t\t"8800"\n\t"name"\t\t"Sid Meier\'s Civilization IV: Beyond the Sword"\n}\n')
        (other / "appmanifest_42.acf").write_text('"AppState"\n{\n\t"name"\t\t"A \\"Quoted\\" Game"\n}\n')
        self.assertEqual(cm.steam_game_name("steam_app_8800", home), "Sid Meier's Civilization IV: Beyond the Sword")
        self.assertEqual(cm.steam_game_name("steam_app_42", home), 'A "Quoted" Game')      # another library
        self.assertEqual(cm.steam_game_name("steam_app_7", home), "")
        self.assertEqual(cm.steam_game_name("steam_app_../x", home), "")
        self.assertEqual(cm.steam_game_name("firefox", home), "")

    def test_parse_open_windows(self):
        import json
        text = json.dumps([
            {"windowClass": "steam_app_1", "desktopFile": "", "caption": "Civ IV:\nBeyond", "monitor": "HDMI-A-1",
             "desktops": ["d2"]},
            {"windowClass": "firefox", "desktopFile": "", "caption": "Some page", "monitor": "DP-1",
             "desktops": ["d1", "d2"]},
            {"windowClass": "firefox", "caption": "A second window"},      # one entry per app
            {"windowClass": "chameleon-monitors", "caption": "Chameleon Monitors"},    # not itself
            {"windowClass": "bad]class"}, {"windowClass": ""}, "junk", {"windowClass": 5}])
        found = cm.parse_open_windows(text)
        self.assertEqual([(a["app"], a["wmclass"], a["named"], a["monitor"], a["desktop"]) for a in found],
                         [("Civ IV: Beyond", "steam_app_1", False, "HDMI-A-1", "d2"),
                          ("Some page", "firefox", False, "DP-1", None)])
        self.assertEqual(cm.parse_open_windows("not json"), [])
        self.assertEqual(cm.parse_open_windows('{"a": 1}'), [])

    def test_list_script(self):
        """The list script sends KWin's windows back to the given D-Bus name; the name can't turn into code."""
        import json as _json
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node isn't installed")
        harness = """
const sent = [];
function callDBus() { sent.push(Array.prototype.slice.call(arguments)); }
const d1 = {id: "d1"};
const windows = [
  {resourceClass: "steam_app_8800", desktopFileName: "", caption: "Civ IV", normalWindow: true, specialWindow: false,
   output: {name: "HDMI-A-1"}, desktops: [d1]},
  {resourceClass: "plasmashell", normalWindow: false, desktops: []},
  {resourceClass: "helper", normalWindow: true, skipTaskbar: true, desktops: []}];
const workspace = {windowList: () => windows};
%s
console.log(JSON.stringify(sent));
"""
        nasty = ':1.5"); sent.push("INJECTED"); ("'
        out = subprocess.run(["node", "-e", harness % cm.list_script(nasty)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        sent = _json.loads(out.stdout)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][:4], [nasty, "/Window", "tech.gumshoe.ChameleonMonitors.Window", "OpenWindows"])
        self.assertEqual(cm.parse_open_windows(sent[0][4])[0]["monitor"], "HDMI-A-1")

    def test_virtual_desktops(self):
        self.assertEqual(cm.virtual_desktops(), [{"id": DESK1, "name": "Desktop 1"}, {"id": DESK2, "name": "Work"}])

    def test_parse_monitors(self):
        # This computer: DP-1 on the left, HDMI-A-1 on the right and primary
        text = """{"outputs": [
            {"name": "DP-1", "enabled": true, "connected": true, "priority": 2, "pos": {"x": 0, "y": 0}},
            {"name": "HDMI-A-1", "enabled": true, "connected": true, "priority": 1, "pos": {"x": 2560, "y": 0}},
            {"name": "DP-2", "enabled": false, "connected": true, "priority": 0, "pos": {"x": 0, "y": 0}},
            {"name": "bad name", "enabled": true, "connected": true, "priority": 3, "pos": {"x": 9, "y": 0}}]}"""
        found = cm.parse_monitors(text)
        self.assertEqual([(m["label"], m["index"]) for m in found],
                         [("Left Monitor (DP-1)", 1), ("Right Monitor (HDMI-A-1)", 0)])
        self.assertEqual(cm.parse_monitors("not json"), [])
        self.assertEqual(cm.parse_monitors('{"outputs": [{"name": "A", "enabled": true, "connected": true, '
                                           '"priority": 1, "pos": {"x": 0, "y": 0}}]}')[0]["label"], "Monitor 1 (A)")

    def test_desktop_name(self):
        with tempfile.TemporaryDirectory() as data:
            apps = Path(data, "applications")
            apps.mkdir()
            Path(apps, "org.example.App.desktop").write_text(
                "[Desktop Entry]\nName=Example App\n[Desktop Action new]\nName=New Window\n")
            import os
            old = os.environ.get("XDG_DATA_HOME")
            os.environ["XDG_DATA_HOME"] = data
            try:
                self.assertEqual(cm.desktop_name("org.example.App"), "Example App")
                self.assertEqual(cm.desktop_name("../etc/passwd"), "")
                self.assertEqual(cm.desktop_name("missing"), "")
            finally:
                if old is None:
                    del os.environ["XDG_DATA_HOME"]
                else:
                    os.environ["XDG_DATA_HOME"] = old


class WindowMenuTests(unittest.TestCase):
    """The Monitor and Desktop menus the window shows for each app."""
    screens = [{"name": "DP-1", "index": 0, "label": "Left Monitor (DP-1)", "place": 0},
               {"name": "HDMI-A-1", "index": 1, "label": "Right Monitor (HDMI-A-1)", "place": 1}]
    desktops = [{"id": "aaa", "name": "Desktop 1"}, {"id": "bbb", "name": "Work"}]

    def test_monitor_menu(self):
        options, index = cm.monitor_options(self.screens, "HDMI-A-1")
        self.assertEqual([o["value"] for o in options], ["any", "DP-1", "HDMI-A-1"])
        self.assertEqual(index, 2)
        self.assertEqual(cm.monitor_options(self.screens, None)[1], 0)

    def test_disconnected_monitor_is_kept(self):
        options, index = cm.monitor_options(self.screens, "DP-3")
        self.assertEqual(options[index], {"text": "DP-3 (not connected)", "value": ""})

    def test_desktop_menu(self):
        options, index = cm.desktop_options(self.desktops, "bbb", "Work")
        self.assertEqual((options[index]["text"], options[index]["value"]), ("Work", "bbb"))
        options, index = cm.desktop_options(self.desktops, "zzz", "Old")
        self.assertEqual(options[index], {"text": "Old (removed)", "value": ""})

    def test_qml_file_is_shipped(self):
        self.assertTrue(cm.qml_file().is_file())


if __name__ == "__main__":
    unittest.main()
