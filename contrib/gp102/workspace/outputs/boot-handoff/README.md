# GP102 early console handoff

The 2026-12-16 failed boot used GP102 as boot VGA. PFIFO 0x2100 changed from
0 to 0x10000000 before the context reuse marker, which never appeared.
The successful AMD-primary manual run kept both reads at zero and reached 0x51c0da42.
The client responsible for the MMU fault was not recorded.

This opt-in Linux handoff requires a single target, GP102, active runtime engines,
primary VGA ownership and a firmware framebuffer address inside BAR1 or BAR3.
It can blank the firmware console until KMS starts. Keep AMD recovery available.
No change is made to the first-open timeout or CUDA and DRM tests.

The second boot had a separate PCIe training failure on 04:00.0.
No endpoint driver can initialize an absent card.

Run bash install.sh --check before a one-time supervised installation.
The installer backs up the previously verified files and archives only the matching failure marker.
It neither loads modules nor restarts services. After restart use gp102 verify-connected,
then ./confirm and check that all three screens show images before gp102 verify.
A boot with boot_vga=0 does not test the firmware release branch.
