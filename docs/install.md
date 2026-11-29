# Install

freehop runs on Linux: any distro, or WSL2 on Windows 11. Native Windows is not supported: the guards, the launchers and the filesystem tools are Linux-only, and `./rl doctor` refuses to run there. It needs Python 3.10+, e2fsprogs and the Android platform tools. `./rl doctor` names your distro, lists what's missing, and prints the install command for your family.

## Packages

| Family | Command |
|---|---|
| Arch, CachyOS, Manjaro | `sudo pacman -S --needed android-tools e2fsprogs erofs-utils lz4 xz openssl git python` (Heimdall: AUR `heimdall-git`) |
| Debian, Ubuntu (and WSL) | `sudo apt install adb fastboot e2fsprogs erofs-utils lz4 xz-utils openssl git python3 python3-venv heimdall-flash` |
| Fedora | `sudo dnf install android-tools e2fsprogs erofs-utils lz4 xz openssl git python3 heimdall` |
| openSUSE | `sudo zypper install android-tools android-tools-partition e2fsprogs erofs-utils lz4 xz openssl git python3 heimdall` |

Heimdall is needed only for Samsung phones (recovery and vbmeta flashing in download mode).

Notes:
- **Prefer the verified downloads below** for adb/fastboot and the firmware tools. The distro packages here mainly supply e2fsprogs, erofs-utils, lz4, xz, openssl, git and Python.
- **`lpunpack` is optional.** When it's missing, firmware extraction uses a built-in reader for `super` images (`freehop/lp.py`).
- **Old fastboot.** Some distros ship old platform tools; Debian 12's `fastboot` is from Android 10/11. If `./rl where` misreports fastbootd or flashing fails oddly, put Google's current platform-tools first on `PATH` instead: the zip from developer.android.com/tools/releases/platform-tools, unpacked to e.g. `~/platform-tools`, with `export PATH=~/platform-tools:$PATH` before `source env.sh`.
- **Overlay builds** need SDK build-tools (`aapt2`, `zipalign`, `apksigner`). You need them only for writing RRO overlays.
- **USB access without root:** `sudo cp tools/udev/51-freehop-android.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`, then replug the phone. Add your phone's vendor ID if it's not Samsung (04e8) or Google (18d1).

### Verified tool downloads (`./rl tools fetch`)

Tools your distro packages badly or not at all come from their official release channels. Each download is checked against the digest the publisher posts, then installed under `tools/vendor/` (untracked). The repo's PATH setup and the tools themselves prefer these copies over distro ones. `./rl tools list` shows what's installed, and `tools/vendor/LOCK.json` records each URL, version and digest.

| Tool | Source and verification | Used for |
|---|---|---|
| `platform-tools` (adb, fastboot) | Google SDK repository, SHA-1 | current fastbootd support (distro builds can be years old) |
| `payload-dumper-go` | GitHub release (ssut), sha256 | `payload.bin` OTAs (most non-Samsung A/B phones; full OTAs only) |
| `avbtool` | AOSP `external/avb` (googlesource), trust on first use | vbmeta summary in the dossier |
| `build-tools` (aapt2, zipalign, apksigner) | Google SDK repository, SHA-1 | RRO overlay builds |
| `jadx` | GitHub release (skylot), sha256 | APK decompilation for REA |
| `apktool` | GitHub release (iBotPeaches), sha256 | resource decoding for REA |
| `node` | nodejs.org, SHASUMS256 | Node 24 LTS for REA |
| `f2fs-tools` | upstream kernel.org git, built at a pinned commit (a git commit id is a content hash) | `dump.f2fs -r`, to extract F2FS stock partitions (Samsung and others). Released 1.16 lacks recursive dump |

`./rl tools fetch` with no names fetches what the main path uses: platform-tools, payload-dumper-go, avbtool, build-tools (aapt2 reads the stock overlays for the resource comparison) and f2fs-tools. Name others as needed, e.g. `./rl tools fetch build-tools jadx apktool node`. All of them together are about 0.5 GB. `apksigner`, `jadx` and `apktool` also need a Java runtime from your distro (e.g. `openjdk-21-jre-headless` on Debian, `jre21-openjdk-headless` on Arch, `java-21-openjdk-headless` on Fedora). Google ships platform-tools and build-tools for x86_64 Linux only; on ARM hosts use the distro packages.

Then, in the repo:
```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # MCP server
source env.sh            # fish: source env.fish
./rl doctor
```

### Building f2fs-tools

`f2fs-tools` is built from source, so it needs a C toolchain, autotools and the uuid headers:

| Family | Command |
|---|---|
| Debian, Ubuntu | `sudo apt install build-essential autoconf automake libtool pkg-config uuid-dev` |
| Arch, CachyOS | `sudo pacman -S --needed base-devel` (includes autotools; util-linux-libs provides uuid) |
| Fedora | `sudo dnf install gcc make autoconf automake libtool pkgconf libuuid-devel` |
| openSUSE | `sudo zypper install gcc make autoconf automake libtool pkg-config libuuid-devel` |

## REA (maintainer work: shims, APK analysis)

[REA](https://github.com/morluto/rea) (npm `rea-agents`) is an MCP server for reverse engineering. freehop uses it for maintainer work:
- decompiling a stock OEM APK (an IMS or camera app) to see which classes and methods it calls, which is the shim surface behind `missing_class_or_method` log signatures
- inspecting APK signers, to check platform-signature requirements

The consumer path doesn't need it.

- **Prerequisites:** `./rl tools fetch node jadx apktool`, plus a Java runtime from your distro. REA needs Node 22.23.4+, 24.22.1+ or 26.12.1+; the fetched Node 24 LTS qualifies.
- **Registering it:** `npx rea-agents setup`. Setup is interactive: you choose the agents and approve the config changes. Because it edits agent configuration, it's a **human step**. The agent can fetch the prerequisites, and `./rl doctor` shows what's still missing.
- **Run mode:** REA can also drive a phone over adb (file and APK transfers). Its adb calls go through the guard wrappers when `env.sh` is sourced, but keep REA out of unattended run-mode sessions. It's a dev-mode tool.

## Windows 11: WSL2

The repo and all tools run inside WSL2, Heimdall included. Windows only passes the USB phone through.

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
   Download mode is one more re-enumeration: `--auto-attach` covers it.
6. **Odin, only for what the tools can't do** (full stock restores, or a phone Heimdall can't talk to): detach first, `usbipd detach --busid <BUSID>`, so Windows sees the phone. Run Odin. Attach again afterwards.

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
