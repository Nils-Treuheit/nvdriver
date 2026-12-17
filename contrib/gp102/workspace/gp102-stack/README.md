# GTX 1080 Ti commands and driver startup

Run these commands as your normal user. Only service administration requires sudo.
The 1080 Ti is PCI device `0000:05:00.0`. Inside the isolated launcher it is `cuda:0`.

## Command reference

| Command | Purpose |
| --- | --- |
| `gp102 verify-connected` | Check PCI identity, driver binding, link speed and width before using CUDA |
| `gp102 smi` | Show the isolated GTX telemetry table |
| `gp102 smi --raw` | Show the original R580 report, including the driver API version |
| `gp102 envitop` | Monitor the 1080 Ti alone |
| `gp102 envitop --check` | Print one GTX collector sample |
| `~/envitop/envitop.sh` | Monitor both cards in the Python UI |
| `gp102 python` | Start interactive Python |
| `gp102 python train.py` | Run your script in the unified environment |
| `gp102 trace` | Trace the native CUDA test for initialization diagnostics |
| `gp102 legacy native` | Use the previous CUDA 12.8 native test |
| `gp102 legacy practical` | Use the previous PyTorch test environment |

## Sustained GP102 verification

In one terminal run `watch -n 1 gp102 smi`. In another run the following.

```bash
set -o pipefail
gp102 stress --seconds 30 --parallel 2 2>&1 | tee "gp102-stress-$(date +%Y%m%d-%H%M%S).log"
```

The default run has eight timed phases, totaling at least four minutes plus setup and warmups.
Each phase runs on the isolated 1080 Ti. No sudo or model server is needed.

- Native 12.8 and 12.6 each run the original classifier, then repeated cuBLAS SGEMM and cuDNN convolutions on separate CUDA streams.
- PyTorch 2.7.1+cu126 repeats convolution training and FFTs, attention gradients and NF4 LoRA forward/backward passes with larger batches.
- Transformers repeats batched red-image generation with one cached LFM3-VL-2B model. Every answer must be correct.
- Each Python phase runs its original correctness checks before timing. The cu128 PyTorch wheel here lacks Pascal kernels.

Use `--stack 128` for native 12.8 only or `--stack 126` for native 12.6 and the Python suite.
Set `--seconds` from 5 to 600 per phase and `--parallel` from 1 to 4.
Parallelism sets native stream count and Python batch multiplier. GPU scheduling determines overlap.
Loading one model avoids allocating a model per lane. Large batches may exhaust available VRAM.

Press Ctrl+C to stop. The supervisor stops on errors, timeout, unreadable temperature or a sampled temperature of 83°C or higher.
These software checks cannot protect against a hung kernel. Save desktop work first.
Watch memory, temperature and fan readings. Unavailable utilization, power, state and clock readings can stay unavailable throughout.
A passing workload confirms checked computations, not sensor accuracy.

Rebuild the native stress binaries with `tools/build-load.sh` from this checkout after installing both local toolkits and wheel environments.

## Manual load after boot with the displays disconnected

Use this procedure only when you want to start the installed driver after login.
If `gp102 verify-connected` says `Driver: nvidia_rs`, the driver is already loaded.
Do not restart the service or unload a module underneath the desktop.

1. To prepare a manual boot, disable automatic startup without stopping the running driver.

   ```bash
   sudo systemctl disable nvdriver-1080ti.service
   ```

2. Save your work. Connect the main monitor to AMD and disconnect all GTX display cables.
   Boot into the AMD desktop. Keep the AMD screen active throughout the load.
3. Run this check.

   ```bash
   gp102 verify-connected
   ```

   Continue only with `FOUND`, `Driver: unbound` and `LINK UP`.
   Stop if the guard reports incomplete startup, the GPU is absent, or another driver owns it.
   Preserve any `insertion-pending` file for diagnosis.
4. Start the installed service once. This uses the modules under `/opt/nvdriver-1080ti/boot`.
   The service checks CUDA twice on the core, after modeset, and again after DRM.

   ```bash
   if sudo systemctl start nvdriver-1080ti.service; then
       echo "Service started. Check the connector and completion lines below."
   else
       echo "STOP. Leave the GTX cables disconnected."
   fi
   sudo journalctl -b -u nvdriver-1080ti.service --no-pager -n 20
   ```

5. Wait for `Registered 3 DisplayPort connectors`, three disconnected ports and
   `Driver startup completed. Check visible output after login.` from this attempt.
   On failure, leave AMD connected and save the journal. Do not retry on the same boot.
6. Connect one Full HD monitor. Check for moving content before adding the second.
   Move the ultrawide from AMD to the GTX last. Once stable, run `gp102 verify`.
7. To restore automatic startup for future boots, run

   ```bash
   sudo systemctl enable nvdriver-1080ti.service
   ```

The service saves logs under `/var/log/nvdriver-1080ti-boot.*.log`.
The earlier `start-1080ti-gp102-display-test.sh` uses a separate build manifest.
It can reject rebuilt modules. Use the installed service for this procedure.

## Check an automatic boot

Use the checker matching the installed package after reboot and before any manual start.
The checker expects the service to be enabled and to have started before the display manager.
A checksum mismatch can mean the selected package differs from the installed files.

```bash
cd /home/nils/Documents/Codex/2026-12-10/can-please-just-give-me-a/outputs
if cmp -s boot-viewport/modules.sha256 /opt/nvdriver-1080ti/boot/modules.sha256; then
    ./boot-viewport/confirm
elif cmp -s boot-handoff/modules.sha256 /opt/nvdriver-1080ti/boot/modules.sha256; then
    ./boot-handoff/confirm
else
    echo "No matching boot package found."
fi
```

A successful service start cannot confirm a visible desktop. Check moving content on all screens.

## AI environment

Use `gp102 python train.py` from your project directory. Put tensors on `cuda:0`.
Use relative paths below the working directory. Network access is disabled.
Only the cached LFM3-VL snapshot is automatically mapped at /model.
The launcher's writable /work points to your current project. Run trusted scripts only.

| Command | GPU validation |
| --- | --- |
| gp102 verify | Run all five checks and return failure if any fails |
| gp102 native | CUDA 12.6, cuBLAS, ReLU and cuDNN 9.5.1 |
| gp102 practical | FFT, batched solve, random samples, CSR multiplication, cuDNN training |
| gp102 attention | Compare FP16 causal SDPA outputs and gradients against FP32 |
| gp102 adapters | Train PEFT LoRA on a frozen bitsandbytes NF4 linear layer |
| gp102 lfm | Answer an image question with the cached LFM3-VL-2B |
| gp102 legacy native | Run the previous CUDA 12.8 native test |

All five checks passed on 0000:05:00.0 on December 15, 2026.
Check for EFFICIENT_ATTENTION PASS separately if the environment changes. Unsupported builds can skip it.
Use torch.nn.functional.scaled_dot_product_attention for compatible layers.
For Transformers models supporting SDPA, try attn_implementation="sdpa".
The LFM test uses eager attention and PyTorch reference causal convolution.
Neither full-model NF4 training nor accelerated LFM convolution was validated.

## Rebuild here

Keep the existing R580 userspace, nvdriver, Python 3.12 and sibling outputs directory.
Run these commands from gp102-stack. Downloads require network access outside the launcher.

```bash
uv sync --locked --python 3.12
.venv/bin/python tools/toolkit.py
bash tools/build.sh
./gp102 verify
```

The native binary targets sm_61. Both entry points load the locked environment's CUDA libraries.
The launcher provides CUDA_HOME for the local toolkit. Python packages are pinned in uv.lock.

Use `gp102 verify-connected` before loading CUDA. It reads PCI status without sudo.
Exit 0 means the expected endpoint reports a negotiated link, even when unbound.
Exit 1 indicates an absent endpoint. Exit 2 indicates unknown or incorrect identity.
Exit 3 means the GPU enumerated but the link could not be confirmed.
The physical slot on this workstation connects via 04:00.0 to bus 05.
