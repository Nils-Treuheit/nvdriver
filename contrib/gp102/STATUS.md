# GP102 fork status — 2026-12-17

This fork is intentionally being released before the work is finished. It is a
handoff for [nvdriver/nvdriver#1253](https://github.com/nvdriver/nvdriver/issues/1253),
not a claim that GP102 DisplayPort support is upstream-ready.

## Working on the maintainer's machine

- Three DisplayPort monitors are driven from the GTX 1080 Ti at 60 Hz.
- The desktop survives a reboot with `nvdriver-1080ti.service` enabled and the
  AMD card available as a fallback output.
- CUDA 12.8 native initialization and CUDA 12.6 PyTorch/Transformers workloads
  pass in the isolated GP102 namespace.
- The staged boot package in `workspace/outputs/boot-gp102-hwmon/` matches the
  modules currently loaded under `/opt/nvdriver-1080ti/boot`, including the
  `gp102_boot_handoff` parameter.

## Validated but incomplete

- `gp102 smi` filters unverified clocks, fan, power and utilization fields and
  adds connector/DRM and board sensor information. `gp102 smi --raw` still
  exposes the underlying R580 report.
- The installed board sensor module corresponds to
  `workspace/work/policy/gp102_sensors.c`. The newer source under
  `workspace/outputs/gp102-monitor/sensors/` adds sampled FB/LTC activity data,
  but its compiled module is not the one installed in `/opt`.
- Desktop output is visible and stable in the tested layout; hardware EGL/GLX
  acceleration is still unresolved. `workspace/outputs/GP102-ACCELERATION.md`
  records the acceptance plan and the current llvmpipe limitation.
- `workspace/handoff.c` is a kernel source fragment, not yet a complete
  upstream patch against this tree.

## Not yet published here

- The full, separated source patch for native DP AUX reads, link training and
  the GP102 display supervisor path. The working build exists on the
  maintainer's machine, but this fork currently publishes the surrounding
  tooling, evidence and boot handoff fragment rather than a reviewable core
  driver diff.
- Validation on GP106 or any other Pascal board. The requester's native AUX and
  link-training questions in #1253 remain open.
- Compiled `.ko` modules, Python virtualenvs, CUDA toolkit payloads, model
  caches and runtime logs. Use the checksums in `README.md` to identify the
  exact installed build.

## What is useful right now

The `workspace/outputs/display-findings.md`, `base-audit.md` and
`super-audit.md` notes document the observed Base UPDATE fault, supervisor
polling order and comparison against Nouveau's GP102 path. The diagnostic C
sources under `workspace/outputs/` and `workspace/work/` can be built to
reproduce connector, raster and inference checks. The `gp102-stack` scripts
show how compute and display were kept on the same card without touching the
system driver.

Use this fork as a map of the working setup and as a basis for extracting the
remaining driver changes, not as a drop-in solution for other GPUs.
