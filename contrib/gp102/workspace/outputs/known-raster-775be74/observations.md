# GP102 DP-7, 14 December 2026

The monitor stayed backlit black. It stopped reporting no signal.
CUDA 12.8 vector addition passed before cable attachment with display modules loaded.
The first and second EVO samples both showed Core PUT/GET 0xd0 and Base 0x48.
Both showed seven raster movements and no EVO errors or pending supervisor request.
The second sample followed moving a bright window onto DP-7.
Xorg FB 57 was imported XR24, 1920×1080 with 7680-byte pitch.
The read-only source check counted 2,073,241 nonblack and 701,932 bright pixels.
The contents of the VRAM copy and actual visible output remain unverified.

## Later observation on the same build

After logging back in and adjusting display settings, the user saw the desktop and intermittent scrolling on DP-7. The pointer was missing. A refresh-rate change left the monitor black again. The journal recorded missing Base framebuffer bindings before detach and successful retraining. The live DRM version was B49B1A92DFCF5FAC7D8A807. Continuous PRIME refresh was still absent. This establishes intermittent visible output on one monitor only.
