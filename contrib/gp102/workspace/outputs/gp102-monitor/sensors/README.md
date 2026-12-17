# GP102 board monitor

This optional helper supports the 1458:374c GTX 1080 Ti at 0000:05:00.0 on nvidia_rs.
It does not register a PCI driver or change fan control.

Run these from outputs on kernel 6.8.0-149-generic.

- Load once with `sudo bash gp102-monitor/sensors/check`.
- Check readings with `gp102 smi --stats` and `gp102 envitop --check`.
- Enable for future boots with `sudo bash gp102-monitor/sensors/install`.
- Disable automatic startup with `sudo systemctl disable --now gp102-sensors.service`.
- Remove a manually loaded helper with `sudo rmmod gp102_sensors`.

The GPIO13 tachometer counts rising edges assuming two pulses per revolution.
PWM duty and measured RPM are different quantities. A missing signal stays unavailable.
The worker refreshes readings approximately every 900 ms. Scheduling delays can affect edge counts.

Board power remains experimental. Automatic startup leaves the power probe disabled.
The INA3221 ID read failed on this card, so no wattage is published.
The firmware calibration still needs independent validation.

Graphics memory requires the boot-telemetry DRM build. It reports native VRAM GEM objects
per open DRM client. The wrapper deduplicates object IDs per PID. It excludes imported
buffers, internal display copies and system memory. A shared object can appear under more
than one PID. Process totals need not equal board memory use.

Use `python3 tests/telemetry/check_sensors.py` with Xorg after installing and booting
the telemetry build. A missing power measurement reports an incomplete result.

The working Pascal register pair is 0x10eb20 and 0x10eb24.
On this board 1000 ticks and 650 inverted ticks gave 35% duty and 1016 RPM.
The older 0x200d8 pair returned an invalid full-speed indication.

## Clock profiles and power limits

`Prof` compares the six GPC, XBAR and SYS clock requests with the board's
nominal firmware frequencies. Only a unique match appears. The clock requests
can remain unchanged under load. This cannot confirm a PMU transition or
the effective frequency of a clock-gated engine.

`Pwr:Usage/Def` distinguishes live consumption from the firmware default.
The measured board's policy has 125 W minimum, 250 W default and 300 W maximum.
Neither the default nor the maximum establishes an enforced runtime limit.

Use `gp102 smi --stats` or `gp102 envitop --check` for the two readings.
CSV queries expose `clock.profile`, `power.min_limit`, `power.default_limit`
and `power.max_limit`. Unknown active fields remain unavailable.
Run `python3 tests/telemetry/check_policy.py` from outputs for validation.

## Sampled activity

The helper samples the active-low PPWR idle status across approximately 900 ms.
Bit 0 tracks graphics and compute. Bits 7 and 29 form the FB/LTC idle mask.
The percentages describe the fraction of samples with activity.
They do not measure throughput, allocated bytes or NVIDIA NVML counter equivalence.
The copy workload barely changed the memory reading on this board.
Read both with `gp102 smi --stats` or `gp102 envitop --check`.

The helper rejects invalid register values, windows under 200 samples,
gaps over 30 ms, windows longer than one second and expired readings.
Raw nvdriver utilization and fallback clocks remain suppressed.
Automatic startup never enables experimental power transactions.
