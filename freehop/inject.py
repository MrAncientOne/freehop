"""Pipeline 2 core: inject a device package (data only) into a GSI system image.

Data only means files (overlay APKs, blobs, permission XMLs) and build.prop lines. No code
patching. ext4 images are modified in place with debugfs; EROFS is not writable here.
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

from .common import JOBS, WORK, RLError, device_dir, jdump, jload, need_tool, now, run, stamp
from .image import E2_HINT, debugfs, detect_fs, ext4_cat, ext4_exists, prepare_raw

DEFAULT_CONTEXT = "u:object_r:system_file:s0"
PROP_MARK = "# --- freehop package"
_SAFE_DEST = re.compile(r"^/system/[A-Za-z0-9._@+/-]+$")


def load_package(device_id: str) -> dict:
    pkg_dir = device_dir(device_id) / "package"
    man = jload(pkg_dir / "manifest.json", default={"props": {}, "files": []})
    rules_applied = jload(pkg_dir / "rules-applied.json", default={"props": {}})
    props = dict(rules_applied.get("props", {}))
    props.update(man.get("props", {}))
    files = []
    for f in man.get("files", []):
        files.append(_resolve_file(device_id, pkg_dir, f))
    for ov in man.get("overlays", []):
        name = Path(ov).name
        apk = pkg_dir / "build" / f"{name}.apk"
        if not apk.exists():
            raise RLError(f"overlay {ov} not built; run `./rl overlay build {device_id} {ov}`")
        files.append({"src": apk, "dest": f"/system/product/overlay/{name}.apk",
                      "mode": "0644", "context": DEFAULT_CONTEXT})
    return {"props": props, "files": files, "rules": rules_applied.get("rules", [])}


def _resolve_file(device_id: str, pkg_dir: Path, f: dict) -> dict:
    src = f.get("src", "")
    if src.startswith("pkg:"):
        path = pkg_dir / src[4:]
    elif src.startswith("firmware:"):
        path = WORK / "firmware" / device_id / "extracted" / src[9:]
    else:
        raise RLError(f"file src must start with pkg: or firmware: ({src!r})")
    if not path.is_file():
        raise RLError(f"package file not found: {path}")
    dest = f.get("dest", "")
    if not _SAFE_DEST.match(dest) or ".." in dest:
        raise RLError(f"dest must be an absolute /system/... path without '..': {dest!r}")
    mode = f.get("mode", "0644")
    if not re.fullmatch(r"0?[0-7]{3}", mode) or int(mode, 8) & 0o6000:
        raise RLError(f"mode {mode!r} refused (setuid/setgid bits are not allowed)")
    return {"src": path, "dest": dest, "mode": mode, "context": f.get("context", DEFAULT_CONTEXT)}


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _dumpe2fs(img: Path) -> dict:
    exe = need_tool("dumpe2fs", E2_HINT)
    out = run([exe, "-h", str(img)], check=True).stdout
    info = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip()] = v.strip()
    return info


def _e2fsck(img: Path, *extra: str, must_be_clean: bool = False) -> None:
    exe = need_tool("e2fsck", E2_HINT)
    flags = ["-fn"] if must_be_clean else ["-fy"]
    cp = run([exe, *flags, *extra, str(img)], timeout=1800)
    ok = cp.returncode == 0 if must_be_clean else cp.returncode in (0, 1)
    if not ok:
        raise RLError(f"e2fsck {' '.join(flags + list(extra))} failed ({cp.returncode}):\n"
                      f"{(cp.stdout or '')[-2000:]}{(cp.stderr or '')[-2000:]}")


def _resize(img: Path, size: str | None) -> None:
    exe = need_tool("resize2fs", E2_HINT)
    args = [exe, "-M", str(img)] if size is None else [exe, str(img), size]
    cp = run(args, timeout=1800)
    if cp.returncode != 0:
        raise RLError(f"resize2fs failed: {(cp.stderr or cp.stdout or '').strip()}")


def _parents(dest: str) -> list[str]:
    parts = dest.strip("/").split("/")[:-1]
    return ["/" + "/".join(parts[: i + 1]) for i in range(len(parts))]


def inject_ext4(img: Path, props: dict, files: list[dict], tmp: Path) -> list[dict]:
    info = _dumpe2fs(img)
    features = info.get("Filesystem features", "")
    if "shared_blocks" in features:
        _e2fsck(img, "-E", "unshare_blocks")
    block = int(info.get("Block size", "4096"))
    blocks = int(info.get("Block count", "0"))
    payload = sum(f["src"].stat().st_size for f in files) + 65536
    extra = payload + len(files) * 8 * block + (16 << 20)
    _e2fsck(img)
    _resize(img, f"{(blocks * block + extra) // 1024}K")

    ops: list[dict] = []
    cmds: list[str] = []
    ctx_files: dict[str, Path] = {}

    def ctx_file(ctx: str) -> Path:
        if ctx not in ctx_files:
            p = tmp / f"ctx{len(ctx_files)}"
            p.write_bytes(ctx.encode() + b"\0")
            ctx_files[ctx] = p
        return ctx_files[ctx]

    made_dirs: set[str] = set()
    for f in files:
        for d in _parents(f["dest"]):
            if d in made_dirs or ext4_exists(img, d):
                made_dirs.add(d)
                continue
            cmds += [f'mkdir "{d}"', f'sif "{d}" mode 040755', f'sif "{d}" uid 0',
                     f'sif "{d}" gid 0',
                     f'ea_set -f "{ctx_file(DEFAULT_CONTEXT)}" "{d}" security.selinux']
            made_dirs.add(d)
            ops.append({"op": "mkdir", "path": d, "context": DEFAULT_CONTEXT})
        dest = f["dest"]
        parent, name = dest.rsplit("/", 1)
        if ext4_exists(img, dest):
            cmds.append(f'rm "{dest}"')
        cmds += [f'cd "{parent}"', f'write "{f["src"]}" "{name}"', 'cd /',
                 f'sif "{dest}" mode 0100{int(f["mode"], 8):03o}', f'sif "{dest}" uid 0',
                 f'sif "{dest}" gid 0',
                 f'ea_set -f "{ctx_file(f["context"])}" "{dest}" security.selinux']
        ops.append({"op": "write", "path": dest, "sha256": _sha256(f["src"]),
                    "mode": f["mode"], "context": f["context"]})

    if props:
        bp = "/system/build.prop" if ext4_exists(img, "/system/build.prop") else "/build.prop"
        text = ext4_cat(img, bp)
        text = text.split(f"\n{PROP_MARK}")[0].rstrip("\n") + "\n"
        text += f"{PROP_MARK} (freehop {now()}) ---\n"
        for k, v in sorted(props.items()):
            if not re.fullmatch(r"[A-Za-z0-9._-]+", k) or "\n" in str(v):
                raise RLError(f"bad prop {k!r}")
            text += f"{k}={v}\n"
        local = tmp / "build.prop"
        local.write_text(text)
        stat = debugfs(img, f'stat "{bp}"')
        m = re.search(r"Mode:\s+0?(\d+)", stat)
        mode = m.group(1) if m else "644"
        parent, name = bp.rsplit("/", 1)
        cmds += [f'rm "{bp}"', f'cd "{parent or "/"}"', f'write "{local}" "{name}"', "cd /",
                 f'sif "{bp}" mode 0100{mode[-3:]}', f'sif "{bp}" uid 0', f'sif "{bp}" gid 0',
                 f'ea_set -f "{ctx_file(DEFAULT_CONTEXT)}" "{bp}" security.selinux']
        ops.append({"op": "props", "path": bp, "props": props})

    script = tmp / "debugfs.cmds"
    script.write_text("\n".join(cmds) + "\n")
    exe = need_tool("debugfs", E2_HINT)
    cp = run([exe, "-w", "-f", str(script), str(img)], timeout=1800)
    errors = [l for l in (cp.stderr or "").splitlines()
              if l.strip() and not l.startswith("debugfs ") and "Allocated inode" not in l]
    if cp.returncode != 0 or errors:
        raise RLError("debugfs write failed:\n" + "\n".join(errors[-30:]))

    _e2fsck(img)
    _resize(img, None)
    _e2fsck(img, must_be_clean=True)
    _verify(img, ops)
    return ops


def _verify(img: Path, ops: list[dict]) -> None:
    for op in ops:
        if op["op"] not in ("write", "mkdir"):
            continue
        out = debugfs(img, f'ea_get "{op["path"]}" security.selinux')
        if op["context"] not in out:
            raise RLError(f"verification failed: {op['path']} label is not {op['context']}: {out!r}")


def run_inject(job: str, device_id: str, image: Path) -> dict:
    pkg = load_package(device_id)
    workdir = WORK / "inject" / job / stamp()
    raw = prepare_raw(image, workdir)
    fs = detect_fs(raw)
    if fs != "ext4":
        raise RLError(f"image filesystem is {fs}; injection supports ext4 only in this proof of "
                      "concept (see docs/package-format.md, EROFS).")
    with tempfile.TemporaryDirectory(dir=workdir) as t:
        ops = inject_ext4(raw, pkg["props"], pkg["files"], Path(t))
    out_img = workdir / "system.img"
    os.replace(raw, out_img)
    record = {"job": job, "device": device_id, "source_image": str(image),
              "source_sha256": _sha256(image), "output_image": str(out_img),
              "output_size": out_img.stat().st_size, "ops": ops, "rules": pkg["rules"],
              "created": now()}
    jdump(record, JOBS / job / "injections" / f"{workdir.name}.json")
    return record
