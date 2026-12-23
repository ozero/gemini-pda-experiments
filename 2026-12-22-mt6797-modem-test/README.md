# Experiment: MT6797 modem test image and X25 runbook

## Record

| Field | Value |
| --- | --- |
| ID | `2026-12-22-mt6797-modem-test` |
| Status | `planned` — image built and host-tested; nothing flashed or booted on the Gemini |
| Subsystem | MT6797 MD1 modem bring-up, test image, calibration registration |
| Device variant | Gemini 4G (X25) |
| Date(s) | 2026-12-22 |
| Investigator(s) | Repository maintainer with agent assistance |
| Tracking issue | none |

## Question

Can a boot image from the `mt6797-a53-modem` profile and a RAM-only loader for copies of the
`nvdata`, `protect1` and `protect2` `md/` files be prepared and verified on this PC, with a
safe repeatable runbook for `boot2`, before any write to a Gemini?

## Provenance and environment

- Source: Linux `7.3.8` from the pinned archive, `sha256` `92e118f3...e22eec`.
- Profile: `mt6797-a53-modem`; kernel release `7.3.8-gemini-a53-modem`.
- Config inputs `sha256`: `190dc218...62620`; patchset `sha256`: `6852a50e...4e833d`.
- Package: `$HOME/artifacts/gemini-pda/linux-7.3.8-gemini-dc9e3e89...` (built outside Git).
- Compiler: `aarch64-linux-gnu-gcc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0`.
- Kernel `Image.gz`: 7,697,526 bytes, `sha256` `f2cf168d...65b7`.
- Gemini DTB (`dtbs/mediatek/mt6797-gemini-pda-station-m4u.dtb`): 57,749 bytes,
  `sha256` `da75da6f...b647`; contains the vendor LK handoff nodes required by
  `platform_fdt_scp()` and ATF/reserved-memory lookup (`mediatek,scp` disabled, ATF and cache
  dump reserved-memory, `reserve-memory-scp_share`, CPU `clock-frequency` on all 10 CPU nodes).
  The base `mt6797-gemini-pda.dtb` (34,699 bytes, `sha256` `aa49a29f...c187`) lacks these nodes
  and is not usable; the earlier v1 composition (`boot2-padded.img` `7996a7a1...7af4`) must not
  be used.
- Test ramdisk: 1,747,596 bytes, `sha256` `47f9125e...ff33`.
- Unpadded test `boot.img`: 9,506,816 bytes, `sha256` `598f4c9c...171a4`.
- `boot2-padded.img`: 16,777,216 bytes, `sha256` `8f0aac16...3ccf`; LK validation passed.
- Unpack hashes: kernel, DTB and ramdisk all equal the build outputs. Full values are in
  [`results/build-and-unpack.txt`](results/build-and-unpack.txt).

## Safety assessment

This preparation phase is read-only with respect to the device: no image was flashed, nothing
was rebooted and no partition was mounted or written. The loader was tested only against
private copies of backup images on this PC, using `debugfs` to extract copies and temporary
Bubblewrap/Docker mount namespaces for tmpfs; see
[`results/loader-test.txt`](results/loader-test.txt).

On the device, the runbook:

- targets only the non-primary `boot2` slot and reserves `boot`, `boot3`, `recovery`, `lk`,
  `preloader`, `nvram`, `nvdata`, `protect1`, `protect2`, GPT and userdata;
- requires a verified 16 MiB pre-flash backup of `boot2`;
- sets the eMMC and all partitions read-only before the card system starts;
- loads only backup copies of `md/` files into separate size-limited tmpfs roots and registers
  them through `/dev/mt6797-md1-fs-provider`; it never mounts or writes the real `nvdata`,
  `protect1` or `protect2` partitions;
- treats registration as a one-attempt cold modem start: a failure latches until reboot, and
  the fallback is a clean power-off and Gemian in `boot`, which the procedure never writes.

The device is 4G (X25) hardware. Keep the charger connected for flashing, never interrupt a
write, and stop on any stop condition below.

## Associated code

- [`scripts/compose-modem-test.py`](scripts/compose-modem-test.py): builds the test initramfs
  (pinned Alpine minirootfs busybox/musl, generated keymap, selected package modules, release
  handover init) and composes `boot.img` and `boot2-padded.img` with the repository LK builder.
- [`scripts/verify-modem-image.py`](scripts/verify-modem-image.py): unpacks the image again and
  compares the embedded gzip kernel, appended DTB and ramdisk byte-for-byte with build outputs.
- [`scripts/test-md1-fs-register.py`](scripts/test-md1-fs-register.py) and
  [`fixtures/fake-provider.c`](fixtures/fake-provider.c): hardware-free host test using private
  backup copies, real size-limited tmpfs roots, and an `LD_PRELOAD` ioctl double.
- The device-side loader is
  [`image/tools/md1-fs-register.py`](https://github.com/ixoo/gemini-pda-arch/blob/main/image/tools/md1-fs-register.py)
  in `gemini-pda-arch` (local copy in this workspace:
  `gemini-pda-arch/image/tools/md1-fs-register.py`).

## Verified on this PC (2026-12-22)

1. Built profile `mt6797-a53-modem` with `BUILD_MODULES=1`; package validated and recorded.
2. Recomposed the image from that package using `mt6797-gemini-pda-station-m4u.dtb` and ran the
   LK analyzer (`--validate-lk`) plus the independent unpack/hash verifier. All passed; the
   rebuilt files are byte-identical to the recorded artifacts. See
   [`results/build-and-unpack.txt`](results/build-and-unpack.txt).
3. Ran `test-md1-fs-register.py` against copies of the three private calibration backups in a
   container mount namespace: 1,097 + 3 + 2 `md/` files copied into three distinct size-limited
   tmpfs roots (32 MiB/4096, 8 MiB/1024, 8 MiB/1024), all copied hashes matched, the fake
   provider accepted `MT6797_MD1_FS_REGISTER_RAM_ROOTS`, symlink input and missing confirmation
   were refused, and original backup files were unchanged. No real partition was mounted or
   written; see [`results/loader-test.txt`](results/loader-test.txt).
4. Built the JIS + USB-DATA auto-shell image variant, checked that the default options still
   reproduce the original image byte-for-byte, and verified the variant's embedded kernel, DTB
   and ramdisk hashes plus the ramdisk `/etc/inittab`, `/etc/gemini-jp.bkeymap`, `/init` and
   `/bin/usb-net-shell` contents; see [`results/usb-shell-jp-image.txt`](results/usb-shell-jp-image.txt).

## JIS + USB-DATA auto shell image variant

The original image above is unchanged. A separate private artifact adds automatic USB-DATA
remote access and the **JIS keyboard layout** (the US layout in the original image does not match
this Gemini's JIS keycaps):

- Directory: `$HOME/artifacts/gemini-pda/modem-test-7.3.8-gemini-a53-modem-usb-shell-jp/`
- `boot.img`: 9,711,616 bytes, `sha256`
  `48a16769bb3976fb6206452420b74ce22ff00ef1c422ea297f173a61f9a2cd50`
- `boot2-padded.img`: 16,777,216 bytes, `sha256`
  `a3dadbd3184fc9a693c632c97748491f59f031711b80a06eccc49c32a96883e3`
- Ramdisk: 1,951,832 bytes, `sha256`
  `6381d53f656463a56fa7b2a47ac9d477541151e436a9bea58a56e867ea79a1df`
- Console keymap: `/etc/gemini-jp.bkeymap` (2,311 bytes, `sha256`
  `001a714f4681f71186d0ed99260a530b2984d2b5a4749e923ffd1fc2261bd1c1`), generated from
  Gemian xkeyboard-config `planet_vndr/gemini(jp)` Group2 (JIS English group with the Gemini Fn
  layer) via `ckbcomp` and `loadkeys -u -b`; source text and pinned hash are in
  `scripts/gemini-jp.bkeymap.hex`.

On a normal start with no card, `/etc/inittab` respawns `/bin/usb-net-shell`. It waits for
`usb0`, runs `ip link set usb0 up` and `ip address replace 10.15.19.82/24 dev usb0`, then starts
the static aarch64 daemon `/bin/usb-shelld 10.15.19.82 2323`. From a host whose interface facing
the Gemini RNDIS gadget has `10.15.19.1/24`:

```sh
nc 10.15.19.82 2323
```

Rebuild the variant with `--layout jp --usb-shell`; the default options reproduce the original
image above. The daemon has no authentication and binds only to the USB gadget address; use it
only on the direct USB-DATA cable. No calibration, IMEI or firmware copy is included in the
image. The variant has not been flashed yet.

## Runbook (owner executes later; nothing below has been run)

### 0. Preconditions

- The Gemini 4G (X25) runs the known-good Arch station or Gemian from the microSD card; `boot`
  still holds Gemian as an independent recovery path.
- UART is connected to `ttyS0` at 921600 8N1 and logging is open.
- The test image and script are copied to the card from this PC:
  - `boot2-padded.img` (`sha256` `8f0aac16400907ae163838f6e90547675ffa4b651740b44bea3a436aa0ad3ccf`, 16,777,216 bytes);
  - `md1-fs-register.py` (from `gemini-pda-arch/image/tools/md1-fs-register.py`);
  - extracted backup copies under `/root/md1-copies/{nvdata,protect1,protect2}/md`.
- Make the `md/` copies on the PC from private backup **copies** with `debugfs` only (never
  mount a real partition or the backup image; do not put copies in any repository):

```sh
for n in nvdata protect1 protect2; do
  mkdir -p /media/card/root/md1-copies/$n
  debugfs -R "rdump /md /media/card/root/md1-copies/$n" /path/to/copy/$n.img
done
```

### 1. Resolve target slot and back up `boot2`

Run in a root shell on the known-good Gemini (or prefix with `sudo` in Gemian). This resolves
the GPT name, rejects ambiguity or the wrong size, and reads one exact 16 MiB copy:

```sh
dev=
for uevent in /sys/class/block/mmcblk0p*/uevent; do
  grep -qx PARTNAME=boot2 "$uevent" || continue
  [ -z "$dev" ] || { echo "more than one boot2" >&2; exit 1; }
  dev=/dev/$(basename "$(dirname "$uevent")")
done
[ -n "$dev" ] && [ "$(blockdev --getsize64 "$dev")" -eq 16777216 ] || {
  echo "boot2 missing or not 16 MiB" >&2; exit 1; }
dd if="$dev" of=/root/boot2-before.img bs=1M count=16 iflag=fullblock status=none
sha256sum "$dev" /root/boot2-before.img
```

Copy `boot2-before.img` off the device to encrypted offline storage and record its SHA-256 as
`<PREFLASH_SHA256>`. Both hashes above must match. Alternatively the standard
`gemini-pda-mainline` tool `./scripts/backup-device-mmc --target gemini@GEMIAN_HOST --all
--confirm-read --sudo-password-stdin --output artifacts/device-partitions/modem-preflash`
records the same slot in `MANIFEST.tsv` (status `ok`); keep that private backup offline.

### 2. Flash only `boot2`

From the running known-good station root, with `boot2-padded.img` at a known path (for example
`/root/boot2-padded.img`) and the charger connected:

```sh
sha256sum /root/boot2-padded.img
# must print 8f0aac16400907ae163838f6e90547675ffa4b651740b44bea3a436aa0ad3ccf
/usr/lib/gemini/flash-boot /root/boot2-padded.img \
  8f0aac16400907ae163838f6e90547675ffa4b651740b44bea3a436aa0ad3ccf boot2
```

Expected: `flash-boot: verified, predecessor=<PREFLASH_SHA256>` and
`result=written-synced-readback-verified`. Then `poweroff` and remove the charger. Do not flash
`boot`, `boot3` or any other partition.

### 3. First boot: modem kernel with modem off

Hold the side key from power-on until the logo, let go of Esc/power if used, and keep the side
key held through the logo so LK selects `boot2` in normal mode. UART expected:

- LK handoff: `platform_fdt_scp() status=okay` and `[LK]jump to K64 0x40200000`.
- `Linux version 7.3.8-gemini-a53-modem (gemini-pda@devvm) ... #1 SMP PREEMPT 2026-12-06 00:00:00 UTC`
- `Kernel command line: console=ttyS0,921600n8 console=tty1 ... rdinit=/init ...`
- After init, the on-screen shell shows `root=tmpfs-1g`, `release=7.3.8-gemini-a53-modem`,
  `emmc=read-only`, `card=none` (or the card handover if inserted) and `gemini# `.
  `charge-guard=MISSING` is expected because this image embeds the raw station-m4u DTB without
  `station-dt.sh`; keep the test short and stop on any heat or power anomaly.
- Modem-off evidence: `dmesg | grep -E 'MD1|CCCI'` must show **no** `MD1 runtime policy=`, no
  `MD1 completed CCCI HS2`, no `MD1 post-vector oracle GO`, no `MD1 WDT irq:` and no
  `MT6797_CCCI_TERMINAL_FAILURE`. `cat /run/station/status` and normal desktop, Wi-Fi,
  keyboard, touch, display and charging must work as before.

### 4. Load copies into tmpfs and register (one try per boot)

From the known-good console shell (tty1 or UART `ttyS0`), first dry-run then start once:

```sh
python3 /root/md1-fs-register.py \
  /root/md1-copies/nvdata /root/md1-copies/protect1 /root/md1-copies/protect2
python3 /root/md1-fs-register.py \
  /root/md1-copies/nvdata /root/md1-copies/protect1 /root/md1-copies/protect2 \
  --register --confirm-modem-start
```

Expected script output: `source=Z files=1097 ...`, `source=X files=3 ...`,
`source=Y files=2 ...`; `root=Z ... type=tmpfs size_max=33554432 inodes_max=4096 ... copied=verified`
and the matching X/Y lines; `registered=Z,X,Y provider=/dev/mt6797-md1-fs-provider`;
`modem_start=triggered-one-try-per-boot`. The script never opens any `/dev/mmcblk0*` partition.

Expected UART/dmesg after registration:

- `MD1 CCIF busy ...` / `AP CLDMA reset snapshot:` / `MD1 power-on requested:` /
  `MD1 cold shared-memory initialization:`
- `MD1 post-vector oracle GO:` and/or
  `MD1 boot candidate observed post-vector activity; no IRQ, CLDMA queues or CCCI transport is installed`
- `MD1 runtime policy=12 source=lk_override; configured policy, not hardware capability` (or
  `source=board_config` when LK supplied the policy)
- `MD1 completed CCCI HS2`
- `leased AP CLDMA pre-ring snapshot:` and `owns seven CLDMA queues; waiting for CCCI HS1 v2`
- `MD1 accepted CCCI HS1 v2; runtime reply queued`

### 5. Stop conditions

Power off and return to Gemian in `boot` (no side key) on the first of:

- `MT6797_CCCI_TERMINAL_FAILURE`, `MD1 boot candidate failed`, `MD1 boot candidate preflight failed`,
  `MD1 post-vector oracle NO-GO`, `MD1 WDT irq:`, `MD1 candidate was previously attempted; reset/reboot required`,
  `validated MD1 firmware load failed`, or any `md1`/`ccci` error/refusal;
- no post-registration MD1 line within 60 s, a hang, repeated watchdog resets, or UART loss;
- unexpected heat, battery swelling, charging anomaly, or other unexpected power behavior
  (`charge-guard=MISSING` is expected with this raw-DTB image, so keep the test short and stop
  at any heat or power anomaly);
- repeated filesystem errors, Oops, BUG, WARNING, panic, or any change in recovery behavior;
- a failed or partial `boot2` write/readback.

Never use an SP Flash Tool multi-partition scatter selection for this image; use only the
`flash-boot` command above for `boot2`. Do not retry a failed registration in the same boot. A SoC hang needs the owner's long power
press (about 10 s). Preserve sanitized dmesg/status only; never copy calibration, IMEI, firmware
or partition images into the repository.

### 6. Rollback

Because only `boot2` was written, booting without the side key starts Gemian in `boot` and is
the immediate fallback. To restore `boot2` byte-for-byte, from a root shell in known-good
Gemian:

```sh
dev=
for uevent in /sys/class/block/mmcblk0p*/uevent; do
  grep -qx PARTNAME=boot2 "$uevent" || continue
  [ -z "$dev" ] || { echo "more than one boot2" >&2; exit 1; }
  dev=/dev/$(basename "$(dirname "$uevent")")
done
[ -n "$dev" ] && [ "$(blockdev --getsize64 "$dev")" -eq 16777216 ] || exit 1
sha256sum /path/to/boot2-before.img
# must equal <PREFLASH_SHA256>
dd if=/path/to/boot2-before.img of="$dev" bs=1M conv=fsync status=none
sync
sha256sum "$dev"
# must equal <PREFLASH_SHA256>
```

Alternatively, from a working station root:

```sh
/usr/lib/gemini/flash-boot /path/to/boot2-before.img <PREFLASH_SHA256> boot2
```

## Analysis and conclusion

The image is composed from the requested profile, is within the 16 MiB LK/partition limit, and
its embedded kernel, DTB and ramdisk match build outputs on an independent unpack. The loader
was exercised with copies of all three backup `md/` trees on this PC and never touched a real
partition. Nothing has run on the Gemini yet; hardware behavior remains untested and the
runbook must stop on the conditions above.
