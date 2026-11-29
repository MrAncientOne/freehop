"""liblp super-image reader, against a super image built to the documented format."""
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from freehop import lp

SECTOR = 512


def build_super(path: Path, parts: dict[str, bytes], metadata_max=65536) -> None:
    """Write a minimal single-device super image (metadata v10.2, one slot)."""
    data_start = lp.RESERVED + 2 * lp.GEOMETRY_SIZE + 2 * metadata_max  # primary + backup slot
    data_start = (data_start + 1023) // 1024 * 1024
    part_tbl, ext_tbl, cursor = b"", b"", data_start
    payload = []
    for i, (name, blob) in enumerate(parts.items()):
        sectors = (len(blob) + SECTOR - 1) // SECTOR
        part_tbl += struct.pack("<36sIIII", name.encode(), 0, i, 1 if blob else 0, 0)
        if blob:
            ext_tbl += struct.pack("<QIQI", sectors, lp.TARGET_LINEAR, cursor // SECTOR, 0)
            payload.append((cursor, blob))
            cursor += sectors * SECTOR
    # fix first_extent_index for empty partitions (num_extents 0 means unused anyway)
    group_tbl = struct.pack("<36sIQ", b"default", 0, 0)
    bdev_tbl = struct.pack("<QIIQ36sI", data_start, 0, 0, cursor, b"super", 0)
    tables = part_tbl + ext_tbl + group_tbl + bdev_tbl
    hsize = 256
    descs = struct.pack("<" + "III" * 4,
                        0, len(parts), 52,
                        len(part_tbl), len(ext_tbl) // 24, 24,
                        len(part_tbl) + len(ext_tbl), 1, len(group_tbl),
                        len(part_tbl) + len(ext_tbl) + len(group_tbl), 1, len(bdev_tbl))
    tsum = hashlib.sha256(tables).digest()
    hdr = struct.pack("<IHHI", lp.HEADER_MAGIC, 10, 2, hsize) + b"\0" * 32 + \
        struct.pack("<I", len(tables)) + tsum + descs + struct.pack("<I", 0)
    hdr = hdr.ljust(hsize, b"\0")
    hsum = hashlib.sha256(hdr).digest()
    hdr = hdr[:12] + hsum + hdr[44:]
    geom = struct.pack("<II", lp.GEOMETRY_MAGIC, 52) + b"\0" * 32 + struct.pack("<III", metadata_max, 1, 4096)
    geom = geom[:8] + hashlib.sha256(geom).digest() + geom[40:]
    with path.open("wb") as f:
        f.truncate(cursor)
        for off in (lp.RESERVED, lp.RESERVED + lp.GEOMETRY_SIZE):
            f.seek(off); f.write(geom)
        f.seek(lp.RESERVED + 2 * lp.GEOMETRY_SIZE); f.write(hdr + tables)
        for off, blob in payload:
            f.seek(off); f.write(blob)


class LP(unittest.TestCase):
    def test_unpack_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            sysimg = bytes(range(256)) * 40          # 10240 bytes, 20 sectors
            vendor = b"V" * 4096
            build_super(t / "super.img", {"system_a": sysimg, "vendor_a": vendor, "system_b": b""})
            meta = lp.read_metadata(t / "super.img")
            self.assertEqual([p["name"] for p in meta["partitions"]], ["system_a", "vendor_a", "system_b"])
            out = lp.unpack(t / "super.img", t / "out")
            self.assertEqual(sorted(out), ["system_a", "vendor_a"])
            self.assertEqual(out["system_a"].read_bytes(), sysimg)
            self.assertEqual(out["vendor_a"].read_bytes(), vendor)

    def test_rejects_non_super(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "x.img"
            p.write_bytes(b"\0" * 20000)
            with self.assertRaises(Exception):
                lp.read_metadata(p)


if __name__ == "__main__":
    unittest.main()
