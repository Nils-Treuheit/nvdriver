// SPDX-License-Identifier: GPL-2.0
/* Optional monitor for 1458:374c on nvdriver. No PCI driver registration.
 * Sample only GPIO13. CCB index 2 uses PMGR bus 2. Transfer only to
 * INA3221 at 0x40, never change the sensor configuration or fan controls.
 */
#include <linux/module.h>
#include <linux/pci.h>
#include <linux/hwmon.h>
#include <linux/hwmon-sysfs.h>
#include <linux/kthread.h>
#include <linux/delay.h>
#include <linux/pm_runtime.h>
#include <linux/freezer.h>
static struct pci_dev *gpu;
static struct device *monitor;
static struct task_struct *worker;
static void __iomem *bar;
static int rpm = -1, microwatts = -1, duty_pct = -1;

/* DCB GPIO v4.1 line 16, FAN 0x09. Logical zero inverts the duty
 * when bit 4 of byte 4 is set. Only read an active PWM source. */
static int fan_percent(void)
{
	/* Nouveau gm107_fan_pwm_get, also used by GP100-family Pascal.
	 * Read the active values, not the programming registers. */
	u32 period = readl(bar + 0x10eb20), active = readl(bar + 0x10eb24);
	u32 div = period & 0x1fff, duty = active & 0x1fff;
	u32 desc = readl(bar + 0x304ca8), flags = readl(bar + 0x304cac);
	if ((desc & 0xffff) != 0x910 || flags == ~0U || period == ~0U ||
	    active == ~0U || !div || duty > div)
		return -ENODATA;
	if (flags & 0x10)
		duty = div - duty;
	return (duty * 100) / div;
}
/* PPWR idle status. The R580 idle mask builder maps GR to bit 0
 * and FB/LTC to bits 7 and 29. A cleared idle bit means busy.
 * Sample only; never program, reset or claim PMU counters. */
#define IDLE_STATUS 0x10a500
#define GR_IDLE BIT(0)
#define FB_LTC_IDLE (BIT(7) | BIT(29))
static int gpu_busy = -1, mem_busy = -1;
static unsigned long updated;
#define GPIO 0xd644
#define CTRL 0xd040
#define BUS (CTRL + 0x14)
static bool bound(void)
{
	return gpu->dev.driver && !strcmp(gpu->dev.driver->name, "nvidia_rs") &&
	       gpu->current_state == PCI_D0 && !pci_channel_offline(gpu) &&
	       !pm_runtime_suspended(&gpu->dev);
}

/* Use nvdriver pmgr_i2c::i2c_read_reg16_be on the firmware's primary
 * management port only. Never take over an active or overridden bus. */
static int sensor(u8 reg)
{
	u32 saved, status, raw;
	int i;

	if (readl(bar + BUS) != 0x33 || readl(bar + CTRL) & 0x60000000)
		return -EBUSY;
	saved = readl(bar + CTRL + 4);
	if (saved == ~0U)
		return -EIO;
	writel(0x40U | ((u32)reg << 11), bar + CTRL + 4);
	/* START, register address, two-byte READ, STOP. */
	writel(BIT(0) | BIT(1) | BIT(2) | BIT(4) | (2U << 6), bar + CTRL);
	for (i = 0; i < 200; ++i) {
		status = readl(bar + CTRL);
		if (!(status & 0x60000000))
			break;
		udelay(10);
	}
	if (i == 200)
		return -ETIMEDOUT;
	raw = readl(bar + CTRL + 12);
	writel(saved, bar + CTRL + 4);
	if (reg == 0xfe || reg == 0xff)
		pr_info("gp102_sensors: reg %02x status=%08x data=%08x\n", reg, status, raw);
	if ((status & 0x07000000) || raw == ~0U)
		return -EIO;
	return swab16((u16)raw);
}
static int board_power(void)
{
	/* Extended BIT P sense table. Channel resistances in Q8.8 mOhm. */
	static const int shunt[] = {5, 2, 2};
	int i, s, v, cfg, total = 0;
	cfg = sensor(0);
	pr_info_once("gp102_sensors: cfg=%04x\n", cfg);
	if (cfg < 0 || (cfg & 0x7007) != 0x7007)
		return -ENODATA;
	for (i = 0; i < 3; i++) {
		s = sensor(1 + 2*i);
		v = sensor(2 + 2*i);

		if (s < 0 || v < 0 || (s & 7) || (v & 7) ||
		    (s16)s < 0 || v < 9000 || v > 15000)
			return -ENODATA;
		/* (shunt counts * 40 uV) * bus mV / milliohms = uW */
		total += div_u64((u64)(s >> 3) * 40 * v, shunt[i]);
	}
	return total > 0 && total < 500000000 ? total : -ENODATA;
}
static bool power_ok;
static bool probe_power;
module_param(probe_power, bool, 0400);
MODULE_PARM_DESC(probe_power, "Experimental INA3221 ID and rail reads. Disabled by default.");
/* PROM BIT P v2 offsets include the PCI expansion image. Only decode the
 * observed v30 policy and v50 clock layout on this subsystem. Keep rated
 * power separate from an active limit. All PROM reads occur at attach. */
static int limits_uw[3], profile = -1;
static bool have_fll;
static u16 nominal[4][3];
static int state_id[4];
static u32 prom32(u32 off)
{
	u32 shift = (off & 3) * 8;
	u32 v = readl(bar + 0x300000 + (off & ~3U));
	if (!shift)
		return v;
	return (v >> shift) | (readl(bar + 0x300004 + (off & ~3U)) << (32 - shift));
}
static void read_policy(void)
{
	u32 t = 0x303ec, p = t + 38 + 2 * 46;
	u32 lo, rated, hi;
	int i;
	if (prom32(0x31a) == 0x1fbec && prom32(t) == 0x142e2630 &&
	    ((prom32(t + 8) >> 16) & 255) == 2 && (prom32(p) & 0xffff) == 0x21) {
		lo = prom32(p + 2);
		rated = prom32(p + 6);
		hi = prom32(p + 10);
		if (lo && lo <= rated && rated <= hi && hi <= 500000) {
			limits_uw[0] = lo * 1000;
			limits_uw[1] = rated * 1000;
			limits_uw[2] = hi * 1000;
		}
	}
	t = 0x2d855;
	if (prom32(0x2ee) != 0x1d055 || prom32(t) != 0x04030a50 ||
	    (prom32(t + 4) & 0xffff) != 0x0906 || prom32(0x755c) != 0x090f0610)
		return;
	for (i = 0; i < 8; ++i) {
		u32 f = 0x7562 + 15*i;
		if ((prom32(f) & 255) != 1 || (prom32(f+7) & 31) != 16 ||
		    (prom32(f+11) & 65535) != 405)
			return;
	}
	for (i = 0; i < 4; ++i) {
		u32 row = t + 10 + 57*i;
		int level = prom32(row) & 255;
		if (level > 15)
			return;
		state_id[i] = 15 - level;
		nominal[i][0] = prom32(row+3) & 0x3fff;
		nominal[i][1] = prom32(row+9) & 0x3fff;
		nominal[i][2] = prom32(row+21) & 0x3fff;
	}
	have_fll = true;
}
/* Requested frequencies only. No claim that a PMU selected this state.
 * Require all six GPC requests plus XBAR and SYS to match one row. */
static int match_profile(void)
{
	u32 mhz[3] = {0};
	int i, match = -1;
	if (!have_fll)
		return -1;
	for (i = 0; i < 8; ++i) {
		u32 pos = i < 6 ? 0x1e0200 + 0x400*i : i == 6 ? 0x136400 : 0x136e00;
		u32 ctrl = readl(bar + pos), v = readl(bar + pos + 0x58);
		u32 freq = ((v >> 4) & 511) * 405 / 16;
		if (ctrl == ~0U || !(ctrl & 1) || v == ~0U || v >> 20 == 0xbad ||
		    !(v & 4) || !freq || (i && i < 6 && mhz[0] != freq))
			return -1;
		mhz[i < 6 ? 0 : i - 5] = freq;
	}
	for (i = 0; i < 4; ++i) {
		if (mhz[0] != nominal[i][0] || mhz[1] != nominal[i][1] ||
		    mhz[2] != nominal[i][2])
			continue;
		if (match >= 0)
			return -1;
		match = state_id[i];
	}
	return match;
}

static int sample(void *unused)
{
	u64 first = 0, last = 0, start = ktime_get_ns(), now;
	int prev = -1, edges = 0, failures = 0;
	u64 previous = start;
	unsigned int samples = 0, gr = 0, fb = 0;
	bool gap = false;
	set_freezable();
	while (!kthread_should_stop()) {
		u32 x, idle;
		try_to_freeze();
		/* Uniform cadence across the full window, including after fan lock. */
		usleep_range(1550, 2050);
		if (!device_trylock(&gpu->dev))
			continue;
		if (!bound()) {
			device_unlock(&gpu->dev);
			break;
		}
		x = edges < 6 ? readl(bar + GPIO) : 0;
		idle = readl(bar + IDLE_STATUS);
		now = ktime_get_ns();
		if (x == ~0U) {
			device_unlock(&gpu->dev);
			break;
		}
		if (!idle || idle == ~0U || (idle >> 20) == 0xbad ||
		    now - previous > 30000000ULL)
			gap = true;
		previous = now;
		samples++;
		gr += !(idle & GR_IDLE);
		fb += (idle & FB_LTC_IDLE) != FB_LTC_IDLE;
		if (prev == 0 && (x & BIT(14))) {
			if (!edges++)
				first = now;
			last = now;
		}
		prev = !!(x & BIT(14));
		if (now - start >= 900000000ULL) {
			int w = power_ok ? board_power() : -ENODATA;
			bool valid = !gap && samples >= 200 && now - start <= 1000000000ULL;

			WRITE_ONCE(gpu_busy, valid ? (int)DIV_ROUND_CLOSEST(100U * gr, samples) : -1);
			WRITE_ONCE(mem_busy, valid ? (int)DIV_ROUND_CLOSEST(100U * fb, samples) : -1);
			samples = gr = fb = 0;
			gap = false;
			if (power_ok && w < 0 && ++failures >= 3) {
				pr_warn("gp102_sensors: power reads stopped after errors\n");
				power_ok = false;
			}
			if (w >= 0)
				failures = 0;
			WRITE_ONCE(microwatts, w);
			WRITE_ONCE(duty_pct, fan_percent());
			WRITE_ONCE(profile, match_profile());
			WRITE_ONCE(rpm, edges >= 3 && last > first && now-start < 1200000000ULL ?
				(int)div64_u64(30000000000ULL*(edges-1), last-first) : -1);
			WRITE_ONCE(updated, jiffies);
			edges = 0;
			prev = -1;
			start = ktime_get_ns();
		}
		device_unlock(&gpu->dev);
	}
	WRITE_ONCE(updated, 0);
	/* Keep the task valid until module teardown even after device loss. */
	while (!kthread_should_stop())
		msleep_interruptible(100);
	return 0;
}
static ssize_t value_show(struct device *d, struct device_attribute *a, char *buf)
{
	unsigned long stamp = READ_ONCE(updated);
	int idx = to_sensor_dev_attr(a)->index;
	int val = idx == 2 ? READ_ONCE(duty_pct) : idx ? READ_ONCE(rpm) : READ_ONCE(microwatts);
	if (idx >= 4 && idx <= 6) {
		val = limits_uw[idx-4];
		return val ? sysfs_emit(buf, "%d\n", val) : -ENODATA;
	}
	if (idx == 7)
		val = READ_ONCE(gpu_busy);
	if (idx == 8)
		val = READ_ONCE(mem_busy);
	if (idx == 3)
		val = READ_ONCE(profile);
	if (!stamp || time_after(jiffies, stamp + 2*HZ) || val < 0)
		return -ENODATA;
	return sysfs_emit(buf, "%d\n", val);
}
static SENSOR_DEVICE_ATTR_RO(gpu_busy_pct, value, 7);
static SENSOR_DEVICE_ATTR_RO(mem_busy_pct, value, 8);
static SENSOR_DEVICE_ATTR_RO(clock_profile, value, 3);
static SENSOR_DEVICE_ATTR_RO(board_min_uw, value, 4);
static SENSOR_DEVICE_ATTR_RO(board_default_uw, value, 5);
static SENSOR_DEVICE_ATTR_RO(board_max_uw, value, 6);
static SENSOR_DEVICE_ATTR_RO(fan_duty_percent, value, 2);
static SENSOR_DEVICE_ATTR_RO(fan1_input, value, 1);
static SENSOR_DEVICE_ATTR_RO(power1_input, value, 0);
static struct attribute *gp_attrs[] = {
	&sensor_dev_attr_gpu_busy_pct.dev_attr.attr,
	&sensor_dev_attr_mem_busy_pct.dev_attr.attr,
	&sensor_dev_attr_clock_profile.dev_attr.attr,
	&sensor_dev_attr_board_min_uw.dev_attr.attr,
	&sensor_dev_attr_board_default_uw.dev_attr.attr,
	&sensor_dev_attr_board_max_uw.dev_attr.attr,
	&sensor_dev_attr_fan_duty_percent.dev_attr.attr,
	&sensor_dev_attr_fan1_input.dev_attr.attr,
	&sensor_dev_attr_power1_input.dev_attr.attr, NULL
};
ATTRIBUTE_GROUPS(gp);
static int __init gp_start(void)
{
	int ret = -ENODEV, mfr, die;
	gpu = pci_get_domain_bus_and_slot(0, 5, PCI_DEVFN(0,0));
	if (!gpu)
		return ret;
	device_lock(&gpu->dev);
	pr_info("gp102_sensors: %s %04x:%04x state=%d bound=%d\n",dev_driver_string(&gpu->dev),gpu->subsystem_vendor,gpu->subsystem_device,gpu->current_state,bound());
	if (gpu->vendor != 0x10de || gpu->device != 0x1b06 ||
	    gpu->subsystem_vendor != 0x1458 || gpu->subsystem_device != 0x374c ||
	    !bound() || pci_resource_len(gpu, 0) < 0x331000)
		goto fail;
	bar = pci_iomap(gpu, 0, 0x331000);
	if (!bar)
		goto fail;
	pr_info("gp102_sensors: ROM %08x %08x %08x %08x %08x %08x\n",readl(bar+0x3055d4),readl(bar+0xd79c),readl(bar+0x32fffc),readl(bar+0x330000),readl(bar+0x33000c),readl(bar+0x330010));
	if ((readl(bar+0x3055d4) & 0xffffff) != 0x80 ||
	    (readl(bar+0xd79c) & 0xff) != 13 || readl(bar+0x32fffc) >> 16 != 0x0820 ||
	    readl(bar+0x330000) != 0x00000715 || readl(bar+0x33000c) != 0x00020005 ||
	    (readl(bar+0x330010) & 0xffffff) != 0x740702)
		goto unmap;
	pr_info("gp102_sensors: PWM pin=%08x desc=%08x flags=%02x period=%08x duty=%08x\n",
		readl(bar+0xd650), readl(bar+0x304ca8), readl(bar+0x304cac) & 0xff,
		readl(bar+0x10eb20), readl(bar+0x10eb24));
	read_policy();
	if (probe_power) {
		mfr = sensor(0xfe);
		die = mfr == 0x5449 ? sensor(0xff) : -1;
		power_ok = mfr == 0x5449 && die == 0x3220;
		pr_info("gp102_sensors: INA3221 manufacturer=%d die=%d\n", mfr, die);
	}
	monitor = hwmon_device_register_with_groups(&gpu->dev,"gp102board",NULL,gp_groups);
	if (IS_ERR(monitor)) {
		ret = PTR_ERR(monitor);
		goto unmap;
	}
	worker = kthread_run(sample, NULL, "gp102_sensors");
	if (IS_ERR(worker)) {
		ret = PTR_ERR(worker);
		hwmon_device_unregister(monitor);
		goto unmap;
	}
	device_unlock(&gpu->dev);
	return 0;
unmap:
	pci_iounmap(gpu, bar);
fail:
	device_unlock(&gpu->dev);
	pci_dev_put(gpu);
	return ret;
}
static void __exit gp_stop(void)
{
	kthread_stop(worker);
	hwmon_device_unregister(monitor);
	pci_iounmap(gpu, bar);
	pci_dev_put(gpu);
}
module_init(gp_start);
module_exit(gp_stop);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("GP102 1458:374c read-only fan and board sensor telemetry");
