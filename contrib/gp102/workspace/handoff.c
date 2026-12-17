#if defined(NV_RS_HAVE_LINUX_APERTURE_H) && defined(NV_RS_HAVE_SCREEN_INFO) && \
    defined(CONFIG_APERTURE_HELPERS) && !defined(NV_RS_PCI_TEST_EDU)
#include <linux/aperture.h>
#include <linux/screen_info.h>
#include <linux/vgaarb.h>

static bool gp102_boot_handoff;
module_param(gp102_boot_handoff, bool, 0400);
MODULE_PARM_DESC(gp102_boot_handoff, "Release the GP102 firmware framebuffer before CUDA first open (single PCI target only)");

/* The first compute open replaces BAR1 translations before DRM exists.
 * Stop firmware console writes before publishing either open path. */
static int nv_rs_gp102_handoff(struct pci_dev *pdev)
{
    u64 base;
    int bar, ret;

    if (!gp102_boot_handoff)
        return 0;
    if (pdev->vendor != 0x10de || pdev->device != 0x1b06 ||
        strcmp(pci_target, pci_name(pdev)) || !nv_rs_runtime_engines())
        return -EINVAL;
    if (vga_default_device() != pdev || screen_info.orig_video_isVGA <= 1)
        return dev_err_probe(&pdev->dev, -ENODEV, "GP102 boot framebuffer ownership unconfirmed\n");
    base = screen_info.lfb_base;
    if (screen_info.capabilities & VIDEO_CAPABILITY_64BIT_BASE)
        base |= (u64)screen_info.ext_lfb_base << 32;
    for (bar = 1; bar <= 3; bar += 2) {
        const struct resource *res = &pdev->resource[bar];

        if (!(res->flags & IORESOURCE_MEM) || (res->flags & IORESOURCE_UNSET) ||
            !res->start || base < res->start || base > res->end)
            continue;
        dev_info(&pdev->dev, "GP102 releasing firmware console on BAR%d before CUDA\n", bar);
        ret = aperture_remove_conflicting_devices(res->start, resource_size(res), "nvidia_rs");
        if (ret)
            return dev_err_probe(&pdev->dev, ret, "GP102 firmware handoff failed\n");
        dev_info(&pdev->dev, "GP102 firmware handoff completed\n");
        return 0;
    }
    return dev_err_probe(&pdev->dev, -ENODEV, "Boot framebuffer outside GP102 BAR1/BAR3\n");
}
#else
static int nv_rs_gp102_handoff(struct pci_dev *pdev) { return 0; }
#endif

