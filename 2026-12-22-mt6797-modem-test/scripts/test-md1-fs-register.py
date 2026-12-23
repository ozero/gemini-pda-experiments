#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Hardware-free test for md1-fs-register.py using private backup copies.

Reads copies of nvdata.img, protect1.img and protect2.img with debugfs (never
mounts them), extracts their md/ trees into temporary directories, mounts real
size-limited tmpfs roots inside an unprivileged bubblewrap mount namespace,
runs the loader against an LD_PRELOAD provider double, and verifies the copies
and tmpfs contents byte-for-byte. No real partition is opened or written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parents[2]
DEFAULT_LOADER = WORKSPACE / "gemini-pda-arch" / "image" / "tools" / "md1-fs-register.py"
FIXTURE = HERE.parent / "fixtures" / "fake-provider.c"
NAMES = ("nvdata", "protect1", "protect2")
C_MAIN = r"""
import hashlib, json, os, pathlib, subprocess, sys
config = json.loads(pathlib.Path(sys.argv[1]).read_text())
root = pathlib.Path(config["root"])
loader = config["loader"]
sources = [config["sources"][n] for n in ("Z", "X", "Y")]
provider = config["provider"]
log = config["log"]
shim = config["shim"]

def digest_tree(base):
    base = pathlib.Path(base)
    result = {}
    for path in sorted(base.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(base).as_posix()
        result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result

expected = {n: digest_tree(pathlib.Path(s) / "md") for n, s in zip(("nvdata", "protect1", "protect2"), sources)}
env = dict(os.environ, LD_PRELOAD=shim, MD1_FAKE_PROVIDER_LOG=log)
cmd = [sys.executable, loader, *sources, "--root", str(root), "--provider", provider,
       "--register", "--confirm-modem-start"]
proc = subprocess.run(cmd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
print(proc.stdout, end="")
if proc.returncode != 0:
    print(proc.stderr, file=sys.stderr)
    raise SystemExit(proc.returncode)

mounts = {}
for line in pathlib.Path("/proc/self/mountinfo").read_text().splitlines():
    fields = line.split()
    if len(fields) < 10 or fields[4] not in {str(root / d) for d in ("Z", "X", "Y")}:
        continue
    sep = fields.index("-")
    mounts[fields[4]] = fields[sep + 1]
assert len(mounts) == 3 and all(v == "tmpfs" for v in mounts.values()), mounts

checks = {}
for drive, name in zip(("Z", "X", "Y"), ("nvdata", "protect1", "protect2")):
    actual = digest_tree(root / drive / "md")
    assert actual == expected[name], (drive, len(actual), len(expected[name]))
    checks[drive] = {"source_files": len(expected[name]), "copied_matches": True}

# Negative checks: no mount or register without explicit acknowledgement/valid source.
bad = subprocess.run([sys.executable, loader, *sources, "--root", str(root / "bad"), "--provider", provider,
                      "--register"], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
assert bad.returncode == 2 and "confirm-modem-start" in bad.stderr, (bad.returncode, bad.stderr)
link_src = pathlib.Path(config["symlink_source"])
bad2 = subprocess.run([sys.executable, loader, str(link_src), sources[1], sources[2], "--root", str(root / "bad2"),
                       "--provider", provider, "--register", "--confirm-modem-start"], text=True,
                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
assert bad2.returncode == 2 and "symlink" in bad2.stderr, (bad2.returncode, bad2.stderr)
assert not (root / "bad").exists() and not (root / "bad2").exists()
print("negative_checks=symlink-refused,confirm-required")
print("mounts=" + json.dumps({pathlib.Path(k).name: v for k, v in sorted(mounts.items())}, sort_keys=True))
print("checks=" + json.dumps(checks, sort_keys=True))
"""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup-dir", required=True, help="directory with nvdata.img, protect1.img, protect2.img and SHA256SUMS")
    parser.add_argument("--workdir", help="temporary work directory (default: mktemp below /tmp)")
    parser.add_argument("--loader", default=str(DEFAULT_LOADER))
    parser.add_argument("--sandbox", choices=("bwrap", "docker"), default="bwrap",
                        help="mount-namespace provider for the tmpfs test (bwrap or privileged Docker on this PC)")
    parser.add_argument("--docker-image", default="python:3.12-alpine")
    parser.add_argument("--inside", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.inside:
        return subprocess.run([sys.executable, "-c", C_MAIN, args.inside], check=False).returncode

    backup_dir = Path(args.backup_dir)
    work = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="md1-fs-test-", dir="/tmp/opencode"))
    work.mkdir(parents=True, exist_ok=True)
    copies = work / "backup-copies"
    md_dirs = work / "md-sources"
    for directory in (copies, md_dirs):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir()

    sums = {}
    for line in (backup_dir / "SHA256SUMS").read_text().splitlines():
        fields = line.split()
        if len(fields) == 2:
            sums[fields[1]] = fields[0]
    before = {}
    for name in ("nvdata", "protect1", "protect2"):
        source = backup_dir / f"{name}.img"
        expected = sums.get(f"{name}.img")
        if not expected:
            raise SystemExit(f"missing SHA256SUMS entry for {name}.img")
        actual = sha256(source)
        if actual != expected:
            raise SystemExit(f"backup copy checksum mismatch: {name}")
        before[name] = actual
        copy = copies / f"{name}.img"
        shutil.copyfile(source, copy)
        if sha256(copy) != expected:
            raise SystemExit(f"copied backup checksum mismatch: {name}")
        dest = md_dirs / name
        dest.mkdir()
        result = subprocess.run(["debugfs", "-R", f"rdump /md {dest}", str(copy)], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if result.returncode != 0 or not (dest / "md").is_dir():
            raise SystemExit(f"debugfs extract failed for {name}: {result.stderr}")

    for name in NAMES:
        if sha256(backup_dir / f"{name}.img") != before[name]:
            raise SystemExit(f"original backup changed during test: {name}")

    shim = work / "fake-provider.so"
    subprocess.run(["gcc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror",
                    "-U_FORTIFY_SOURCE", "-D_FORTIFY_SOURCE=0", "-fno-stack-protector",
                    "-o", str(shim), str(FIXTURE), "-ldl"], check=True)
    fake_provider = work / "fake-provider-device"
    fake_provider.write_bytes(b"")
    log = work / "fake-provider.log"
    if log.exists():
        log.unlink()
    symlink_source = work / "symlink-source"
    if symlink_source.exists() or symlink_source.is_symlink():
        shutil.rmtree(symlink_source)
    symlink_source.mkdir(parents=True)
    (symlink_source / "md").mkdir()
    (symlink_source / "md" / "link").symlink_to("target")
    root = work / "md1-fs"
    if root.exists():
        shutil.rmtree(root)
    config_path = work / "config.json"
    config_path.write_text(json.dumps({
        "root": str(root), "loader": str(Path(args.loader).resolve()),
        "sources": {d: str(md_dirs / n) for d, n in zip(("Z", "X", "Y"), NAMES)},
        "provider": str(fake_provider), "log": str(log), "shim": str(shim),
        "symlink_source": str(symlink_source),
    }))
    script_args = ["--backup-dir", str(backup_dir), "--loader", str(args.loader),
                   "--inside", str(config_path)]
    if args.sandbox == "bwrap":
        command = [
            "bwrap", "--unshare-user", "--uid", "0", "--gid", "0", "--unshare-pid",
            "--proc", "/proc", "--dev-bind", "/", "/", "--chdir", str(work),
            sys.executable, str(Path(__file__).resolve()), *script_args,
        ]
    else:
        repo_root = str(Path(__file__).resolve().parents[3])
        command = [
            "docker", "run", "--rm", "--privileged", "--workdir", str(work),
            "-v", f"{repo_root}:{repo_root}:ro",
            "-v", f"{work}:{work}:rw",
            "-v", f"{md_dirs}:{md_dirs}:ro",
            args.docker_image, "python3", str(Path(__file__).resolve()), *script_args,
        ]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, file=sys.stderr, end="")
    if result.returncode != 0:
        return result.returncode
    provider_log = log.read_text().splitlines() if log.exists() else []
    if len(provider_log) != 1 or "accepted=yes" not in provider_log[0]:
        print("error: unexpected provider double log", file=sys.stderr)
        return 1
    line = provider_log[0]
    # Keep the summary path-independent while preserving the evidence fields.
    safe = line.replace(str(work), "<test>")
    print("provider_double=" + safe)
    print("original_backups_unchanged=yes")
    print("hardware_write=none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
