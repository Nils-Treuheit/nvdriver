# GTX 1080 Ti desktop acceleration

Target only PCI `0000:05:00.0` (`10de:1b06`). Keep nvdriver in control of GP102 for both rendering and all three DisplayPort outputs. Preserve CUDA 12.6 and 12.8. The reported Xorg modesetting session displays a desktop, but EGL initialization for glamor failed and GL uses llvmpipe. Treat server acceleration and client rendering as separate acceptance checks.

## 1. Preserve the working session

Save the boot entry, matching modules and libraries, Xorg configuration, logs and output layout. Retain a working console recovery route. Stage changes in a separate boot entry and private library prefix. The 7280×1440 desktop uses 3440×1440 at +1920+0 and 1920×1080 at +0+360 and +5360+360, all near 60 Hz. Record any changes. Verify the baseline with the existing CUDA workloads for each toolkit and retain their expected outputs.

## 2. Locate the first failure

Map the card and render nodes to the GP102 PCI address through sysfs. Use a private session with only GP102 DRM nodes visible. Abort before enumeration if any unrelated GPU node is accessible. In that X session, collect Xorg's first EGL error, provider selection and loaded libraries. Compare these with the following client observations.

- Use `xrandr --verbose` to confirm all three outputs and the active layout.
- Use `xdpyinfo -queryExtensions` to check DRI3 and Present advertisement.
- Use `LIBGL_DEBUG=verbose glxinfo -B` and `EGL_LOG_LEVEL=debug eglinfo` to identify the X11 and GBM renderers. Check which device each opens.

Trace the failing process's device opens and ioctls if logs are ambiguous. Distinguish access failures, missing libraries, unsupported driver interfaces and buffer import failures. Proceed when the first failed operation and its caller are identified.

## 3. Establish native rendering before changing Xorg

In `kernel-open/nvidia-drm/nvidia_rs_drm.c`, the driver advertises GEM, render nodes and timeline sync objects. It registers PRIME hooks and NVIDIA-specific memory and fence ioctls. These interfaces alone do not establish Mesa command submission compatibility.

Compare the installed GBM/EGL provider's allocation, GPU address mapping, channel creation, submission and fence requirements with nvdriver. If a compatible provider exists, correct its selection in the isolated session. If Mesa requires absent Nouveau ioctls, document the missing operations. Avoid forcing a driver name. Implement the missing backend against nvdriver's actual memory and submission interfaces, adding kernel support where necessary. Keep CUDA allocations and channel ownership isolated.

Require a hardware EGL context on GP102 and a real textured draw with correct readback and completed GPU fences. Reject software fallback. If this fails, keep the current desktop and resolve the backend first.

## 4. Connect rendering to display

Start with a mutually supported linear XRGB8888 buffer. Verify DMA-BUF export and import on GP102, pitch, offsets, modifier negotiation and producer completion before scanout. Verify release before buffer reuse. Enable glamor in a separate modesetting session. Trace a real DRI3 client through Present and check both windowed composition and fullscreen updates. Expand from one output to the saved three-output layout.

Require successful glamor initialization, direct hardware GLX and EGL on GP102, correct visible frames and continuous presentation across all displays. Direct rendering alone can still use llvmpipe.

## 5. Measure responsiveness

Compare at least 60 seconds of window motion, resizing, cursor movement and fullscreen playback against the baseline. Record presentation timestamps separately from scanout refresh rates. At 60 Hz, target a 16.7 ms median frame interval and a 33.4 ms 99th percentile or better. Check for tearing, flicker, duplicate frames and stuck input locally. Keep RustDesk out of the acceptance run.

## 6. Promote or roll back

Run each CUDA workload separately while moving accelerated windows across all three displays. Compare results with baseline. Repeat after logout and reboot. Require preserved modes, correct CUDA results and no corruption, hangs, GPU faults or fence timeouts.

On failure, retain logs and the failing build. Stop the experimental session, restore the saved configuration and boot the matching baseline stack. Recheck all three outputs and both CUDA workloads before another attempt. Promote only after all checks pass.
