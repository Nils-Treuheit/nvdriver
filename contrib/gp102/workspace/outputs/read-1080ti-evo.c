#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define PCI "/sys/bus/pci/devices/0000:05:00.0/"
static int matches(const char *file, const char *value)
{
    char buf[128];
    FILE *f = fopen(file, "r");
    if (!f) return 0;
    int ok = fgets(buf, sizeof buf, f) && !strcmp(buf, value);
    fclose(f);
    return ok;
}

/* GP102 -> gf119_head -> nv50_head_rgpos. Reading V latches H.
 * Sample all heads together. Counter motion does not prove sink output. */
static void report_raster(const volatile uint32_t *r)
{
    uint32_t first[4] = {0}, last[4] = {0};
    unsigned changed[4] = {0}, invalid[4] = {0};
    for (unsigned sample = 0; sample < 8; ++sample) {
        if (sample)
            usleep(1700 + 137 * sample);
        for (unsigned head = 0; head < 4; ++head) {
            unsigned index = (0x6340 + head * 0x800) / 4;
            uint32_t v = r[index];
            uint32_t h = r[index + 1];
            if (v == UINT32_MAX || h == UINT32_MAX)
                invalid[head] = 1;
            uint32_t pos = (v << 16) | (h & 0xffffU);
            if (!sample)
                first[head] = pos;
            else if (pos != last[head])
                changed[head]++;
            last[head] = pos;
        }
    }
    for (unsigned i = 0; i < 4; ++i)
        printf("head%u raster=%s first=%u,%u last=%u,%u changes=%u/7 stream=%08x\n",
               i, invalid[i] ? "unreadable" : changed[i] ? "moving" : "stationary",
               first[i] & 0xffffU, first[i] >> 16, last[i] & 0xffffU, last[i] >> 16,
               changed[i], r[(0x6600 + i * 0x800) / 4]);
}

int main(void)
{
    char driver[256] = {0};
    if (!matches(PCI "vendor", "0x10de\n") || !matches(PCI "device", "0x1b06\n") ||
        !matches("/sys/module/nvidia_rs/parameters/pci_target", "0000:05:00.0\n") ||
        !matches(PCI "power/runtime_status", "active\n") ||
        !matches("/sys/module/nvidia_rs_modeset/initstate", "live\n") ||
        readlink(PCI "driver", driver, sizeof driver - 1) <= 0 ||
        !strrchr(driver, '/') || strcmp(strrchr(driver, '/'), "/nvidia_rs")) {
        fputs("STOP: active, scoped GP102 driver required.\n", stderr);
        return 1;
    }
    int fd = open(PCI "resource0", O_RDONLY | O_CLOEXEC);
    if (fd < 0) { perror("open GP102 BAR0 read-only"); return 1; }
    const volatile uint32_t *r = mmap(NULL, 0x35000, PROT_READ, MAP_SHARED, fd, 0x610000);
    close(fd);
    if (r == MAP_FAILED) { perror("read-only EVO mapping"); return 1; }
    uint32_t errors = r[0x9c/4];
    if (errors == UINT32_MAX) { fputs("Unreadable EVO status\n", stderr); return 1; }
    printf("GP102 errors=%08x supervisor=%08x\n", errors, r[0xac/4]);
    for (unsigned c = 0; c <= 4; ++c) {
        unsigned user = (0x30000 + c * 0x1000)/4;
        printf("channel %u ctrl=%08x PUT=%08x GET=%08x", c,
               r[(0x490 + 16*c)/4], r[user], r[user+1]);
        if (c) printf(" head%u_mask=%08x", c-1, r[(0x1d4 + (c-1)*0x800)/4]);
        if (errors & (1u << c)) {
            unsigned trap = (0x11f0 + 12*c)/4;
            printf(" stat=%08x data=%08x code=%08x", r[trap], r[trap+1], r[trap+2]);
        }
        putchar('\n');
    }
    report_raster(r);
    return munmap((void *)r, 0x35000) != 0;
}
