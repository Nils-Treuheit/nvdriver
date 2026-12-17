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

#include <time.h>
static uint64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec*1000000000 + t.tv_nsec;
}
static void measure(const volatile uint32_t *r)
{
    struct samples {
        uint64_t wrap, elapsed;
        unsigned prev, count, invalid;
    } h[4] = {0};
    uint64_t start=now_ns(), last=0;
    unsigned gaps=0;
    while (now_ns()-start < 4000000000ULL) {
        uint32_t v[4];
        for (unsigned i=0;i<4;i++) {
            unsigned k=(0x6340+i*0x800)/4;
            v[i]=r[k];
            (void)r[k+1]; /* paired horizontal latch */
        }
        uint64_t t=now_ns();
        int gap=last && t-last>4000000;
        gaps+=gap;
        for (unsigned i=0;i<4;i++) {
            struct samples *s=&h[i];
            if (v[i]==UINT32_MAX) s->invalid++;
            if (gap || !last || v[i]==UINT32_MAX || s->prev==UINT32_MAX)
                s->wrap=0;
            else if ((v[i]&65535)<(s->prev&65535)) {
                if (s->wrap) {
                    s->elapsed+=t-s->wrap;
                    s->count++;
                }
                s->wrap=t;
            }
            s->prev=v[i];
        }
        last=t;
        usleep(600);
    }
    printf("Sampling gaps discarded: %u\n",gaps);
    for (unsigned i=0;i<4;i++) {
        struct samples *s=&h[i];
        if (s->invalid || s->count<30)
            printf("head%u: inactive or insufficient samples\n",i);
        else
            printf("head%u: %.2f Hz scanout (%u intervals)\n",i,1e9*s->count/s->elapsed,s->count);
    }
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
    measure(r);
    return munmap((void *)r, 0x35000) != 0;
}
