# GP102 supervisor, clocks and DisplayPort stream

| Stage | nvdriver coverage | Required follow-up |
|---|---|---|
| Ownership and routed link | GP102 route selection, AUX, SOR power, spread selection, rate scripts and sink training are present. The capture verifies training on DP-7 only. | Keep these paths distinct from the IED output scripts below. An active head changing timing currently retrains before the supervisor detaches it. Order disable and detach before retraining a live route. |
| Supervisor 1 | Polls 0x6100ac, reads 0x6101d4 and acknowledges. | Nouveau snapshots armed and asynchronous state for every head and output resource, then runs the armed output’s OffInt1 when indicated. Snapshot or track equivalent old/new ownership. |
| Supervisor 2 | VPLL, raster divider, blanking symbols, watermark and SOR divider are present. | Nouveau runs OffInt2 on the old output, programs the requested VPLL, then runs OnInt2 on the new output before stream and SOR clock configuration. The DP training scripts in nvdriver do not implement these IED steps. Resolve IED match and script opcodes from the captured board ROM before adding writes. |
| Supervisor 3 | Acknowledges without an output action. | Run the selected OnInt3 script where the ROM specifies one. |
| Multiple heads | Commit lock serializes submissions. Supervisor faults if another head requests output or clock work and clears only the committing head's mask. | Nouveau snapshots and clears all head masks and processes stage-specific masks for every affected head. Preserve per-head armed and pending state. Confirm independent DP routing in hardware. |
| VPLL | Board-specific ROM signature, verified register addresses, bounded frequency arithmetic and stage-2 coefficients. | Nouveau parses PLL limits rather than matching absolute ROM offsets. Keep the current board restriction unless the broader parser and calculator are validated. Hardware clock stability and stage completion still need confirmation. |
| Link stream depth | Training and watermark switch to 30 bpp according to framebuffer fourcc. The head method always programs 24 bpp. | Use the programmed output depth for both link bandwidth and watermark, independent of framebuffer format, until output bpc negotiation is wired up. This mismatch is visible in source and does not explain the captured XR24 failure. |

In Nouveau, `gp102_disp` uses `gf119_disp_super`. That worker operates on an interrupt-latched three-bit mask and dispatches stages according to the bits present. nvdriver's `stage == seen + 1` instead requires a complete 1, 2, 4 sequence. Compare stage masks for attach, timing change and detach before relaxing completion conditions. Core GET reaching PUT only proves command consumption. The most recent Base exception returned before the supervisor loop reached any stage action.

References

- [GP102 engine dispatch](https://raw.githubusercontent.com/torvalds/linux/master/drivers/gpu/drm/nouveau/nvkm/engine/disp/gp102.c)
- [GF119 supervisor and SOR helpers](https://raw.githubusercontent.com/torvalds/linux/master/drivers/gpu/drm/nouveau/nvkm/engine/disp/gf119.c)
- [Supervisor IED, VPLL and stream sequencing](https://raw.githubusercontent.com/torvalds/linux/master/drivers/gpu/drm/nouveau/nvkm/engine/disp/nv50.c)
- [VPLL programming](https://raw.githubusercontent.com/torvalds/linux/master/drivers/gpu/drm/nouveau/nvkm/subdev/devinit/gf100.c)
