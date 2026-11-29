import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from freehop.image import ImageView, classify, detect_fs, unsparse
from freehop.inject import inject_ext4

HAVE_E2FS = all(shutil.which(t) for t in ("mke2fs", "debugfs", "e2fsck", "resize2fs", "dumpe2fs"))


def make_ext4(root: Path, img: Path, size_mb: int = 16) -> None:
    subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", str(root), str(img),
                    f"{size_mb}M"], check=True)


def gsi_tree(base: Path, treble: bool) -> Path:
    root = base / "root"
    (root / "system" / "bin").mkdir(parents=True)
    (root / "system" / "framework").mkdir()
    (root / "system" / "product").mkdir()
    (root / "system" / "build.prop").write_text(
        "ro.build.flavor=td_arm64_bvN-userdebug\nro.build.version.release=15\n")
    if treble:
        (root / "system" / "bin" / "rw-system.sh").write_text("#!/system/bin/sh\n")
    return root


class Sparse(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            blk = 4096
            raw_block = bytes(range(256)) * 16
            chunks = [
                struct.pack("<HHII", 0xCAC1, 0, 1, 12 + blk) + raw_block,   # RAW 1 block
                struct.pack("<HHII", 0xCAC2, 0, 2, 16) + b"\xab\xcd\xef\x01",  # FILL 2 blocks
                struct.pack("<HHII", 0xCAC3, 0, 1, 12),                     # DONT_CARE
            ]
            hdr = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, blk, 4, len(chunks), 0)
            src = t / "s.img"
            src.write_bytes(hdr + b"".join(chunks))
            out = unsparse(src, t / "r.img")
            data = out.read_bytes()
            self.assertEqual(len(data), 4 * blk)
            self.assertEqual(data[:blk], raw_block)
            self.assertEqual(data[blk:3 * blk], b"\xab\xcd\xef\x01" * (2 * blk // 4))
            self.assertEqual(data[3 * blk:], b"\0" * blk)


@unittest.skipUnless(HAVE_E2FS, "e2fsprogs not installed")
class Ext4(unittest.TestCase):
    def test_classify_trebledroid_and_plain(self):
        for treble, kind in ((True, "trebledroid"), (False, "aosp-gsi")):
            with tempfile.TemporaryDirectory() as t:
                t = Path(t)
                img = t / "system.img"
                make_ext4(gsi_tree(t, treble), img)
                self.assertEqual(detect_fs(img), "ext4")
                r = classify(ImageView(img))
                self.assertEqual(r["type"], kind, r)

    def test_inject_files_props_labels(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            img = t / "system.img"
            make_ext4(gsi_tree(t, True), img, size_mb=8)
            payload = t / "Overlay.apk"
            payload.write_bytes(b"PK" + b"x" * 3_000_000)  # larger than free space: forces a grow
            files = [{"src": payload, "dest": "/system/product/overlay/Overlay.apk", "mode": "0644",
                      "context": "u:object_r:system_file:s0"},
                     {"src": payload, "dest": "/system/system_ext/priv-app/Ims/Ims.apk",
                      "mode": "0644", "context": "u:object_r:system_file:s0"}]
            tmp = t / "tmp"
            tmp.mkdir()
            ops = inject_ext4(img, {"persist.sys.phh.example": "true"}, files, tmp)
            self.assertEqual({o["op"] for o in ops}, {"mkdir", "write", "props"})
            view = ImageView(img)
            self.assertTrue(view.exists("/system/system_ext/priv-app/Ims/Ims.apk"))
            bp = view.cat("/system/build.prop")
            self.assertIn("ro.build.flavor=td_arm64_bvN-userdebug", bp)
            self.assertIn("persist.sys.phh.example=true", bp)
            # re-injecting replaces the freehop block instead of stacking it
            inject_ext4(img, {"persist.sys.phh.example": "false"}, [], tmp)
            bp = ImageView(img).cat("/system/build.prop")
            self.assertEqual(bp.count("# --- freehop package"), 1)
            self.assertIn("persist.sys.phh.example=false", bp)
            fsck = subprocess.run(["e2fsck", "-fn", str(img)], capture_output=True)
            self.assertEqual(fsck.returncode, 0, fsck.stdout)


if __name__ == "__main__":
    unittest.main()
