# Chameleon Monitors

Part of [Chameleon Tweaks](https://github.com/nhaas11/chameleon-tweaks): everyday system settings for openSUSE.

Choose which monitor an app opens on, right from its window:

1. Right-click the window's title bar (or press Alt+F3).
2. Open **Extensions**.
3. Pick **Always Open on Left Monitor** (or Right, Middle, …).

The window moves there now, and the app opens on that monitor from then on. **Open on Any
Monitor** in the same menu undoes it. The entries appear when more than one monitor is connected.

Behind the scenes this saves an ordinary KDE window rule ("Screen: apply initially" for the
app), the same one you could make in System Settings › Window Rules, where it also shows up as
"*App* on *monitor* (Chameleon Monitors)". The rule only chooses where the app opens: you can
still move its windows anywhere. If you change which monitor is primary, the rules are updated
to keep pointing at the same monitors. Removing Chameleon Monitors leaves the rules working.

Open **Chameleon Monitors** from the application menu to see the remembered apps and remove them.

## Install

With Chameleon Tweaks: open it and click Install next to Chameleon Monitors. Or:

```
sudo zypper install chameleon-monitors
```

(after adding the Chameleon Tweaks repository; see its README). The window menu entries appear
after you log out and back in, or right away if you open Chameleon Monitors once.

## How it works

- `kwin/` is a KWin script that adds the menu entries and moves the window. KWin scripts can't
  write settings, so it asks the helper over D-Bus.
- `chameleon_monitors.py --service` is that helper, started by D-Bus when needed (it quits after
  30 seconds). It writes the rule to `~/.config/kwinrulesrc` with `kwriteconfig6`, so your other
  rules stay exactly as they are, and tells KWin to reload its rules.
- `chameleon_monitors.py` without arguments is the window.

Tests: `python3 -m unittest discover tests` and `node tests/test_kwin_script.js`.

Not an official openSUSE or KDE product. MIT License.
