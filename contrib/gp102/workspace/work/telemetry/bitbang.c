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
static int rpm = -1, microwatts = -1;
static unsigned long updated;
#define GPIO 0xd644
static unsigned int port = 2;
#define CTRL (0xd000 + 32*port)
#define BUS (CTRL + 0x14)
static bool bound(void)
{
	return gpu->dev.driver && !strcmp(gpu->dev.driver->name, "nvidia_rs") &&
	       gpu->current_state == PCI_D0 && !pci_channel_offline(gpu) &&
	       !pm_runtime_suspended(&gpu->dev);
}

/* Open drain levels. A clock stretch has a bounded timeout. */
static bool levels(int bits)
{
	int i;
	u32 v;
	writel(4 | bits, bar + BUS);
	for (i = 0; i < 100; ++i) {
		v = readl(bar + BUS);
		if (v == ~0U)
			return false;
		udelay(5);
		if (!(bits & 1) || (v & 16))
			return true;
	}
	return false;
}
static int bit_io(bool released)
{
	int b = released ? 2 : 0;
	u32 v;
	if (!levels(b) || !levels(b | 1))
		return -EIO;
	v = readl(bar + BUS);
	if (!levels(b) || v == ~0U)
		return -EIO;
	return !!(v & 32);
}
static bool probing = true;
static bool send_byte(u8 b)
{
	int i, ack, echo = 0;
	for (i = 7; i >= 0; --i) {
		int v = bit_io(b & BIT(i));
		if (v < 0)
			return false;
		echo = (echo << 1) | v;
	}
	ack = bit_io(true);
	if (probing)
		pr_info("gp102_sensors: port=%u sent=%02x echo=%02x ack_bit=%d\n",
			port, b, echo, ack);
	return ack == 0;
}
static int sensor(u8 reg)
{
	int i, b, result = -EIO;
	unsigned int data = 0;
	u32 saved = readl(bar + BUS);
	if (saved != 0x33 || readl(bar + CTRL) & 0x60000000)
		return -EBUSY;
	if (!levels(3) || !levels(1) || !levels(0) ||
	    !send_byte(0x80)) {
		result = -ENXIO;
		goto stop;
	}
	if (!send_byte(reg) ||
	    !levels(2) || !levels(3) || !levels(1) || !levels(0) ||
	    !send_byte(0x81))
		goto stop;
	for (i = 1; i <= 16; ++i) {
		b = bit_io(true);
		if (b < 0)
			goto stop;
		data = (data << 1) | b;
		if (i == 8 && bit_io(false) != 0)
			goto stop;
	}
	if (bit_io(true) == 1)
		result = data;
stop:
	if (!levels(0) || !levels(1) || !levels(3))
		result = -EIO;
	writel(saved & 0xf, bar + BUS);
	if (readl(bar + BUS) != saved)
		return -EIO;
	return result;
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
		pr_info_once("gp102_sensors: cfg=%04x shunt0=%d bus0=%d\n", cfg,s,v);
		if (s < 0 || v < 0 || (s & 7) || (v & 7) ||
		    (s16)s < 0 || v < 9000 || v > 15000)
			return -ENODATA;
		/* (shunt counts * 40 uV) * bus mV / milliohms = uW */
		total += div_u64((u64)(s >> 3) * 40 * v, shunt[i]);
	}
	return total > 0 && total < 500000000 ? total : -ENODATA;
}
static bool power_ok;
static int sample(void *unused)
{
	u64 first = 0, last = 0, start = ktime_get_ns(), now;
	int prev = -1, edges = 0, failures = 0;
	set_freezable();
	while (!kthread_should_stop()) {
		u32 x;
		try_to_freeze();
		usleep_range(850, 1050);
		if (!device_trylock(&gpu->dev))
			continue;
		if (!bound()) {
			device_unlock(&gpu->dev);
			break;
		}
		x = readl(bar + GPIO);
		now = ktime_get_ns();
		if (x == ~0U) {
			device_unlock(&gpu->dev);
			break;
		}
		if (prev == 0 && (x & BIT(14))) {
			if (!edges++)
				first = now;
			last = now;
		}
		prev = !!(x & BIT(14));
		if (now - start >= 900000000ULL) {
			int w = power_ok ? board_power() : -ENODATA;
			if (power_ok && w < 0 && ++failures >= 3) {
				pr_warn("gp102_sensors: power reads stopped after errors\n");
				power_ok = false;
			}
			if (w >= 0)
				failures = 0;
			WRITE_ONCE(microwatts, w);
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
	int val = to_sensor_dev_attr(a)->index ? READ_ONCE(rpm) : READ_ONCE(microwatts);
	if (!stamp || time_after(jiffies, stamp + 2*HZ) || val < 0)
		return -ENODATA;
	return sysfs_emit(buf, "%d\n", val);
}
static SENSOR_DEVICE_ATTR_RO(fan1_input, value, 1);
static SENSOR_DEVICE_ATTR_RO(power1_input, value, 0);
static struct attribute *gp_attrs[] = {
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
	mfr = sensor(0xfe);
	pr_info("gp102_sensors: port 2 manufacturer=%d\n", mfr);
	/* Only retry the other board management bus on address NACK. */
	if (mfr == -ENXIO) {
		port = 0;
		mfr = sensor(0xfe);
	}
	if (mfr == -ENXIO) {
		port = 1;
		mfr = sensor(0xfe);
	}
	probing = false;
	die = mfr == 0x5449 ? sensor(0xff) : -1;
	power_ok = mfr == 0x5449 && die == 0x3220;
	pr_info("gp102_sensors: INA3221 manufacturer=%d die=%d\n", mfr, die);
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
