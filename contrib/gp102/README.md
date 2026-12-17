# GTX 1080 Ti (GP102) adaptation — work in progress

This is an early, source-and-documentation snapshot of the GP102 setup that is
currently running on the maintainer's workstation. It is published for
[nvdriver/nvdriver#1253](https://github.com/nvdriver/nvdriver/issues/1253) so
other Pascal owners can inspect the working environment while the core
DisplayPort changes are still being separated into reviewable patches.

It is **not** a finished upstreamable driver implementation. Read
[STATUS.md](STATUS.md) before using any of it.

## Contents

`workspace/` preserves the relative paths used by the running setup, so the
scripts can be used from a checkout without rewriting their internal paths.

- `workspace/gp102-stack/` — the `gp102` command dispatcher, isolated bwrap
  launcher, CUDA/PyTorch test sources, stress driver, build helpers and usage
  documentation.
- `workspace/outputs/gp102`, `workspace/outputs/nvidia-smi-1080ti`,
  `workspace/outputs/envitop-1080ti` — the small wrappers behind the installed
  `gp102` command and the filtered SMI/envitop views.
- `workspace/outputs/gp102-monitor/` — SMI report adapter, isolated NVML
  launcher and GP102 board sensor helper source.
- `workspace/outputs/boot-gp102-hwmon/` — the staged boot package that exactly
  matches the modules currently installed under `/opt/nvdriver-1080ti/boot`.
  The compiled `.ko` files are intentionally **not** included in this source
  fork; `modules.sha256` records their exact hashes.
- `workspace/handoff.c` — kernel-side fragment adding the `gp102_boot_handoff`
  module parameter and firmware framebuffer handoff before CUDA first open.
- `workspace/work/` — source fragments and patches: the installed sensor
  snapshot, newer activity-reporting sensor source, hwmon adapter prototype,
  GPIO/I2C prototype, BAR1 design note and the envitop patches/fragment.
- `workspace/outputs/GP102.md`, `GP102-ACCELERATION.md`, `display-findings.md`,
  `base-audit.md`, `super-audit.md` — operating notes, validation scope and the
  display/debug evidence tied to this machine.

## Validated environment

- GPU: GTX 1080 Ti, PCI `0000:05:00.0`, `10de:1b06`, subsystem `1458:374c`
  (GP102).
- Kernel: `6.8.0-149-generic`.
- Reported driver version: `580.178.04`; nvdriver module name `nvidia_rs`.
- Display: three DisplayPort connectors registered, three monitors driven at
  60 Hz with an AMD card kept as recovery output.
- Compute: CUDA 12.8 native probe and CUDA 12.6 unified PyTorch/Transformers
  stack validated on the isolated GPU.
- Boot service: `nvdriver-1080ti.service`, started from
  `/opt/nvdriver-1080ti/boot`.

## Exact installed modules

The boot package in this directory matches the live installation byte for byte:

| Module | SHA-256 |
| --- | --- |
| `nvidia_rs.ko` | `845572495ce9e082f768a7d2065052222c3bf914fcb4d5355801e475d49c2193` |
| `nvidia_rs_modeset.ko` | `101490d46500dc1309e2d9d01292f1368227ba4bff133366fdacbad7bd19e939` |
| `nvidia_rs_drm.ko` | `1fc4b60d014a0ce6c9f79599e7794b1faf18bb476e9bb10132b29e4cc5874aef` |

The installed board sensor module is a different build from the newer source in
`workspace/outputs/gp102-monitor/sensors/`:

| Artifact | SHA-256 |
| --- | --- |
| Installed `/opt/nvdriver-1080ti/sensors/gp102_sensors.ko` | `b7cf24c5a58adfbda845fede36f1401bf760fa851e231505f3fc6cab112544d8` |
| Matching source snapshot | `workspace/work/policy/gp102_sensors.c` |
| Newer activity-reporting source | `workspace/outputs/gp102-monitor/sensors/gp102_sensors.c` |

This distinction matters: `gp102 smi --stats` may show unavailable fields when
the older installed sensor is loaded, even though the newer source can report
them.

## Using the checkout

The wrappers still expect nvdriver's installed `/opt/nvdriver-1080ti` layout,
the local CUDA toolkits and the pinned Python environments. No virtualenvs,
CUDA toolkit payloads, model caches, compiled binaries or logs are published
here.

```sh
cd contrib/gp102/workspace
ln -s "$PWD/outputs/gp102" ~/.local/bin/gp102
gp102 verify-connected
```

To rebuild the native tests, follow `workspace/gp102-stack/README.md` and use
`tools/toolkit.py`, `tools/build.sh` and `tools/build-load.sh` with the local
toolkits. Do not install these scripts over a running desktop: keep the AMD
recovery output, use `gp102 verify-connected`, and follow the staged boot
procedure in `workspace/outputs/GP102.md`.

## Provenance and scope

This is a curated copy of the RTX/GP102 working tree, not a wholesale import of
the experiment directory. Historical boot packages, venvs, toolkit downloads,
generated binaries and runtime logs were deliberately left out. The source
fragments under `workspace/work/` are included as evidence and starting points,
not as validated upstream-ready changes to the core driver.
