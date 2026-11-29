"""`./rl tools fetch`: download the external tools freehop relies on from their official
release channels, verify them, and install them under tools/vendor/ (untracked).

Verification per source:
  google  - Google's SDK repository XML (dl.google.com) publishes a SHA-1 per archive
  github  - the GitHub release API publishes a sha256 digest per asset
  node    - nodejs.org publishes SHASUMS256.txt per release
  gitiles - android.googlesource.com publishes no digest: trust on first use, recorded in LOCK.json

Everything lands in tools/vendor/<name>/ with launchers in tools/vendor/bin/, which
common.real_tool() searches first, so a fetched tool wins over an older distro copy.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import platform
import re
import os
import shutil
import stat
import subprocess
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from .common import ROOT, RLError, jdump, jload, now

VENDOR = ROOT / "tools" / "vendor"
VBIN = VENDOR / "bin"
LOCK = VENDOR / "LOCK.json"
UA = {"User-Agent": "freehop-tools-fetch"}

GOOGLE_REPO = "https://dl.google.com/android/repository/repository2-3.xml"
GOOGLE_BASE = "https://dl.google.com/android/repository/"
NODE_INDEX = "https://nodejs.org/dist/index.json"
AVB_URL = "https://android.googlesource.com/platform/external/avb/+/refs/heads/main/avbtool.py?format=TEXT"

# name -> what it is for, where it comes from, which launchers it provides
TOOLS = {
    "platform-tools": {"why": "current adb + fastboot (distro builds can be old)", "source": "google",
                       "bins": ["adb", "fastboot"]},
    "build-tools": {"why": "aapt2, zipalign, apksigner for overlay builds (apksigner needs java)",
                    "source": "google", "bins": ["aapt2", "zipalign", "apksigner"]},
    "payload-dumper-go": {"why": "extract payload.bin OTAs (non-Samsung A/B phones)",
                          "source": "github", "repo": "ssut/payload-dumper-go",
                          "bins": ["payload-dumper-go"]},
    "avbtool": {"why": "read vbmeta (AVB) descriptors in firmware", "source": "gitiles",
                "bins": ["avbtool"]},
    "jadx": {"why": "APK decompiler used by REA (needs java)", "source": "github",
             "repo": "skylot/jadx", "bins": ["jadx"]},
    "apktool": {"why": "Android resource decoding used by REA (needs java)", "source": "github",
                "repo": "iBotPeaches/Apktool", "bins": ["apktool"]},
    "node": {"why": "Node.js 24 LTS for REA (distro Node is often too old)", "source": "node",
             "bins": ["node", "npm", "npx"]},
    "f2fs-tools": {"why": "dump.f2fs with recursive dump, to extract F2FS stock partitions "
                          "(released 1.16 lacks -r)", "source": "git-build",
                   "bins": ["dump.f2fs", "fsck.f2fs", "mkfs.f2fs", "sload.f2fs"]},
}

# Pinned upstream commit (kernel.org). A git commit id is a content hash, so checking it out
# verifies the source. Bump deliberately, after the tests pass with the new commit.
F2FS_GIT = "https://git.kernel.org/pub/scm/linux/kernel/git/jaegeuk/f2fs-tools.git"
F2FS_COMMIT = "83fd39a184df96db5def895ddc55bf68e720ef76"
F2FS_BUILD_DEPS = ["git", "gcc", "make", "autoreconf", "automake", "libtoolize", "pkg-config"]


def _arch() -> str:
    m = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(m, m)


def _get(url: str, timeout: int = 600) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _verify(data: bytes, algo: str, expected: str, what: str) -> str:
    got = hashlib.new(algo, data).hexdigest()
    if expected and got.lower() != expected.lower():
        raise RLError(f"{what}: {algo} mismatch (expected {expected}, got {got}); refusing to install")
    return got


# ---- resolvers (pure where possible, so they can be tested with fixtures) ---------

def google_package(xml: str, path: str, host: str = "linux") -> dict:
    m = re.search(r'<remotePackage path="%s">(.*?)</remotePackage>' % re.escape(path), xml, re.S)
    if not m:
        raise RLError(f"{path} not in Google's repository")
    for arch in re.findall(r"<archive>(.*?)</archive>", m.group(1), re.S):
        h = re.search(r"<host-os>(.*?)</host-os>", arch)
        if h and h.group(1) == host or not h:
            url = re.search(r"<url>(.*?)</url>", arch).group(1)
            sha1 = re.search(r'<checksum[^>]*>(.*?)</checksum>', arch).group(1)
            rev = re.search(r"<revision>(.*?)</revision>", m.group(1), re.S)
            ver = ".".join(re.findall(r"<(?:major|minor|micro)>(\d+)</", rev.group(1))) if rev else ""
            return {"url": GOOGLE_BASE + url, "sha1": sha1, "version": ver}
    raise RLError(f"{path}: no archive for host {host}")


def latest_build_tools(xml: str) -> str:
    vers = re.findall(r'remotePackage path="build-tools;([\d.]+)"', xml)
    if not vers:
        raise RLError("no build-tools in Google's repository")
    return "build-tools;" + max(vers, key=lambda v: tuple(int(x) for x in v.split(".")))


def github_asset(release: dict, name: str, arch: str) -> dict:
    assets = release.get("assets", [])
    pats = {
        "payload-dumper-go": rf"_linux_{arch}\.tar\.gz$",
        "jadx": r"^jadx-[\d.]+\.zip$",
        "apktool": r"^apktool_[\d.]+\.jar$",
    }[name]
    for a in assets:
        if re.search(pats, a["name"]):
            digest = (a.get("digest") or "")
            if not digest.startswith("sha256:"):
                raise RLError(f"{name}: release asset {a['name']} has no sha256 digest; refusing")
            return {"url": a["browser_download_url"], "sha256": digest[7:],
                    "version": release.get("tag_name", ""), "file": a["name"]}
    raise RLError(f"{name}: no release asset matching {pats}")


def node_release(index: list, major: int = 24) -> dict:
    for r in index:
        if r["version"].startswith(f"v{major}.") and r.get("lts"):
            return {"version": r["version"]}
    raise RLError(f"no Node {major} LTS release in the index")


def node_sha(shasums: str, filename: str) -> str:
    for line in shasums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == filename:
            return parts[0]
    raise RLError(f"{filename} not in SHASUMS256.txt")


# ---- installers --------------------------------------------------------------

def _launcher(name: str, target: Path, java_jar: bool = False) -> None:
    VBIN.mkdir(parents=True, exist_ok=True)
    p = VBIN / name
    if java_jar:
        p.write_text(f'#!/bin/sh\nexec java -jar "{target}" "$@"\n')
    else:
        p.write_text(f'#!/bin/sh\nexec "{target}" "$@"\n')
    p.chmod(0o755)


def _make_exec(p: Path) -> None:
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _extract_zip(data: bytes, dest: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.filename.startswith("/") or ".." in Path(info.filename).parts:
                raise RLError(f"unsafe path in archive: {info.filename}")
        z.extractall(dest)
        for info in z.infolist():  # zipfile drops unix modes; restore exec bits
            mode = info.external_attr >> 16
            if mode & 0o111:
                _make_exec(dest / info.filename)


def _extract_tar(data: bytes, dest: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        for m in t.getmembers():
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                raise RLError(f"unsafe path in archive: {m.name}")
            if (m.issym() or m.islnk()) and Path(m.linkname).is_absolute():
                raise RLError(f"unsafe link in archive: {m.name} -> {m.linkname}")
        try:
            t.extractall(dest, filter="tar")
        except TypeError:
            t.extractall(dest)


def _fresh(name: str) -> Path:
    d = VENDOR / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


def fetch_one(name: str) -> dict:
    if name not in TOOLS:
        raise RLError(f"unknown tool {name!r}; one of {sorted(TOOLS)}")
    spec = TOOLS[name]
    arch = _arch()
    rec: dict = {"name": name, "fetched": now()}
    if spec["source"] == "google":
        if arch != "amd64":
            raise RLError(f"Google ships {name} for Linux x86_64 only; use your distro's package")
        xml = _get(GOOGLE_REPO).decode()
        path = "platform-tools" if name == "platform-tools" else latest_build_tools(xml)
        pkg = google_package(xml, path)
        data = _get(pkg["url"])
        rec.update(url=pkg["url"], version=pkg["version"] or path,
                   sha1=_verify(data, "sha1", pkg["sha1"], name), verified="google-repository-sha1")
        d = _fresh(name)
        _extract_zip(data, d)
        root = next(p for p in d.iterdir() if p.is_dir())
        for b in spec["bins"]:
            _launcher(b, root / b)
    elif spec["source"] == "github":
        rel = json.loads(_get(f"https://api.github.com/repos/{spec['repo']}/releases/latest", 60))
        a = github_asset(rel, name, arch)
        data = _get(a["url"])
        rec.update(url=a["url"], version=a["version"],
                   sha256=_verify(data, "sha256", a["sha256"], name), verified="github-release-digest")
        d = _fresh(name)
        if name == "payload-dumper-go":
            _extract_tar(data, d)
            exe = next(p for p in d.rglob("payload-dumper-go") if p.is_file())
            _make_exec(exe)
            _launcher(name, exe)
        elif name == "jadx":
            _extract_zip(data, d)
            exe = d / "bin" / "jadx"
            _make_exec(exe)
            _launcher(name, exe)
        else:  # apktool jar
            jar = d / a["file"]
            jar.write_bytes(data)
            _launcher(name, jar, java_jar=True)
    elif spec["source"] == "node":
        if arch not in ("amd64", "arm64"):
            raise RLError(f"no Node build for {arch}")
        rel = node_release(json.loads(_get(NODE_INDEX, 60)))
        v = rel["version"]
        fname = f"node-{v}-linux-{'x64' if arch == 'amd64' else 'arm64'}.tar.xz"
        sums = _get(f"https://nodejs.org/dist/{v}/SHASUMS256.txt", 60).decode()
        data = _get(f"https://nodejs.org/dist/{v}/{fname}")
        rec.update(url=f"https://nodejs.org/dist/{v}/{fname}", version=v,
                   sha256=_verify(data, "sha256", node_sha(sums, fname), name),
                   verified="nodejs-shasums256")
        d = _fresh(name)
        _extract_tar(data, d)
        root = next(p for p in d.iterdir() if p.is_dir())
        for b in spec["bins"]:
            _launcher(b, root / "bin" / b)
    elif spec["source"] == "git-build":
        from .common import real_tool, run
        missing = [t for t in F2FS_BUILD_DEPS if not real_tool(t)]
        if missing:
            raise RLError(f"building f2fs-tools needs {', '.join(missing)} (plus uuid headers); "
                          "see docs/install.md, f2fs-tools")
        d = _fresh(name)
        src = d / "src"
        steps = [
            ["git", "clone", "-q", F2FS_GIT, str(src)],
            ["git", "-C", str(src), "checkout", "-q", F2FS_COMMIT],
        ]
        for cmd in steps:
            cp = run(cmd, timeout=1200)
            if cp.returncode != 0:
                raise RLError(f"{' '.join(cmd[:3])} failed: {(cp.stderr or '')[-800:]}")
        head = run(["git", "-C", str(src), "rev-parse", "HEAD"]).stdout.strip()
        if head != F2FS_COMMIT:
            raise RLError(f"f2fs-tools checkout is {head}, expected {F2FS_COMMIT}")
        for cmd in (["sh", "-c", "autoreconf -fi"],
                    ["sh", "-c", "./configure --disable-shared --without-selinux --without-blkid"],
                    ["sh", "-c", f"make -j{os.cpu_count() or 2}"]):
            cp = subprocess.run(cmd, cwd=src, capture_output=True, text=True, timeout=1800)
            if cp.returncode != 0:
                raise RLError(f"f2fs-tools build step `{cmd[-1]}` failed:\n{(cp.stdout + cp.stderr)[-1500:]}")
        fsck = src / "fsck" / "fsck.f2fs"
        if not fsck.is_file():
            raise RLError("f2fs-tools build produced no fsck/fsck.f2fs")
        bindir = d / "bin"
        bindir.mkdir()
        shutil.copy2(fsck, bindir / "fsck.f2fs")
        shutil.copy2(src / "mkfs" / "mkfs.f2fs", bindir / "mkfs.f2fs")
        for alias in ("dump.f2fs", "sload.f2fs"):   # one binary, mode chosen by argv[0]
            (bindir / alias).symlink_to("fsck.f2fs")
        for b in spec["bins"]:
            _launcher(b, bindir / b)
        rec.update(url=F2FS_GIT, version=F2FS_COMMIT[:12], commit=head, verified="git-commit-pin")
    elif spec["source"] == "gitiles":
        data = base64.b64decode(_get(AVB_URL, 120))
        lock = jload(LOCK, default={})
        prev = (lock.get(name) or {}).get("sha256")
        got = hashlib.sha256(data).hexdigest()
        rec.update(url=AVB_URL, version="main", sha256=got,
                   verified="tofu" if not prev or prev == got else f"tofu-changed (was {prev})")
        d = _fresh(name)
        (d / "avbtool.py").write_bytes(data)
        VBIN.mkdir(parents=True, exist_ok=True)
        p = VBIN / "avbtool"
        p.write_text(f'#!/bin/sh\nexec python3 "{d / "avbtool.py"}" "$@"\n')
        p.chmod(0o755)
    lock = jload(LOCK, default={})
    lock[name] = rec
    jdump(lock, LOCK)
    return rec


def fetch(names: list[str] | None) -> dict:
    names = names or ["platform-tools", "payload-dumper-go", "avbtool", "build-tools", "f2fs-tools"]
    out = {}
    for n in names:
        try:
            r = fetch_one(n)
            out[n] = f"{r.get('version')} ({r['verified']})"
        except (RLError, OSError, urllib.error.URLError) as e:
            out[n] = f"FAILED: {e}"
    return out


def listing() -> dict:
    lock = jload(LOCK, default={})
    return {n: {"why": s["why"], "installed": (lock.get(n) or {}).get("version"),
                "verified": (lock.get(n) or {}).get("verified")} for n, s in TOOLS.items()}

