#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

static int target(dev_t dev)
{
    char path[128], actual[PATH_MAX], expected[PATH_MAX];
    snprintf(path, sizeof(path), "/sys/dev/char/%u:%u/device",
             major(dev), minor(dev));
    return realpath(path, actual) &&
           realpath("/sys/bus/pci/devices/0000:05:00.0", expected) &&
           !strcmp(actual, expected);
}

int main(void)
{
    const char *path = "/dev/dri/by-path/pci-0000:05:00.0-card";
    struct stat st;
    struct drm_mode_create_dumb buf = {0};
    struct drm_mode_map_dumb map = {0};
    drmModeRes *res = NULL;
    drmModeConnector *conn = NULL;
    drmModeModeInfo *mode = NULL;
    uint32_t crtc = 0, fb = 0;
    void *pixels = MAP_FAILED;
    const char *step = "open GTX 1080 Ti";
    int fd = -1, rc = 1, active = 0;

    if (stat(path, &st) || !S_ISCHR(st.st_mode) || !target(st.st_rdev)) {
        fprintf(stderr, "Cannot verify the GTX 1080 Ti DRM device at %s\n", path);
        return 1;
    }
    fd = open(path, O_RDWR | O_CLOEXEC);
    if (fd < 0 || fstat(fd, &st) || !target(st.st_rdev))
        goto out;
    step = "acquire DRM master (desktop may own this card)";
    if (drmSetMaster(fd))
        goto out;
    step = "find connected DP-7 and a 1920x1080 mode";
    res = drmModeGetResources(fd);
    if (!res)
        goto out;
    for (int i = 0; i < res->count_connectors; i++) {
        drmModeConnector *candidate = drmModeGetConnector(fd, res->connectors[i]);
        if (candidate && candidate->connector_type == DRM_MODE_CONNECTOR_DisplayPort &&
            candidate->connector_type_id == 7 &&
            candidate->connection == DRM_MODE_CONNECTED) {
            conn = candidate;
            break;
        }
        drmModeFreeConnector(candidate);
    }
    errno = ENOENT;
    if (!conn)
        goto out;
    for (int i = 0; i < conn->count_modes; i++) {
        drmModeModeInfo *m = &conn->modes[i];
        if (m->hdisplay == 1920 && m->vdisplay == 1080) {
            mode = m;
            if (m->type & DRM_MODE_TYPE_PREFERRED)
                break;
        }
    }
    if (!mode)
        goto out;
    step = "find an unused compatible CRTC";
    for (int i = 0; i < conn->count_encoders && !crtc; i++) {
        drmModeEncoder *enc = drmModeGetEncoder(fd, conn->encoders[i]);
        if (!enc)
            continue;
        for (int j = 0; j < res->count_crtcs && j < 32; j++) {
            if (!(enc->possible_crtcs & (1U << j)))
                continue;
            drmModeCrtc *candidate = drmModeGetCrtc(fd, res->crtcs[j]);
            if (candidate && !candidate->mode_valid)
                crtc = candidate->crtc_id;
            drmModeFreeCrtc(candidate);
            if (crtc)
                break;
        }
        drmModeFreeEncoder(enc);
    }
    if (!crtc) {
        errno = EBUSY;
        goto out;
    }
    step = "allocate 1080p scanout buffer";
    buf.width = mode->hdisplay;
    buf.height = mode->vdisplay;
    buf.bpp = 32;
    if (drmIoctl(fd, DRM_IOCTL_MODE_CREATE_DUMB, &buf))
        goto out;
    step = "map scanout buffer";
    map.handle = buf.handle;
    if (drmIoctl(fd, DRM_IOCTL_MODE_MAP_DUMB, &map))
        goto out;
    pixels = mmap(NULL, buf.size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, map.offset);
    if (pixels == MAP_FAILED)
        goto out;
    for (uint32_t y = 0; y < buf.height; y++) {
        uint32_t *row = (uint32_t *)((char *)pixels + (size_t)y * buf.pitch);
        for (uint32_t x = 0; x < buf.width; x++)
            row[x] = x < buf.width / 2 ? 0x00ff0000 : 0x0000ff00;
    }
    step = "register scanout framebuffer";
    if (drmModeAddFB(fd, buf.width, buf.height, 24, 32, buf.pitch, buf.handle, &fb))
        goto out;
    printf("DP-7 connector %u, CRTC %u, %s at %u Hz\n",
           conn->connector_id, crtc, mode->name, mode->vrefresh);
    fflush(stdout);
    step = "set DP-7 mode";
    if (drmModeSetCrtc(fd, crtc, fb, 0, 0, &conn->connector_id, 1, mode))
        goto out;
    active = 1;
    puts("Mode submitted. Check for red and green bars. Press Enter to clear.");
    getchar();
    rc = 0;
out:
    if (rc)
        fprintf(stderr, "%s: %s\n", step, strerror(errno ? errno : ENODEV));
    if (active && drmModeSetCrtc(fd, crtc, 0, 0, 0, NULL, 0, NULL)) {
        perror("clear test mode");
        rc = 1;
    }
    if (fb)
        drmModeRmFB(fd, fb);
    if (pixels != MAP_FAILED)
        munmap(pixels, buf.size);
    if (buf.handle) {
        struct drm_mode_destroy_dumb destroy = { .handle = buf.handle };
        drmIoctl(fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
    }
    drmModeFreeConnector(conn);
    drmModeFreeResources(res);
    if (fd >= 0)
        close(fd);
    return rc;
}
