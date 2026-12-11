# Chameleon Monitors

Part of [Chameleon Tweaks](https://github.com/nhaas11/chameleon-tweaks): everyday system settings for openSUSE.

Choose which monitor and which virtual desktop an app opens on, right from its window:

1. Right-click the window's title bar (or press Alt+F3).
2. Open **Extensions**.
3. Pick **Always Open on Left Monitor** (or Right, Middle, …), or **Always Open on Desktop 2**
   (each virtual desktop is listed by its name).

The window moves there now, and the app opens there from then on. An app can have both a monitor
and a desktop. **Open on Any Monitor** and **Open on Any Desktop** in the same menu undo each one.
Monitor entries appear when more than one monitor is connected, desktop entries when you have more
than one virtual desktop.

Behind the scenes this saves one ordinary KDE window rule per app ("Screen" and/or "Virtual
Desktop", set to *apply initially*), the same one you could make in System Settings › Window Rules,
where it shows up as, for example, "Firefox on DP-1, desktop “Desktop 2” (Chameleon Monitors)".
Desktops are saved by KDE's id for them, so renaming or reordering desktops doesn't break the rule.
The rule only chooses where the app opens: you can still move its windows anywhere. If you change which monitor is primary, the rules are updated
to keep pointing at the same monitors. Removing Chameleon Monitors leaves the rules working.

Open **Chameleon Monitors** from the application menu to see the remembered apps, change their
monitor or desktop with the drop-downs (open windows move right away), or remove them.

**Full-screen games** and other windows without a title bar: click **Add an Open App…** in the
Chameleon Monitors window, pick the app from the list of open apps, and choose its monitor and/or
desktop. Steam games are listed by their real names.

Note for Steam/Proton games: in full-screen mode, Wine always puts the game on your **primary**
monitor, whatever the rule says. If a game keeps coming back to the primary monitor, run it in a
window (then the rule works), or make the other monitor primary in System Settings › Display.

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
- `chameleon_monitors.py` without arguments is the window. For **Add an Open App…** it runs a one-time
  KWin script that sends the list of open windows back to the window over D-Bus.

Tests: `python3 -m unittest discover tests` and `node tests/test_kwin_script.js`.

Not an official openSUSE or KDE product. MIT License.
