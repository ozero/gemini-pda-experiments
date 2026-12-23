#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compose and verify a non-flashing modem test boot image.

Takes a validated mt6797-a53-modem kernel package, builds a minimal public
initramfs (Alpine busybox + pinned keymap + selected package modules + the
release handover init), and writes:
  OUTPUT_DIR/ramdisk.img
  OUTPUT_DIR/boot.img          unpadded LK Android-v0 image
  OUTPUT_DIR/boot2-padded.img  exact 16 MiB slot image
  OUTPUT_DIR/modem-image.json  build inputs, hashes, sizes and verification
It never opens a block device or writes a partition.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[2]
ARCH = WORKSPACE / "gemini-pda-arch"
BOOT_TOOLS = ARCH / "image" / "tools"
RELEASE_DIR = ARCH / "image" / "release"
ALPINE_URL = "https://dl-cdn.alpinelinux.org/alpine/v3.22/releases/aarch64/alpine-minirootfs-3.22.8-aarch64.tar.gz"
ALPINE_SHA256 = "36091efacd083c1cf5a8c837272530bff4fc72db1fbfdef559f52de0d890bca4"
KEYMAP_URL = "https://raw.githubusercontent.com/torvalds/linux/v7.1/drivers/tty/vt/defkeymap.c_shipped"
KEYMAP_SHA256 = "318f48316e6bed5ada064879535ec2bca470dc1a8b8c9abd1d92da81bb2c6c7c"
NAME = "gemini-modem"
CMDLINE = "bootopt=64S3,32N2,64N2"
DTB_REL = Path("dtbs/mediatek/mt6797-gemini-pda-station-m4u.dtb")
MODULES = (
    # release/init CPU frequency and A72 set
    "mt6797-a72", "da9213-legacy-regulator", "mt6797-vsram-regulator",
    "clk-mt6797-mcusys", "cpufreq-dt", "mtk-cci-devfreq", "battery-headroom",
    # station and card modules packed by compose-station.py
    "gemini-lid", "leds-aw9120", "regulator-haptic", "mt6797-consys",
    "mt6797-wlan-core", "mac", "mt6797-gate-unused",
    "novatek-nt36xxx", "kfifo_buf", "industrialio-triggered-buffer",
    "bmi160_core", "bmi160_i2c", "stk3310", "clk-mt6797-mfg",
    "rt5735-regulator", "drm_shmem_helper", "gpu-sched", "panfrost",
    "mc", "videodev", "v4l2-async", "v4l2-fwnode", "videobuf2-common",
    "videobuf2-memops", "videobuf2-v4l2", "videobuf2-dma-contig",
    "clk-mt6797-cam", "mt6797-seninf", "hi556", "bluetooth", "rfcomm",
    "btmt6797", "mtk-btcvsd", "mt6797-btcvsd", "gnss-mt6797", "radio-mt6797",
    "v4l2-mem2mem", "v4l2-h264", "v4l2-vp9", "clk-mt6797-vdec", "mt6797-vdec",
    "snd", "snd-timer", "snd-pcm", "snd-pcm-dmaengine", "snd-soc-core",
    "snd-soc-mtk-common", "snd-soc-mt6351", "snd-soc-aw8738",
    "snd-soc-mt6797-afe", "mt6797-mt6351",
    "phy-mtk-mipi-dsi-drv", "clk-mt6797-mm", "mtk-smi", "mtk_iommu",
    "mtk-mmsys", "mtk-mutex", "drm_panel_orientation_quirks", "drm",
    "panel-novatek-nt36672e", "drm_kms_helper", "drm_dma_helper", "cec",
    "drm_display_helper", "drm_client_lib", "mediatek-drm",
)
DIR, FILE, LNK, CHR = 0o040000, 0o100000, 0o120000, 0o020000
JP_KEYMAP_SHA256 = "001a714f4681f71186d0ed99260a530b2984d2b5a4749e923ffd1fc2261bd1c1"


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def jp_keymap_bytes() -> bytes:
    """Load the pre-generated JIS English-group bkeymap from its hex source."""
    source = HERE / "gemini-jp.bkeymap.hex"
    text = "".join(line.strip() for line in source.read_text().splitlines()
                   if line.strip() and not line.lstrip().startswith("#"))
    data = bytes.fromhex(text)
    if (len(data) != 2311 or data[:7] != b"bkeymap"
            or hashlib.sha256(data).hexdigest() != JP_KEYMAP_SHA256):
        raise SystemExit("invalid JIS bkeymap source")
    return data


def build_usb_shell(cache: Path) -> Path:
    """Compile the static USB-DATA TCP shell daemon for the initramfs."""
    source = HERE / "usb-shelld.c"
    binary = cache / "usb-shelld"
    subprocess.run([
        "aarch64-linux-gnu-gcc", "-static", "-Os", "-s", "-Wall", "-Wextra", "-Werror",
        "-fno-ident", "-Wl,--build-id=none", "-o", str(binary), str(source),
    ], check=True)
    return binary


def fdt_nodes(data: bytes) -> dict[str, dict[str, bytes]]:
    """Return path -> properties for a flattened device tree."""
    (magic, total, off_struct, off_strings, off_rsvmap, version, last_comp,
     boot_cpu, size_strings, size_struct) = struct.unpack_from(">10I", data, 0)
    if magic != 0xD00DFEED or total != len(data):
        raise SystemExit("invalid flattened device tree header")
    pos, end = off_struct, off_struct + size_struct
    path: list[str] = []
    nodes: dict[str, dict[str, bytes]] = {}
    while pos < end:
        token, = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == 1:  # FDT_BEGIN_NODE
            zero = data.index(b"\0", pos)
            name = data[pos:zero].decode("latin1")
            pos = (zero + 1 + 3) & ~3
            path.append(name)
            nodes["/" + "/".join(part for part in path if part)] = {}
        elif token == 2:  # FDT_END_NODE
            path.pop()
        elif token == 3:  # FDT_PROP
            length, nameoff = struct.unpack_from(">II", data, pos)
            pos += 8
            zero = data.index(b"\0", off_strings + nameoff)
            name = data[off_strings + nameoff:zero].decode("latin1")
            nodes["/" + "/".join(part for part in path if part)][name] = data[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 4:  # FDT_NOP
            continue
        elif token == 9:  # FDT_END
            break
        else:
            raise SystemExit(f"invalid FDT token 0x{token:x}")
    return nodes


def validate_lk_handoff_dtb(path: Path, data: bytes) -> dict[str, int]:
    """Require the vendor-LK DTB nodes platform_fdt_scp()/ATF lookup expect."""
    nodes = fdt_nodes(data)

    def compatibles(node: str) -> set[str]:
        return {part.decode("ascii") for part in nodes.get(node, {}).get("compatible", b"").split(b"\0") if part}

    def with_compatible(value: str) -> list[str]:
        return [node for node, props in nodes.items() if value in compatibles(node)]

    scp = [node for node in with_compatible("mediatek,scp")
           if nodes[node].get("status", b"").split(b"\0")[0] == b"disabled"]
    missing = []
    if not scp:
        missing.append("disabled device node compatible 'mediatek,scp'")
    for value in ("mediatek,mt6797-atf-ramdump-memory", "mediatek,cache-dump-memory",
                  "mediatek,reserve-memory-scp_share"):
        if not with_compatible(value):
            missing.append(f"node compatible '{value}'")
    cpus = [node for node in nodes if node.startswith("/cpus/") and
            any("arm,cortex-a" in c for c in compatibles(node))]
    if not cpus or any("clock-frequency" not in nodes[node] for node in cpus):
        missing.append("clock-frequency on every CPU node")
    if missing:
        raise SystemExit(f"{path} is not vendor-LK bootable: missing " + "; ".join(missing))
    return {"scp_nodes": len(scp), "cpu_nodes": len(cpus)}


def fetch(url: str, sha256: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and sha(destination) == sha256:
        return
    partial = destination.with_suffix(destination.suffix + ".partial")
    try:
        subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                        "-o", str(partial), url], check=True)
        if sha(partial) != sha256:
            raise SystemExit(f"checksum mismatch for {url}")
        partial.replace(destination)
    finally:
        if partial.exists():
            partial.unlink()


def newc(entries: list[tuple[str, int, bytes, int, int, int]]) -> bytes:
    """entries: (name, mode, data, uid, gid, rdev)"""
    out = bytearray()
    for ino, (name, mode, data, uid, gid, rdev) in enumerate(
        sorted(entries, key=lambda item: item[0]) + [("TRAILER!!!", 0, b"", 0, 0, 0)], 1
    ):
        raw = name.encode("utf-8") + b"\0"
        major, minor = (rdev >> 8) & 0xFFF, rdev & 0xFF
        fields = [ino if name != "TRAILER!!!" else 0, mode, uid, gid, 1, 0, len(data), 0, 0,
                  major, minor, len(raw), 0]
        out += b"070701" + b"".join(b"%08x" % field for field in fields) + raw
        out += bytes(-len(out) % 4)
        out += data
        out += bytes(-len(out) % 4)
    return bytes(out + bytes(-len(out) % 512))


def build_initramfs(package: Path, release: str, output: Path, cache: Path,
                    layout: str = "us", usb_shell: bool = False) -> None:
    alpine = cache / "alpine-minirootfs-3.22.8-aarch64.tar.gz"
    fetch(ALPINE_URL, ALPINE_SHA256, alpine)
    init_data = (RELEASE_DIR / "init").read_bytes()
    if layout == "us":
        defkeymap = cache / "defkeymap.c_shipped"
        keymap = cache / "gemini-us.bkeymap"
        fetch(KEYMAP_URL, KEYMAP_SHA256, defkeymap)
        keymap.unlink(missing_ok=True)
        subprocess.run([sys.executable, str(BOOT_TOOLS / "generate-console-keymap.py"),
                        "--source", str(defkeymap), "--output", str(keymap)], check=True,
                       stdout=subprocess.DEVNULL)
        keymap_name = "etc/gemini-us.bkeymap"
        keymap_data = keymap.read_bytes()
    elif layout == "jp":
        keymap_name = "etc/gemini-jp.bkeymap"
        keymap_data = jp_keymap_bytes()
        needle = b"/etc/gemini-us.bkeymap"
        if init_data.count(needle) != 1:
            raise SystemExit("cannot patch keymap path in release init")
        init_data = init_data.replace(needle, b"/etc/gemini-jp.bkeymap")
    else:
        raise SystemExit(f"unknown keymap layout: {layout}")
    entries: list[tuple[str, int, bytes, int, int, int]] = []

    def add_file(name: str, data: bytes, mode: int = 0o644) -> None:
        entries.append((name, FILE | mode, data, 0, 0, 0))

    def add_dir(name: str) -> None:
        entries.append((name, DIR | 0o755, b"", 0, 0, 0))

    for directory in ("/dev", "/proc", "/sys", "/run", "/tmp", "/root", "/etc", "/bin",
                      "/lib", f"/lib/modules/{release}", "/mnt/data", "/newroot", "/card"):
        add_dir(directory.lstrip("/"))
    entries.append(("dev/console", CHR | 0o600, b"", 0, 0, (5 << 8) | 1))
    with tarfile.open(alpine) as tar:
        for name, destination, mode in (
            ("bin/busybox", "bin/busybox", 0o755),
            ("lib/ld-musl-aarch64.so.1", "lib/ld-musl-aarch64.so.1", 0o755),
        ):
            try:
                member = tar.getmember(name)
            except KeyError:
                member = tar.getmember("./" + name)
            data = tar.extractfile(member).read()
            add_file(destination, data, mode)
    entries.append(("bin/sh", LNK | 0o777, b"busybox", 0, 0, 0))
    entries.append(("lib/libc.musl-aarch64.so.1", LNK | 0o777, b"ld-musl-aarch64.so.1", 0, 0, 0))
    add_file("init", init_data, 0o755)
    if usb_shell:
        add_file("bin/usb-net-shell", (HERE / "usb-net-shell").read_bytes(), 0o755)
        add_file("bin/usb-shelld", build_usb_shell(cache).read_bytes(), 0o755)
    add_file("etc/profile", (RELEASE_DIR / "profile").read_bytes(), 0o644)
    add_file("etc/passwd", b"root:x:0:0:root:/root:/bin/sh\n", 0o644)
    add_file("etc/group", b"root:x:0:\n", 0o644)
    add_file("etc/shells", b"/bin/sh\n", 0o644)
    add_file(keymap_name, keymap_data, 0o644)
    # The release profile defines an on-screen helper shell; also expose a UART
    # login shell so the UART output and commands are directly observable.
    inittab = (b"ttyS0::respawn:/bin/busybox sh -l\n"
               b"tty1::respawn:/bin/busybox sh -l\n"
               + (b"::respawn:/bin/usb-net-shell\n" if usb_shell else b"")
               + b"::ctrlaltdel:/bin/busybox true\n"
               b"::shutdown:/bin/busybox sync\n")
    add_file("etc/inittab", inittab, 0o644)

    module_files = {path.name: path for path in (package / "modules").rglob("*.ko")}
    for module in MODULES:
        path = module_files.get(module + ".ko")
        if path is None:
            raise SystemExit(f"package lacks required module: {module}.ko")
        add_file(f"lib/modules/{release}/{path.name}", path.read_bytes(), 0o644)
    archive = newc(entries)
    compressed = lzma.compress(archive, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32,
                               preset=9 | lzma.PRESET_EXTREME)
    output.write_bytes(compressed)
    print(f"ramdisk={output} bytes={len(compressed)} members={len(entries)} sha256={sha(output)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "gemini-pda-modem-test")
    parser.add_argument("--layout", choices=("us", "jp"), default="us",
                        help="console keymap layout baked into the initramfs")
    parser.add_argument("--usb-shell", action="store_true",
                        help="include automatic usb0 setup and the TCP shell daemon")
    parser.add_argument("--dtb", type=Path,
                        help="override the package DTB path")
    args = parser.parse_args()
    package = args.package.resolve()
    output = args.output.resolve()
    if output.exists():
        raise SystemExit(f"refusing to overwrite output directory: {output}")
    provenance = json.loads((package / "provenance" / "build.json").read_text())
    if provenance.get("build_profile") != "mt6797-a53-modem":
        raise SystemExit(f"unexpected build profile: {provenance.get('build_profile')}")
    release = provenance["kernel_release"]
    if release != "7.3.8-gemini-a53-modem":
        raise SystemExit(f"unexpected kernel release: {release}")
    image_gz = package / "Image.gz"
    dtb = args.dtb.resolve() if args.dtb else package / DTB_REL
    if not image_gz.is_file() or not dtb.is_file():
        raise SystemExit("package lacks Image.gz or Gemini DTB")
    dtb_nodes = validate_lk_handoff_dtb(dtb, dtb.read_bytes())
    output.mkdir(parents=True)
    ramdisk = output / "ramdisk.img"
    build_initramfs(package, release, ramdisk, args.cache, args.layout, args.usb_shell)
    boot = output / "boot.img"
    subprocess.run([
        sys.executable, str(BOOT_TOOLS / "build-android-boot-v0.py"),
        "--kernel", str(image_gz), "--ramdisk", str(ramdisk), "--dtb", str(dtb),
        "--name", NAME, "--cmdline", CMDLINE,
        "--kernel-addr", "0x40200000", "--ramdisk-addr", "0x45000000",
        "--second-addr", "0x40f00000", "--tags-addr", "0x44000000",
        "--lk-android8", "--output", str(boot),
    ], check=True)
    raw = boot.read_bytes()
    if len(raw) > 16 * 1024 * 1024:
        raise SystemExit(f"boot.img exceeds 16 MiB: {len(raw)}")
    padded = output / "boot2-padded.img"
    padded.write_bytes(raw + bytes(16 * 1024 * 1024 - len(raw)))
    # Unpack the image again with the repository's LK analyzer and byte-compare.
    analysis = subprocess.run([
        sys.executable, str(BOOT_TOOLS / "analyze-lk-boot-image.py"), "--validate-lk",
        "--expected-image-gz", str(image_gz), "--expected-dtb", str(dtb),
        "--expected-ramdisk", str(ramdisk), "--expected-name", NAME,
        "--expected-cmdline", CMDLINE, str(boot),
    ], check=True, text=True, stdout=subprocess.PIPE)
    (output / "unpack.txt").write_text(analysis.stdout)
    record = {
        "profile": provenance["build_profile"],
        "kernel_release": release,
        "package": str(package),
        "package_provenance_sha256": sha(package / "provenance" / "build.json"),
        "image_gz": {"path": str(image_gz), "bytes": image_gz.stat().st_size, "sha256": sha(image_gz)},
        "dtb": {"path": str(dtb), "bytes": dtb.stat().st_size, "sha256": sha(dtb),
                "lk_handoff_nodes": dtb_nodes},
        "ramdisk": {"path": str(ramdisk), "bytes": ramdisk.stat().st_size, "sha256": sha(ramdisk)},
        "keymap_layout": args.layout,
        **({"usb_shell": {"listen": "10.15.19.82:2323", "device": "usb0",
                          "source_sha256": sha(HERE / "usb-shelld.c")}}
           if args.usb_shell else {}),
        "boot_img": {"path": str(boot), "bytes": len(raw), "sha256": sha(boot)},
        "boot2_padded_img": {"path": str(padded), "bytes": padded.stat().st_size, "sha256": sha(padded)},
        "lk_validation": "passed",
    }
    (output / "modem-image.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
