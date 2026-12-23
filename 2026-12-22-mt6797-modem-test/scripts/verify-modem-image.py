#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unpack a composed modem boot image and compare kernel, DTB and ramdisk hashes.

Reads an Android v0 boot image, extracts its embedded gzip kernel stream, the
appended flattened device tree and the ramdisk, hashes each, and compares them
with the build outputs from the kernel package and compose receipt. Read-only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import zlib
from pathlib import Path

MAGIC = b"ANDROID!"
FDT_MAGIC = b"\xd0\x0d\xfe\xed"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def align(value: int, page: int) -> int:
    return (value + page - 1) // page * page


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--ramdisk", type=Path, required=True)
    parser.add_argument("--dtb-rel", default="dtbs/mediatek/mt6797-gemini-pda-station-m4u.dtb")
    parser.add_argument("--expected-name", default="gemini-modem")
    parser.add_argument("--expected-cmdline", default="bootopt=64S3,32N2,64N2")
    args = parser.parse_args()
    raw = args.image.read_bytes()
    if raw[:8] != MAGIC:
        raise SystemExit("not an Android v0 boot image")
    fields = struct.unpack_from("<10I", raw, 8)
    (kernel_size, _kernel_addr, ramdisk_size, _ramdisk_addr, second_size,
     _second_addr, _tags_addr, page_size, dt_size, _unused) = fields
    if page_size < 2048 or page_size & (page_size - 1):
        raise SystemExit("invalid page size")
    kernel_offset = page_size
    kernel_end = kernel_offset + kernel_size
    ramdisk_offset = align(kernel_end, page_size)
    ramdisk_end = ramdisk_offset + ramdisk_size
    second_end = align(ramdisk_end + second_size, page_size)
    dt_end = align(second_end + dt_size, page_size)
    if align(dt_end, page_size) != len(raw):
        raise SystemExit("unpadded layout size mismatch")
    payload = raw[kernel_offset:kernel_end]
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    decompressed = decompressor.decompress(payload) + decompressor.flush()
    if not decompressor.eof or decompressor.unconsumed_tail:
        raise SystemExit("gzip stream invalid")
    appended = decompressor.unused_data
    if appended[:4] != FDT_MAGIC:
        raise SystemExit("appended DTB missing")
    dtb_size = int.from_bytes(appended[4:8], "big")
    if dtb_size != len(appended):
        raise SystemExit("appended DTB size mismatch")
    kernel_gz = payload[: len(payload) - len(appended)]
    ramdisk = raw[ramdisk_offset:ramdisk_end]
    package = args.package
    expected_image_gz = (package / "Image.gz").read_bytes()
    expected_dtb = (package / args.dtb_rel).read_bytes()
    expected_ramdisk = args.ramdisk.read_bytes()
    name = raw[48:64].split(b"\0", 1)[0].decode("ascii")
    cmdline = (raw[64:576] + raw[608:1632]).split(b"\0", 1)[0].decode("ascii")
    checks = {
        "boot_image_bytes": len(raw),
        "boot_image_at_most_16mib": len(raw) <= 16 * 1024 * 1024,
        "name": name,
        "name_matches": name == args.expected_name,
        "cmdline_matches": cmdline == args.expected_cmdline,
        "kernel_gz_bytes": len(kernel_gz),
        "kernel_gz_sha256": sha(kernel_gz),
        "kernel_gz_matches_build": kernel_gz == expected_image_gz,
        "dtb_bytes": len(appended),
        "dtb_sha256": sha(appended),
        "dtb_matches_build": appended == expected_dtb,
        "ramdisk_bytes": len(ramdisk),
        "ramdisk_sha256": sha(ramdisk),
        "ramdisk_matches_build": ramdisk == expected_ramdisk,
        "decompressed_kernel_bytes": len(decompressed),
        "hardware_write": "none",
    }
    print(json.dumps(checks, indent=2))
    if not all((checks["boot_image_at_most_16mib"], checks["name_matches"],
                checks["cmdline_matches"], checks["kernel_gz_matches_build"],
                checks["dtb_matches_build"], checks["ramdisk_matches_build"])):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
