# Install

freehop runs on Linux: any distro, or WSL2 on Windows 11. It needs Python 3.10+, e2fsprogs and the Android platform tools. `./rl doctor` names your distro, lists what's missing, and prints the install command for your family.

## Packages

| Family | Command |
|---|---|
| Arch, CachyOS, Manjaro | `sudo pacman -S --needed android-tools e2fsprogs erofs-utils lz4 xz openssl git python` |
| Debian, Ubuntu (and WSL) | `sudo apt install adb fastboot e2fsprogs erofs-utils lz4 xz-utils openssl git python3 python3-venv` |
| Fedora | `sudo dnf install android-tools e2fsprogs erofs-utils lz4 xz openssl git python3` |
| openSUSE | `sudo zypper install android-tools android-tools-partition e2fsprogs erofs-utils lz4 xz openssl git python3` |

Notes:
- **`lpunpack` is optional.** When it's missing, firmware extraction uses a built-in reader for `super` images (`freehop/lp.py`).
- **Old fastboot.** Some distros ship old platform tools; Debian 12's `fastboot` is from Android 10/11. If `./rl where` misreports fastbootd or flashing fails oddly, put Google's current platform-tools first on `PATH` instead: the zip from developer.android.com/tools/releases/platform-tools, unpacked to e.g. `~/platform-tools`, with `export PATH=~/platform-tools:$PATH` before `source env.sh`.
- **Overlay builds** need SDK build-tools (`aapt2`, `zipalign`, `apksigner`). You need them only for writing RRO overlays.
- **USB access without root:** `sudo cp tools/udev/51-freehop-android.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`, then replug the phone. Add your phone's vendor ID if it's not Samsung (04e8) or Google (18d1).

Then, in the repo:
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # MCP server
source env.sh            # fish: source env.fish
./rl doctor
```

## REA (maintainer work: shims, APK analysis)

[REA](https://github.com/morluto/rea) (npm `rea-agents`) is an MCP server for reverse engineering. freehop uses it for maintainer work:
- decompiling a stock OEM APK (an IMS or camera app) to see which classes and methods it calls, which is the shim surface behind `missing_class_or_method` log signatures
- inspecting APK signers, to check platform-signature requirements

The consumer path doesn't need it.

- **Node.js** 22.23.4+, 24.22.1+ or 26.12.1+. Distro Node is often older: use your distro's newer stream, NodeSource or nvm.
- **APK analysis** needs headless JADX plus a full JDK. Resource decoding needs Apktool. Install these from your distro or the projects' releases, and put them on `PATH`.
- **Registering it:** `npx rea-agents setup`. Setup is interactive: you choose the agents and approve the config changes. Because it edits agent configuration, it's a **human step**. The agent can install Node, a JDK, JADX and Apktool, and `./rl doctor` shows what's still missing.
- **Run mode:** REA can also drive a phone over adb (file and APK transfers). Its adb calls go through the guard wrappers when `env.sh` is sourced, but keep REA out of unattended run-mode sessions. It's a dev-mode tool.

## Windows 11: WSL2

The repo and all tools run inside WSL2. Windows only passes the USB phone through, and runs Odin for the Samsung human steps.

1. **WSL with a distro:** `wsl --install -d Debian` (or Ubuntu) in an admin PowerShell. Make sure systemd is on: `/etc/wsl.conf` contains `[boot]` and `systemd=true` (the default on new installs). Restart WSL with `wsl --shutdown`.
2. **Clone inside the Linux filesystem** (`~/freehop`), not under `/mnt/c`. Windows-side folders lose the executable bits the scripts need and are slow.
3. **Install packages** with the Debian/Ubuntu line above, plus the udev rule.
4. **USB passthrough with usbipd-win** ([Microsoft guide](https://learn.microsoft.com/en-us/windows/wsl/connect-usb), [usbipd-win](https://github.com/dorssel/usbipd-win)):
   - Install it: `winget install usbipd`
   - Admin PowerShell: `usbipd list` to find the phone's BUSID, then `usbipd bind --busid <BUSID>` (once per port)
   - Every session: `usbipd attach --wsl --busid <BUSID> --auto-attach`. **Keep that window open.** The phone re-enumerates when it switches between Android, fastbootd and recovery, and `--auto-attach` re-attaches it each time. Re-run it after every WSL restart.
   - Stop any adb server on Windows first (`adb kill-server` there), or it holds the device.
   - Check it in WSL: `lsusb` shows the phone, then `./rl where <id>`.
5. **Test the mode switches once before an unattended run.** Go Android → `./rl reboot <id> fastboot` → `./rl where <id>` → `./rl reboot <id> system`, and confirm the phone shows up in WSL at each step.
6. **Odin steps (human):** detach first, `usbipd detach --busid <BUSID>`, so Windows sees the phone. Run Odin. Attach again afterwards.

## Keeping a main machine clean: distrobox

To keep the tools off a daily-driver install such as CachyOS, run freehop in a container:
```
distrobox create -n freehop -i debian:12
distrobox enter freehop
sudo apt install adb fastboot e2fsprogs erofs-utils lz4 xz-utils openssl git python3 python3-venv
```
distrobox shares your home directory and `/dev`, so the repo and the USB phone are visible inside it. The udev rule still belongs on the host, because udev runs there. `distrobox rm freehop` removes everything.

## Line endings

`.gitattributes` forces LF. If you cloned with Windows git, re-clone inside WSL instead: scripts with CRLF line endings fail with `/usr/bin/env: 'python3\r'`.
