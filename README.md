# Perch 🪟

> **Your windows, where you left them.** Perch remembers where each of your
> windows lives (which screen, which spot, what size) and puts it back there
> when it reopens.

Perch is a small, free app for people who use Linux on a desktop or laptop and
are tired of dragging the same windows into the same places every day. It sits
in your system tray, the row of small icons near the clock. Open your editor and
it lands on the left half of your second monitor, like it always does.

![Perch's settings window on its Layouts page, with a layout called "coding" that puts the editor on the left and the browser on the right](docs/screenshots/settings-layouts.png)

**Status:** v2.2.0 · Linux · free & open source (GPL-3.0). See
[`CHANGELOG.md`](CHANGELOG.md) for what's new.

## Will it work on my desktop?

| Your desktop | Does it work? |
|---|---|
| **KDE Plasma** (X11 or Wayland) | ✅ Yes |
| **Other X11 desktops** (Xfce, MATE, Cinnamon, i3, …) | ✅ Yes |
| GNOME on Wayland (GNOME 48 or later) | 🧪 New, added after version 2.2.0 |
| Sway and Hyprland | 🚧 Not ready yet |

On GNOME, Perch needs a small extension of its own. It offers to install it;
you click **Install**, then log out and back in once.

On Sway and Hyprland, Perch starts but cannot be relied on to place your
windows.

X11 and Wayland are the two systems Linux uses to draw windows. Your login
screen or your desktop's "About" page usually says which one you have.

---

## Download & run

The simplest way to get Perch is the **AppImage**: one file you download and
run, with nothing to install. It needs a 64-bit Intel or AMD computer and a
Linux system from about 2022 or later, such as Ubuntu 22.04 or Debian 12.

1. Download `Perch-2.2.0-x86_64.AppImage` from the
   [**Releases page**](https://github.com/milnet01/perch/releases/latest).
2. Allow it to run. Either right-click the file, open **Properties** and allow
   it to run as a program, or use a terminal:
   ```bash
   chmod +x Perch-2.2.0-x86_64.AppImage
   ```
3. Double-click it, or run it from the terminal:
   ```bash
   ./Perch-2.2.0-x86_64.AppImage
   ```

**It says "Cannot mount AppImage"?** Your system lacks FUSE, which an AppImage
uses to open itself. Install your distribution's `fuse3` package, or add
`--appimage-extract-and-run` to the command.

Right-click the tray icon for the menu. To start Perch when you log in, choose
**Configure Perch…** and tick **Start Perch at login** on the General page.

**Can't see the icon?** Some desktops hide tray icons. Start Perch again to open
its settings window. From a terminal:

```bash
./Perch-2.2.0-x86_64.AppImage --settings
```

With the packages below, the command is `perch --settings`.

### openSUSE and Fedora: install the package

This version updates along with the rest of your system. The packages are built
from [`packaging/rpm/`](packaging/rpm/README.md) on the openSUSE Build Service,
in the project `home:milnet:perch`.

**openSUSE Tumbleweed**

```bash
sudo zypper addrepo https://download.opensuse.org/repositories/home:/milnet:/perch/openSUSE_Tumbleweed/home:milnet:perch.repo
sudo zypper refresh
sudo zypper install perch
```

**Fedora 44 and 45** (on 44, change `Fedora_45` to `Fedora_44`)

```bash
sudo dnf config-manager addrepo --from-repofile=https://download.opensuse.org/repositories/home:/milnet:/perch/Fedora_45/home:milnet:perch.repo
sudo dnf install perch
```

The first time, your system asks you to trust the key that signs the packages.
That is expected.

### Flatpak

This also needs a 64-bit Intel or AMD computer. Perch is not on Flathub.
Download `io.github.milnet01.Perch.flatpak` from the
[**Releases page**](https://github.com/milnet01/perch/releases/latest), then:

```bash
flatpak install --user io.github.milnet01.Perch.flatpak
flatpak run io.github.milnet01.Perch
```

Flatpak fetches the shared runtime Perch needs from Flathub by itself. A Flatpak
installed from a file does not update itself. To update, install the
next release's file over it.

A package for Arch Linux (AUR) is planned.

---

## What it does

Most of this is set up in the settings window, on the page named in brackets.

- **Remembers every window**: position, size, monitor and virtual desktop. It
  restores them when the window reopens. (Windows)
- **Snaps a window into place**: left or right half, a quarter, centred, or
  filling the screen. (tray menu, or Windows)
- **Named layouts**: arrange several windows at once, such as "coding" or
  "writing", with one click in the tray menu. (Layouts)
- **Hotkeys**: snap the focused window with a keyboard shortcut you choose.
  (Hotkeys)
- **Rules**: *"always open Firefox on monitor 2, maximised"*. (Rules)
- **Profiles**: different window positions for your desk and for your laptop on
  its own. (Profiles)
- **Exclusions**: apps and small windows Perch should leave alone. (Exclusions)
- **Pause**: Perch moves nothing on its own until you switch it back on. (tray
  menu)
- **Export and import**: keep your set-up through a reinstall, or move it to
  another computer. (Import / Export)

## Stopping or removing Perch

- **Stop it:** right-click the tray icon and choose **Quit Perch**.
- **Stop it starting at login:** untick **Start Perch at login** in the settings.
  Do this before you remove Perch.
- **Remove it:** delete the AppImage file, or run the line for your package:
  ```bash
  sudo zypper remove perch                            # openSUSE
  sudo dnf remove perch                               # Fedora
  flatpak uninstall --user io.github.milnet01.Perch   # Flatpak
  ```
- **Your settings** stay in `~/.config/perch/`, and the remembered positions in
  `~/.local/state/perch/`. The Flatpak keeps both inside
  `~/.var/app/io.github.milnet01.Perch/`. Delete them to start afresh.

## Windows?

Perch is for Linux only today. A Windows edition is on the
[roadmap](ROADMAP.md#windows-edition--separate-track).

---

## For developers

Perch is Python 3.12+ with PySide6 (Qt 6). Install the
[system packages Qt needs](docs/contributing-dev-setup.md#requirements) first,
then:

```bash
git clone https://github.com/milnet01/perch.git
cd perch
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -e ".[dev]"
perch              # starts the tray app
```

- **Full dev setup, tests, and the pre-push check:**
  [`docs/contributing-dev-setup.md`](docs/contributing-dev-setup.md).
- **Build the AppImage yourself:** [`packaging/appimage/`](packaging/appimage/README.md).
- **Design docs:** start with [`docs/00-overview.md`](docs/00-overview.md).
- **Support for another desktop:** each one is a "backend", a module behind a
  single interface ([`docs/03-backend-interface.md`](docs/03-backend-interface.md)).
  Sway and Hyprland have unfinished ones, and help is welcome.

Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) first. Perch is
**docs-first**: any behaviour change updates the relevant `docs/` file in the
same change.

## License

[GPL-3.0-or-later](LICENSE).
