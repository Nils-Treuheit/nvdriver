# GP102 display BAR1 mapping

The RAMHT readback build (8bdc584) returned 0xbad0ac2f after clearing the first RAMHT word. The attempt before this allocated 8,323,072 bytes but failed to bind the scanout buffer. The current kernel therefore provides no physical connectors from the readback build.

The core places CUDA USERD at BAR1 VA 0x200000 using 4 KiB PTEs and PDE index 1. Its existing bring-up checks both CPU-to-VRAM and VRAM-to-CPU access. Preserve the USERD VA, physical backing, PFIFO register programming, and these checks.

Add a disjoint display range to the same root during first open. Each 2 MiB of VA needs its own small-page table and PDE. Validate aperture bounds and the instance limit before programming either display or USERD access. Use the already supported Pascal VRAM PTE encoding. Do not equate the PCI aperture length with the number of mapped bytes.

Return the display VA base and verified mapped VRAM bounds from the active Pascal owner. Keep the display allocator on the shared VRAM allocator and constrain CPU-mappable allocations to those bounds. The address sent to EVO remains the VRAM offset. The address returned for CPU mapping uses the PCI BAR base plus the display VA and offset within the display range.

Verify the two mappings after binding and invalidation by checking distinct data through the BAR aperture and PRAMIN. Validate display boundaries without writing to live allocations. Handle partial initialization by restoring the previous BAR1 state before releasing page tables. Reuse the current retirement path if restoration cannot be verified.

Acceptance on 0000:05:00.0: verified display RAMHT and scanout backing, a stable DP-7 pattern at 1920x1080, and a real CUDA 12.8 workload completing while display output is active. Then check the other two ports and reboot persistence.
