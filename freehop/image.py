"""Filesystem image handling: decompress, un-sparse, detect fs, read files, classify a GSI.

ext4 is read and modified with e2fsprogs' debugfs (no root, no mounting). EROFS needs
erofs-utils and is read-only in this proof of concept (see docs/package-format.md).
"""
from __future__ import annotations

import fnmatch
import re
import shutil
import struct
from pathlib import Path

from .common import WORK, RLError, need_tool, run

SPARSE_MAGIC = 0xED26FF3A
EXT4_MAGIC = 0xEF53
EROFS_MAGIC = 0xE0F5E1E2
F2FS_MAGIC = 0xF2F52010
E2_HINT = "Install e2fsprogs."
EROFS_HINT = "Install erofs-utils (CachyOS/Arch: `sudo pacman -S erofs-utils`)."


# ---- container formats -------------------------------------------------------

def unsparse(src: Path, dst: Path) -> Path:
    """Android sparse image -> raw image (pure Python, same format as simg2img)."""
    with src.open("rb") as f, dst.open("wb") as out:
        hdr = f.read(28)
        magic, major, _minor, file_hdr_sz, chunk_hdr_sz, blk_sz, total_blks, total_chunks, _ = \
            struct.unpack("<IHHHHIIII", hdr)
        if magic != SPARSE_MAGIC or major != 1:
            raise RLError(f"{src} is not an Android sparse image")
        f.seek(file_hdr_sz)
        for _ in range(total_chunks):
            ctype, _r, chunk_sz, total_sz = struct.unpack("<HHII", f.read(12))
            if chunk_hdr_sz > 12:
                f.read(chunk_hdr_sz - 12)
            data_sz = total_sz - chunk_hdr_sz
            nbytes = chunk_sz * blk_sz
            if ctype == 0xCAC1:            # RAW
                remaining = nbytes
                while remaining:
                    buf = f.read(min(remaining, 1 << 20))
                    if not buf:
                        raise RLError("truncated sparse image")
                    out.write(buf)
                    remaining -= len(buf)
            elif ctype == 0xCAC2:          # FILL
                fill = f.read(4)
                block = fill * (blk_sz // 4)
                for _b in range(chunk_sz):
                    out.write(block)
            elif ctype == 0xCAC3:          # DONT_CARE
                out.seek(nbytes, 1)
            elif ctype == 0xCAC4:          # CRC32
                f.read(data_sz)
            else:
                raise RLError(f"unknown sparse chunk type 0x{ctype:x}")
        out.truncate(total_blks * blk_sz)
    return dst


def prepare_raw(src: Path, workdir: Path) -> Path:
    """Copy/decompress/un-sparse `src` into `workdir`, return the raw image path."""
    workdir.mkdir(parents=True, exist_ok=True)
    name = src.name
    cur = src
    if name.endswith(".xz"):
        need_tool("xz")
        cur = workdir / name[:-3]
        with cur.open("wb") as out:
            cp = run(["xz", "-dc", str(src)], text=False)
            if cp.returncode != 0:
                raise RLError(f"xz failed on {src}")
            out.write(cp.stdout)
    elif name.endswith(".gz"):
        import gzip
        cur = workdir / name[:-3]
        with gzip.open(src, "rb") as g, cur.open("wb") as out:
            shutil.copyfileobj(g, out)
    elif name.endswith(".zip"):
        raise RLError("zip archives: extract the .img first (the archive layout varies by ROM)")
    if _magic32(cur, 0) == SPARSE_MAGIC:
        raw = workdir / (cur.stem + ".raw.img")
        unsparse(cur, raw)
        cur = raw
    if cur == src:
        dst = workdir / src.name
        shutil.copyfile(src, dst)
        cur = dst
    return cur


def _magic32(path: Path, off: int) -> int:
    with path.open("rb") as f:
        f.seek(off)
        b = f.read(4)
    return struct.unpack("<I", b)[0] if len(b) == 4 else 0


def detect_fs(path: Path) -> str:
    with path.open("rb") as f:
        f.seek(1024)
        sb = f.read(64)
    if len(sb) >= 4 and struct.unpack("<I", sb[:4])[0] == EROFS_MAGIC:
        return "erofs"
    if len(sb) >= 4 and struct.unpack("<I", sb[:4])[0] == F2FS_MAGIC:
        return "f2fs"
    if len(sb) >= 58 and struct.unpack("<H", sb[56:58])[0] == EXT4_MAGIC:
        return "ext4"
    if _magic32(path, 0) == SPARSE_MAGIC:
        return "sparse"
    return "unknown"


# ---- ext4 via debugfs ------------------------------------------------------------

def debugfs(img: Path, request: str, write: bool = False) -> str:
    exe = need_tool("debugfs", E2_HINT)
    cmd = [exe] + (["-w"] if write else []) + ["-R", request, str(img)]
    cp = run(cmd, timeout=300)
    out = cp.stdout or ""
    err = "\n".join(l for l in (cp.stderr or "").splitlines() if not l.startswith("debugfs "))
    if cp.returncode != 0:
        raise RLError(f"debugfs failed: {request}\n{err}")
    return out + (("\n" + err) if err.strip() else "")


def ext4_exists(img: Path, path: str) -> bool:
    out = debugfs(img, f'stat "{path}"')
    return "File not found" not in out and "Inode:" in out


def ext4_ls(img: Path, path: str) -> list[str]:
    out = debugfs(img, f'ls -p "{path}"')
    names = []
    for line in out.splitlines():
        # format: /inode/mode/uid/gid/name/size/
        parts = line.strip().split("/")
        if len(parts) >= 6 and parts[5] not in (".", ".."):
            names.append(parts[5])
    return names


def ext4_cat(img: Path, path: str) -> str:
    exe = need_tool("debugfs", E2_HINT)
    cp = run([exe, "-R", f'cat "{path}"', str(img)], timeout=300)
    return cp.stdout or ""


# ---- EROFS (read-only here) ----------------------------------------------------

def erofs_extract(img: Path, out: Path) -> Path:
    exe = need_tool("fsck.erofs", EROFS_HINT)
    out.mkdir(parents=True, exist_ok=True)
    run([exe, f"--extract={out}", str(img)], check=True, timeout=1800)
    return out


# ---- F2FS (Samsung and others ship stock partitions as F2FS) --------------------

F2FS_HINT = ("Run `./rl tools fetch f2fs-tools` (builds upstream f2fs-tools with recursive "
             "dump support; released 1.16 lacks it).")


def f2fs_extract(img: Path, out: Path) -> Path:
    exe = need_tool("dump.f2fs", F2FS_HINT)
    cp = run([exe, "-h"], timeout=30)
    if " -r" not in (cp.stdout or "") + (cp.stderr or ""):
        raise RLError(f"{exe} has no recursive dump (-r). {F2FS_HINT}")
    out.mkdir(parents=True, exist_ok=True)
    cp = run([exe, "-r", "-f", "-o", str(out), str(img)], timeout=3600)
    if cp.returncode != 0:
        raise RLError(f"dump.f2fs failed: {((cp.stderr or '') + (cp.stdout or ''))[-1500:]}")
    return out


# ---- classification ------------------------------------------------------------

class ImageView:
    """Uniform read access to an ext4 or (extracted) EROFS system image."""

    def __init__(self, raw: Path):
        self.raw = raw
        self.fs = detect_fs(raw)
        self.tree: Path | None = None
        if self.fs == "erofs":
            self.tree = erofs_extract(raw, raw.parent / (raw.stem + ".tree"))
        elif self.fs != "ext4":
            raise RLError(f"unsupported filesystem in {raw}: {self.fs}")

    def exists(self, p: str) -> bool:
        if self.tree is not None:
            return (self.tree / p.lstrip("/")).exists()
        return ext4_exists(self.raw, p)

    def ls(self, p: str) -> list[str]:
        if self.tree is not None:
            d = self.tree / p.lstrip("/")
            return sorted(x.name for x in d.iterdir()) if d.is_dir() else []
        return ext4_ls(self.raw, p) if self.exists(p) else []

    def cat(self, p: str) -> str:
        if self.tree is not None:
            f = self.tree / p.lstrip("/")
            return f.read_text(errors="replace") if f.is_file() else ""
        return ext4_cat(self.raw, p)

    def root_prefix(self) -> str:
        """GSIs are system-as-root: the image root holds /system/... Otherwise ''."""
        return "/system" if self.exists("/system/build.prop") else ""


def parse_buildprop(text: str) -> dict[str, str]:
    props = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()
    return props


TD_FILE_MARKERS = ["bin/rw-system.sh", "etc/init/vndk.rc"]
TD_DIR_GLOBS = [("priv-app", "*Treble*"), ("app", "*Treble*"), ("priv-app", "*phh*"),
                ("app", "*phh*")]


def classify(view: ImageView) -> dict:
    pre = view.root_prefix()
    props = parse_buildprop(view.cat(f"{pre}/build.prop")) if pre or view.exists("/build.prop") else {}
    evidence: list[str] = []
    td = []
    for rel in TD_FILE_MARKERS:
        if view.exists(f"{pre}/{rel}"):
            td.append(f"{pre}/{rel}")
    for d, pat in TD_DIR_GLOBS:
        for name in view.ls(f"{pre}/{d}"):
            if fnmatch.fnmatch(name, pat):
                td.append(f"{pre}/{d}/{name}")
    flavor = props.get("ro.build.flavor", "")
    product = props.get("ro.product.system.name", props.get("ro.build.product", ""))
    gsi_hint = bool(re.search(r"gsi|treble|_bv|_bg|_bf|_bz", f"{flavor} {product}", re.I))
    if pre == "/system":
        evidence.append("system-as-root layout (/system/build.prop present)")
    if gsi_hint:
        evidence.append(f"build flavor/product looks generic: {flavor!r} / {product!r}")
    evidence += [f"TrebleDroid marker: {p}" for p in td]
    if td:
        kind = "trebledroid"
    elif gsi_hint and pre == "/system":
        kind = "aosp-gsi"
    elif pre == "/system":
        kind = "unknown-system-image"
    else:
        kind = "not-gsi"
    return {
        "type": kind,
        "fs": view.fs,
        "evidence": evidence,
        "props": {k: props[k] for k in sorted(props) if k.startswith(
            ("ro.build.", "ro.system.", "ro.product.system", "ro.lineage", "ro.modversion"))},
        "capabilities": CAPABILITIES[kind],
    }


CAPABILITIES = {
    "trebledroid": "Full quirk set via TrebleDroid hooks (persist.sys.phh.* props, presets) plus "
                   "injected overlays, props and blobs.",
    "aosp-gsi": "Data only: injected overlays, props and blobs. Framework-level quirks are not "
                "possible without source.",
    "unknown-system-image": "Looks like a system image but not clearly a GSI. Verify by hand "
                            "before flashing; treat as data-only.",
    "not-gsi": "Not a GSI. Refuse (device-specific ROMs for other phones are out of scope).",
}
