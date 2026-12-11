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


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name, "kwinrulesrc")
        self.path.write_text(OTHER_RULE)

    def tearDown(self):
        self.tmp.cleanup()

    def test_remember_update_forget(self):
        rule = cm.remember("firefox", "Firefox", 1, "HDMI-A-1", self.path)
        parser = cm.read_config(self.path)
        self.assertEqual(parser.get(rule, "screen"), "1")
        self.assertEqual(parser.get(rule, "screenrule"), "3")
        self.assertEqual(parser.get(rule, "wmclass"), "firefox")
        self.assertEqual(parser.get("General", "Order"), f"79ee2b48-7b35-406f-8a4f-583aa9da990b,{rule}")
        self.assertEqual(cm.remembered(self.path),
                         [{"id": rule, "app": "Firefox", "monitor": "HDMI-A-1", "wmclass": "firefox", "screen": "1"}])

        # Choosing another monitor updates the same rule; an empty name keeps the old one
        again = cm.remember("firefox", "", 0, "DP-1", self.path)
        self.assertEqual(again, rule)
        self.assertEqual(cm.remembered(self.path)[0]["monitor"], "DP-1")
        self.assertEqual(cm.remembered(self.path)[0]["app"], "Firefox")
        self.assertEqual(cm.read_config(self.path).get("General", "Order").count(rule), 1)

        self.assertEqual(cm.forget("firefox", self.path), 1)
        self.assertEqual(self.path.read_text().strip(), OTHER_RULE.strip())     # the other rule is untouched
        self.assertEqual(cm.forget("firefox", self.path), 0)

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
        for args in (("", "x", 0, "DP-1"), ("a]b", "x", 0, "DP-1"), ("a\nb", "x", 0, "DP-1"),
                     ("ok", "x", 0, "DP 1"), ("ok", "x", 0, "a;b"), ("ok", "x", -1, "DP-1"), ("ok", "x", 99, "DP-1")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                cm.remember(*args, self.path)
        self.assertEqual(self.path.read_text(), OTHER_RULE)

    def test_odd_names_stay_safe(self):
        rule = cm.remember("weird=class", "A <b>name</b> = with = signs", 0, "DP-1", self.path)
        self.assertEqual(cm.read_config(self.path).get(rule, "wmclass"), "weird=class")
        self.assertEqual(cm.remembered(self.path)[0]["app"], "A <b>name</b> = with = signs")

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


if __name__ == "__main__":
    unittest.main()
