#define _GNU_SOURCE
#include <fcntl.h>
#include <glob.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/mman.h>
#include <unistd.h>
#include <linux/dma-buf.h>
#include <xf86drm.h>
#include <xf86drmMode.h>
#include <drm_fourcc.h>

#define CARD "/sys/bus/pci/devices/0000:05:00.0/drm/"
static int matches(const char *path, const char *expected)
{
    FILE *f = fopen(path, "r");
    char line[128];
    if (!f) return 0;
    int yes = fgets(line, sizeof line, f) && !strcmp(line, expected);
    fclose(f);
    return yes;
}
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "Stopped at %s\n", #expr); return 1; } } while (0)
int main(void)
{
    struct stat st;
    char dev[64];
    CHECK(matches("/sys/module/nvidia_rs/parameters/pci_target", "0000:05:00.0\n"));
    CHECK(matches("/sys/bus/pci/devices/0000:05:00.0/vendor", "0x10de\n"));
    CHECK(matches("/sys/bus/pci/devices/0000:05:00.0/device", "0x1b06\n"));
    glob_t paths = {0};
    CHECK(!glob(CARD "card[0-9]*/card*-DP-7/connector_id", 0, NULL, &paths));
    CHECK(paths.gl_pathc == 1);
    unsigned card, connector;
    int end = 0;
    CHECK(sscanf(paths.gl_pathv[0], CARD "card%u/%n", &card, &end) == 1 && end);
    FILE *id = fopen(paths.gl_pathv[0], "r");
    CHECK(id && fscanf(id, "%u", &connector) == 1 && connector);
    fclose(id);
    globfree(&paths);
    char path[160], node[48];
    snprintf(path, sizeof path, CARD "card%u/card%u-DP-7/status", card, card);
    CHECK(matches(path, "connected\n"));
    snprintf(node, sizeof node, "/dev/dri/card%u", card);
    CHECK(!stat(node, &st) && S_ISCHR(st.st_mode));
    snprintf(dev, sizeof dev, "%u:%u\n", major(st.st_rdev), minor(st.st_rdev));
    snprintf(path, sizeof path, CARD "card%u/dev", card);
    CHECK(matches(path, dev));
    int fd = open(node, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    CHECK(fd >= 0);
    struct stat actual;
    CHECK(!fstat(fd, &actual) && actual.st_rdev == st.st_rdev);
    drmModeConnector *c = drmModeGetConnectorCurrent(fd, connector);
    CHECK(c && c->connector_type == DRM_MODE_CONNECTOR_DisplayPort && c->connector_type_id == 7 && c->encoder_id);
    drmModeEncoder *e = drmModeGetEncoder(fd, c->encoder_id);
    CHECK(e && e->crtc_id);
    drmModeCrtc *crtc = drmModeGetCrtc(fd, e->crtc_id);
    CHECK(crtc && crtc->mode_valid && crtc->buffer_id);
    drmModeFB2 *fb = drmModeGetFB2(fd, crtc->buffer_id);
    CHECK(fb && fb->handles[0] && fb->pixel_format == DRM_FORMAT_XRGB8888);
    CHECK(fb->width == 1920 && fb->height == 1080 && fb->pitches[0] == 7680 &&
          !fb->offsets[0] && fb->modifier == DRM_FORMAT_MOD_LINEAR);
    int src = -1;
    CHECK(!drmPrimeHandleToFD(fd, fb->handles[0], DRM_CLOEXEC, &src));
    size_t bytes = 7680u * 1080;
    CHECK(lseek(src, 0, SEEK_END) == (off_t)bytes);
    const uint32_t *pixels = mmap(NULL, bytes, PROT_READ, MAP_SHARED, src, 0);
    CHECK(pixels != MAP_FAILED);
    struct dma_buf_sync sync = { .flags = DMA_BUF_SYNC_START | DMA_BUF_SYNC_READ };
    CHECK(!ioctl(src, DMA_BUF_IOCTL_SYNC, &sync));
    size_t nonblack = 0, bright = 0;
    for (size_t i = 0; i < bytes/4; ++i) {
        uint32_t rgb = pixels[i] & 0xffffffu;
        nonblack += rgb != 0;
        bright += (rgb & 0x808080u) != 0;
    }
    sync.flags = DMA_BUF_SYNC_END | DMA_BUF_SYNC_READ;
    CHECK(!ioctl(src, DMA_BUF_IOCTL_SYNC, &sync));
    printf("DP-7 FB %u: %zu of %zu pixels nonblack, %zu bright\n", crtc->buffer_id, nonblack, bytes/4, bright);
    munmap((void *)pixels, bytes);
    close(src);
    drmModeFreeFB2(fb);
    drmModeFreeCrtc(crtc);
    drmModeFreeEncoder(e);
    drmModeFreeConnector(c);
    close(fd);
    return 0;
}
