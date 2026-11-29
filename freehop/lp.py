"""Pure-Python reader for Android dynamic-partition `super` images (liblp metadata).

Used when the `lpunpack` binary is not installed (it isn't packaged on every distro).
Format: AOSP system/core/fs_mgr/liblp/include/liblp/metadata_format.h.
Supports single-block-device super images with LINEAR and ZERO extents; refuses anything else.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

from .common import RLError

GEOMETRY_MAGIC = 0x616C4467
HEADER_MAGIC = 0x414C5030
RESERVED = 4096
GEOMETRY_SIZE = 4096
SECTOR = 512
TARGET_LINEAR, TARGET_ZERO = 0, 1

_GEOM = struct.Struct("<II32sIII")                 # 52 bytes
_HDR = struct.Struct("<IHHI32sI32s" + "III" * 4)   # 128 bytes (v1.0 fields)
_PART = struct.Struct("<36sIIII")                  # 52 bytes
_EXT = struct.Struct("<QIQI")                      # 24 bytes


def _geometry(f) -> dict:
    for off in (RESERVED, RESERVED + GEOMETRY_SIZE):    # primary, then backup
        f.seek(off)
        raw = f.read(_GEOM.size)
        magic, size, csum, max_size, slots, lbs = _GEOM.unpack(raw)
        if magic != GEOMETRY_MAGIC:
            continue
        check = raw[:8] + b"\0" * 32 + raw[40:size]
        if hashlib.sha256(check).digest() != csum:
            continue
        return {"metadata_max_size": max_size, "slots": slots, "block_size": lbs}
    raise RLError("not a super image (no valid liblp geometry)")


def read_metadata(path: Path, slot: int = 0) -> dict:
    with path.open("rb") as f:
        g = _geometry(f)
        base = RESERVED + 2 * GEOMETRY_SIZE + slot * g["metadata_max_size"]
        f.seek(base)
        hraw = f.read(_HDR.size)
        (magic, major, minor, hsize, hsum, tsize, tsum,
         p_off, p_n, p_sz, e_off, e_n, e_sz, g_off, g_n, g_sz, b_off, b_n, b_sz) = _HDR.unpack(hraw)
        if magic != HEADER_MAGIC or major != 10:
            raise RLError(f"unsupported liblp metadata (magic {magic:#x}, version {major}.{minor})")
        f.seek(base)
        full_hdr = f.read(hsize)
        check = full_hdr[:12] + b"\0" * 32 + full_hdr[44:]
        if hashlib.sha256(check).digest() != hsum:
            raise RLError("liblp header checksum mismatch")
        tables = f.read(tsize)
        if hashlib.sha256(tables).digest() != tsum:
            raise RLError("liblp tables checksum mismatch")
    if b_n != 1:
        raise RLError(f"super spans {b_n} block devices; only single-device super is supported")
    exts = [_EXT.unpack_from(tables, e_off + i * e_sz) for i in range(e_n)]
    parts = []
    for i in range(p_n):
        name, attrs, first, num, group = _PART.unpack_from(tables, p_off + i * p_sz)
        parts.append({"name": name.rstrip(b"\0").decode(), "attributes": attrs,
                      "extents": [{"sectors": n, "type": t, "start": d, "source": s}
                                  for n, t, d, s in exts[first:first + num]]})
    return {"version": f"{major}.{minor}", "geometry": g, "partitions": parts}


def unpack(super_img: Path, out_dir: Path, names: list[str] | None = None) -> dict[str, Path]:
    meta = read_metadata(super_img)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    with super_img.open("rb") as src:
        for p in meta["partitions"]:
            if names and p["name"] not in names:
                continue
            if not p["extents"]:
                continue  # empty slot partition (e.g. the inactive *_b)
            dst = out_dir / f"{p['name']}.img"
            with dst.open("wb") as out:
                for e in p["extents"]:
                    nbytes = e["sectors"] * SECTOR
                    if e["source"] != 0:
                        raise RLError(f"{p['name']}: extent on block device {e['source']}")
                    if e["type"] == TARGET_ZERO:
                        out.seek(nbytes, 1)
                        continue
                    if e["type"] != TARGET_LINEAR:
                        raise RLError(f"{p['name']}: unsupported extent type {e['type']}")
                    src.seek(e["start"] * SECTOR)
                    left = nbytes
                    while left:
                        buf = src.read(min(left, 1 << 20))
                        if not buf:
                            raise RLError(f"{p['name']}: extent runs past end of super image")
                        out.write(buf)
                        left -= len(buf)
                out.truncate(out.tell())
            written[p["name"]] = dst
    return written
