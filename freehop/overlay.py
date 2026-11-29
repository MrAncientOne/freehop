"""Build a static RRO overlay APK from devices/<id>/package/overlays/<Name>/ (AndroidManifest.xml + res/).

Needs aapt2, zipalign and apksigner (Android SDK build-tools), plus framework-res.apk from the
target GSI (extracted with `./rl overlay framework-res`). The signing key is a local,
throwaway overlay key generated under work/keys/; it is not a distro release key.
"""
from __future__ import annotations

from pathlib import Path

from .common import WORK, RLError, device_dir, need_tool, run
from .image import ImageView, prepare_raw

SDK_HINT = "Install Android SDK build-tools (aapt2, zipalign, apksigner) and put them on PATH."


def framework_res(device_id: str, image: Path) -> dict:
    raw = prepare_raw(image, WORK / "overlay" / device_id / "img")
    view = ImageView(raw)
    pre = view.root_prefix()
    data_path = f"{pre}/framework/framework-res.apk"
    if not view.exists(data_path):
        raise RLError(f"{data_path} not found in image")
    out = WORK / "overlay" / device_id / "framework-res.apk"
    if view.tree is not None:
        out.write_bytes((view.tree / data_path.lstrip("/")).read_bytes())
    else:
        exe = need_tool("debugfs")
        run([exe, "-R", f'dump "{data_path}" "{out}"', str(raw)], check=True)
    return {"framework_res": str(out)}


def _key() -> tuple[Path, Path]:
    kdir = WORK / "keys"
    pk8, cert = kdir / "overlay.pk8", kdir / "overlay.x509.pem"
    if pk8.exists() and cert.exists():
        return pk8, cert
    kdir.mkdir(parents=True, exist_ok=True)
    openssl = need_tool("openssl")
    pem = kdir / "overlay.key.pem"
    run([openssl, "genrsa", "-out", str(pem), "2048"], check=True)
    run([openssl, "pkcs8", "-topk8", "-inform", "PEM", "-outform", "DER", "-nocrypt",
         "-in", str(pem), "-out", str(pk8)], check=True)
    run([openssl, "req", "-new", "-x509", "-key", str(pem), "-out", str(cert), "-days", "3650",
         "-subj", "/CN=freehop-local-overlay"], check=True)
    return pk8, cert


def build(device_id: str, name: str) -> dict:
    src = device_dir(device_id) / "package" / "overlays" / name
    manifest = src / "AndroidManifest.xml"
    if not manifest.is_file() or not (src / "res").is_dir():
        raise RLError(f"{src} needs AndroidManifest.xml and res/")
    fres = WORK / "overlay" / device_id / "framework-res.apk"
    if not fres.exists():
        raise RLError("framework-res.apk missing; run `./rl overlay framework-res <device> <image>`")
    aapt2 = need_tool("aapt2", SDK_HINT)
    zipalign = need_tool("zipalign", SDK_HINT)
    apksigner = need_tool("apksigner", SDK_HINT)
    bdir = WORK / "overlay" / device_id / name
    bdir.mkdir(parents=True, exist_ok=True)
    flat = bdir / "res.zip"
    run([aapt2, "compile", "--dir", str(src / "res"), "-o", str(flat)], check=True)
    unsigned = bdir / "unsigned.apk"
    run([aapt2, "link", "-o", str(unsigned), "-I", str(fres), "--manifest", str(manifest),
         str(flat)], check=True)
    aligned = bdir / "aligned.apk"
    run([zipalign, "-f", "4", str(unsigned), str(aligned)], check=True)
    pk8, cert = _key()
    out = device_dir(device_id) / "package" / "build" / f"{name}.apk"
    out.parent.mkdir(parents=True, exist_ok=True)
    run([apksigner, "sign", "--key", str(pk8), "--cert", str(cert), "--out", str(out),
         str(aligned)], check=True)
    return {"overlay": str(out)}
