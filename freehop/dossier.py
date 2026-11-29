"""Firmware intake: unpack stock firmware into partition trees, then build devices/<id>/dossier.json.

Extraction layout: work/firmware/<id>/extracted/<partition>/... (the partition's root).
The dossier holds facts only (paths, props, HAL names, certificate digests), never OEM binaries.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .common import WORK, RLError, device_dir, jdump, need_tool, now, real_tool, run
from .image import detect_fs, erofs_extract, f2fs_extract, prepare_raw

PARTS = ["system", "system_ext", "product", "vendor", "odm", "vendor_dlkm", "odm_dlkm"]
PROP_FILES = ["build.prop", "etc/build.prop", "system/build.prop", "default.prop"]


def extract(device_id: str, firmware: Path) -> dict:
    """Unpack a stock firmware archive or directory of images. Samsung: the AP_*.tar.md5."""
    base = WORK / "firmware" / device_id
    imgs = base / "images"
    imgs.mkdir(parents=True, exist_ok=True)
    found = _collect_images(firmware, imgs)
    super_img = found.get("super")
    if super_img:
        raw = prepare_raw(super_img, imgs / "super-raw")
        lpunpack = real_tool("lpunpack")
        if lpunpack:
            run([lpunpack, str(raw), str(imgs)], check=True, timeout=3600)
        else:  # not packaged on every distro: built-in reader
            from .lp import unpack
            unpack(raw, imgs)
        for p in imgs.glob("*.img"):
            name = re.sub(r"_[ab]$", "", p.stem)
            if name in PARTS:
                found[name] = p
    _save_avb(device_id, found)
    trees = {}
    for part in PARTS:
        if part not in found:
            continue
        raw = prepare_raw(found[part], imgs / f"{part}-raw")
        out = base / "extracted" / part
        if out.exists():
            shutil.rmtree(out)
        fs = detect_fs(raw)
        if fs == "ext4":
            exe = need_tool("debugfs")
            out.mkdir(parents=True)
            run([exe, "-R", f"rdump / {out}", str(raw)], check=True, timeout=3600)
        elif fs == "erofs":
            erofs_extract(raw, out)
        elif fs == "f2fs":
            f2fs_extract(raw, out)
        else:
            trees[part] = f"skipped: filesystem {fs}"
            continue
        trees[part] = str(out)
    if not any(not str(v).startswith("skipped") for v in trees.values()):
        raise RLError(f"no partitions extracted from {firmware}; found images: {sorted(found)}")
    return {"device": device_id, "images": {k: str(v) for k, v in found.items()}, "trees": trees}


def _collect_images(src: Path, dest: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if src.is_dir():
        for p in src.rglob("*"):
            if p.is_file():
                _maybe_add(p, dest, found)
        return found
    if src.suffix == ".zip":
        with zipfile.ZipFile(src) as z:
            if "payload.bin" in z.namelist():      # A/B OTA: images are inside payload.bin
                return _payload(src, dest)
            _safe_zip(z, dest / "zip")
        return _collect_images(dest / "zip", dest)
    if src.name.endswith((".tar", ".tar.md5")):
        with tarfile.open(src) as t:
            _safe_extract(t, dest / "tar")
        return _collect_images(dest / "tar", dest)
    _maybe_add(src, dest, found)
    return found


def _safe_zip(z: zipfile.ZipFile, out: Path) -> None:
    for n in z.namelist():
        if n.startswith("/") or ".." in Path(n).parts:
            raise RLError(f"refusing unsafe zip member: {n}")
    z.extractall(out)


def _payload(src: Path, dest: Path) -> dict[str, Path]:
    """payload.bin or an OTA zip containing it -> partition images (full OTAs only)."""
    exe = need_tool("payload-dumper-go", "Run `./rl tools fetch payload-dumper-go`.")
    out = dest / "payload"
    out.mkdir(parents=True, exist_ok=True)
    cp = run([exe, "-o", str(out), str(src)], timeout=7200)
    if cp.returncode != 0:
        raise RLError(f"payload-dumper-go failed (incremental OTAs need a base; use a full OTA):\n"
                      f"{(cp.stderr or cp.stdout or '')[-1500:]}")
    found: dict[str, Path] = {}
    for p in out.glob("*.img"):
        _maybe_add(p, dest, found)
    return found


def _safe_extract(t: tarfile.TarFile, out: Path) -> None:
    try:
        t.extractall(out, filter="data")
    except TypeError:  # Python without tarfile filters
        for m in t.getmembers():
            if m.name.startswith("/") or ".." in Path(m.name).parts or not (m.isfile() or m.isdir()):
                raise RLError(f"refusing unsafe tar member: {m.name}")
        t.extractall(out)


def _maybe_add(p: Path, dest: Path, found: dict) -> None:
    name = p.name
    if name.endswith((".tar", ".tar.md5")):
        found.update(_collect_images(p, dest / p.stem))
        return
    if name == "payload.bin":
        found.update(_payload(p, dest))
        return
    if name.endswith(".lz4"):
        lz4 = need_tool("lz4", "Install lz4.")
        out = dest / name[:-4]
        run([lz4, "-d", "-f", str(p), str(out)], check=True, timeout=3600)
        p, name = out, out.name
    m = re.match(r"^([a-z_]+?)(?:_[ab])?\.img(?:\.ext4)?$", name)
    if m and (m.group(1) in PARTS or m.group(1) in ("super", "vbmeta", "vbmeta_system",
                                                      "vbmeta_vendor", "boot", "init_boot",
                                                      "vendor_boot")):
        found[m.group(1)] = p


AVB_FIELDS = re.compile(r"^(Minimum libavb version|Header Block|Algorithm|Rollback Index(?: Location)?|"
                        r"Flags|Release String|\s+Partition Name|\s+Rollback Index Location|"
                        r"\s+Public key \(sha1\)|\s+(?:Hash|Hashtree|Chain Partition) descriptor)", re.M)


def _save_avb(device_id: str, found: dict) -> None:
    """vbmeta summaries via avbtool (descriptor names, flags, chained partitions)."""
    from .common import real_tool
    exe = real_tool("avbtool")
    out = {}
    for name in ("vbmeta", "vbmeta_system", "vbmeta_vendor"):
        if name not in found:
            continue
        if not exe:
            out[name] = "avbtool missing: run `./rl tools fetch avbtool`"
            continue
        cp = run([exe, "info_image", "--image", str(found[name])], timeout=120)
        text = (cp.stdout or "") + (cp.stderr or "")
        out[name] = [l.rstrip() for l in text.splitlines() if AVB_FIELDS.match(l)][:80] or text[-500:]
    if out:
        jdump(out, WORK / "firmware" / device_id / "avb.json")


# ---- dossier --------------------------------------------------------------------

def _props(tree: Path) -> dict[str, str]:
    props = {}
    for rel in PROP_FILES:
        f = tree / rel
        if f.is_file():
            for line in f.read_text(errors="replace").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    props.setdefault(k.strip(), v.strip())
    return props


def _vintf(tree: Path) -> tuple[list[str], dict]:
    hals, meta = set(), {}
    files = list((tree / "etc" / "vintf").glob("manifest*.xml")) + \
        list((tree / "etc" / "vintf" / "manifest").glob("*.xml"))
    for f in files:
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue
        if root.get("target-level"):
            meta["target-level"] = root.get("target-level")
        for hal in root.iter("hal"):
            name = (hal.findtext("name") or "").strip()
            fmt = hal.get("format", "hidl")
            for fq in hal.iter("fqname"):
                txt = (fq.text or "").strip()
                if fmt == "aidl":
                    hals.add(f"{name}.{txt}")
                else:
                    ver = (hal.findtext("version") or "").strip()
                    # HIDL fqname text is "@<ver>::<iface>/<inst>" already
                    hals.add(f"{name}{txt}" if txt.startswith("@") else f"{name}@{ver}::{txt}")
            for itf in hal.iter("interface"):
                iname = (itf.findtext("name") or "").strip()
                for inst in itf.iter("instance"):
                    i = (inst.text or "").strip()
                    if fmt == "aidl":
                        hals.add(f"{name}.{iname}/{i}")
                    else:
                        ver = (hal.findtext("version") or "").strip()
                        hals.add(f"{name}@{ver}::{iname}/{i}")
    return sorted(hals), meta


def _cert_digest(apk: Path) -> str:
    """sha256 of the v1 signing certificate, or a marker when only v2/v3 is present."""
    try:
        with zipfile.ZipFile(apk) as z:
            sigs = [n for n in z.namelist() if re.match(r"META-INF/[^/]+\.(RSA|DSA|EC)$", n)]
            if not sigs:
                return "unknown:no-v1-signature (use apksigner verify --print-certs)"
            blob = z.read(sigs[0])
    except (zipfile.BadZipFile, OSError):
        return "unknown:bad-zip"
    openssl = real_tool("openssl")
    if not openssl:
        return "unknown:openssl-missing"
    cp = run([openssl, "pkcs7", "-inform", "DER", "-print_certs"], input=blob, text=False)
    pem = cp.stdout.decode(errors="replace") if cp.stdout else ""
    m = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S)
    if not m:
        return "unknown:pkcs7-parse"
    cp2 = run([openssl, "x509", "-outform", "DER"], input=m.group(0).encode(), text=False)
    return "sha256:" + hashlib.sha256(cp2.stdout).hexdigest()


RES_TYPES = {"bool", "dimen", "integer", "string", "fraction", "color"}  # cmd overlay lookup can
# resolve these; arrays and styles it cannot.
MAX_RESOURCE_KEYS = 600


_VALUES: dict[str, set] = {}


def parse_aapt2_resources(text: str) -> tuple[set[str], dict[str, str]]:
    """`aapt2 dump resources` -> ({type/name}, {type/name: default-config value}). Only types
    `cmd overlay lookup` can resolve; a value is the line `() <value>` right after the entry."""
    names, values = set(), {}
    for t, name, val in re.findall(r"resource 0x[0-9a-fA-F]+ (\w+)/([\w.]+)[^\n]*(?:\n\s*\(\)\s*([^\n]*))?",
                                   text):
        if t not in RES_TYPES:
            continue
        names.add(f"{t}/{name}")
        if val.strip():
            values[f"{t}/{name}"] = val.strip()
    return names, values


def overlay_values() -> dict:
    """Static stock values from the overlay APKs read by the last _overlay_keys call. A key set to
    different values by two overlays is left out (which one wins depends on runtime priority)."""
    return {k: next(iter(v)) for k, v in sorted(_VALUES.items()) if len(v) == 1}


def declared_features(trees: list[Path]) -> list[str]:
    """<feature name=...> from every stock permissions XML: what stock declares to apps."""
    feats = set()
    for t in trees:
        for f in list(t.rglob("etc/permissions/*.xml")) + list(t.rglob("etc/sysconfig/*.xml")):
            try:
                for el in ET.parse(f).getroot().iter("feature"):
                    if el.get("name"):
                        feats.add(el.get("name"))
            except (ET.ParseError, OSError):
                continue
    return sorted(feats)


def _overlay_keys(ext: Path, overlay_apks: list[str]) -> dict:
    """Which resources the OEM's own overlays change, per target package (via aapt2).

    This is the generic source of comparison keys: whatever the vendor overlaid on stock is
    exactly what a GSI might be missing.
    """
    from .common import real_tool
    aapt2 = real_tool("aapt2")
    if not aapt2:
        return {"_missing": "aapt2 not found: `./rl tools fetch build-tools`"}
    keys: dict[str, set] = {}
    _VALUES.clear()
    for rel in overlay_apks:
        apk = ext / rel
        man = run([aapt2, "dump", "xmltree", "--file", "AndroidManifest.xml", str(apk)], timeout=60)
        m = re.search(r'targetPackage\([^)]*\)="([^"]+)"', man.stdout or "")
        if not m:
            continue
        res = run([aapt2, "dump", "resources", str(apk)], timeout=120)
        names, values = parse_aapt2_resources(res.stdout or "")
        keys.setdefault(m.group(1), set()).update(names)
        for k, v in values.items():
            _VALUES.setdefault(f"{m.group(1)}:{k}", set()).add(v)
        if not keys[m.group(1)]:
            del keys[m.group(1)]
    out = {pkg: sorted(v) for pkg, v in sorted(keys.items())}
    total = sum(len(v) for v in out.values())
    if total > MAX_RESOURCE_KEYS:
        # keep the framework and SystemUI first: that is where display and telephony config lives
        order = sorted(out, key=lambda p: (p not in ("android", "com.android.systemui"), p))
        kept, budget = {}, MAX_RESOURCE_KEYS
        for pkg in order:
            kept[pkg] = out[pkg][:budget]
            budget -= len(kept[pkg])
            if budget <= 0:
                break
        out = kept
    return out


def _load_avb(device_id: str) -> dict:
    from .common import jload
    return jload(WORK / "firmware" / device_id / "avb.json", default={})


def build(device_id: str) -> dict:
    ext = WORK / "firmware" / device_id / "extracted"
    if not ext.is_dir():
        raise RLError(f"nothing extracted at {ext}; run `./rl firmware extract` first")
    props, hals, vintf_meta, apps, perms, overlays = {}, set(), {}, [], [], []
    for part in PARTS:
        tree = ext / part
        if not tree.is_dir():
            continue
        roots = [tree, tree / "system"] if part == "system" else [tree]
        for r in roots:
            for k, v in _props(r).items():
                props.setdefault(k, v)
        h, meta = _vintf(tree)
        hals |= set(h)
        if part == "vendor":
            vintf_meta = meta
        if part in ("system", "system_ext", "product"):
            for apk in sorted(tree.rglob("*.apk")):
                rel = f"{part}/{apk.relative_to(tree)}"
                entry = {"path": rel, "size": apk.stat().st_size}
                if "/priv-app/" in f"/{apk.relative_to(tree)}" or "/overlay/" in rel:
                    entry["cert"] = _cert_digest(apk)
                if "/overlay/" in rel:
                    overlays.append(rel)
                apps.append(entry)
            for x in sorted(tree.rglob("etc/permissions/*.xml")) + sorted(tree.rglob("etc/sysconfig/*.xml")):
                perms.append(f"{part}/{x.relative_to(tree)}")
    keys = ["ro.board.platform", "ro.hardware", "ro.product.vendor.device", "ro.product.vendor.model",
            "ro.vendor.build.fingerprint", "ro.vendor.build.security_patch", "ro.vendor.api_level",
            "ro.board.api_level", "ro.board.first_api_level", "ro.product.first_api_level",
            "ro.vndk.version", "ro.build.version.release", "ro.build.version.sdk"]
    dossier = {
        "device": device_id, "built": now(),
        "platform": props.get("ro.board.platform"),
        "vendor_api_level": props.get("ro.vendor.api_level") or props.get("ro.board.api_level")
        or props.get("ro.board.first_api_level"),
        "vndk_version": props.get("ro.vndk.version"),
        "vintf": vintf_meta,
        "key_props": {k: props[k] for k in keys if k in props},
        "props": props,
        "hals": sorted(hals),
        "apps": apps,
        "overlays": overlays,
        "permission_files": perms,
        "avb": _load_avb(device_id),
        "overlay_keys": _overlay_keys(ext, overlays),
        "overlay_values": overlay_values(),
        "declared_features": declared_features([p for p in ext.iterdir() if p.is_dir()]) if ext.exists() else [],
        "candidates": {
            "ims": [a["path"] for a in apps if re.search(r"ims", a["path"], re.I)],
            "camera": [a["path"] for a in apps if re.search(r"camera", a["path"], re.I)],
            "carrier": [a["path"] for a in apps if re.search(r"carrier", a["path"], re.I)],
        },
    }
    out = device_dir(device_id) / "dossier.json"
    jdump(dossier, out)
    return {"dossier": str(out), "platform": dossier["platform"],
            "vendor_api_level": dossier["vendor_api_level"], "hals": len(dossier["hals"]),
            "apps": len(apps), "candidates": {k: len(v) for k, v in dossier["candidates"].items()}}
