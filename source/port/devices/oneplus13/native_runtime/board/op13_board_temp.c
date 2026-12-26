// SPDX-License-Identifier: GPL-2.0
/* User-selected constant compatibility nodes; no thermal governor or sensor. */
#include <linux/device.h>
#include <linux/err.h>
#include <linux/kobject.h>
#include <linux/module.h>
#include <linux/string.h>
#include <linux/sysfs.h>

static struct device *compat_device;

static ssize_t board_sensor_temp_show(struct device *dev,
		struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "30000\n");
}
static DEVICE_ATTR_RO(board_sensor_temp);

static ssize_t board_sensor_charge_temp_show(struct device *dev,
		struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "30000\n");
}
static DEVICE_ATTR_RO(board_sensor_charge_temp);

static struct attribute *compat_attrs[] = {
	&dev_attr_board_sensor_temp.attr,
	&dev_attr_board_sensor_charge_temp.attr,
	NULL,
};
static const struct attribute_group compat_group = { .attrs = compat_attrs };
static const struct attribute_group *compat_groups[] = { &compat_group, NULL };

static int __init board_temp_init(void)
{
	struct device *anchor;
	const struct device *zone_device;
	struct kobject *zone_object;
	struct device *created;
	int error = -ENODEV;

	/* Public device/kobject APIs locate a device by name without sensor I/O.
	 * The temporary root device exposes the shared device kset. It is removed
	 * on every path; kset_find_obj holds the thermal device until class use ends.
	 */
	anchor = root_device_register("op13_board_temp_anchor");
	if (IS_ERR(anchor))
		return PTR_ERR(anchor);
	if (!anchor->kobj.kset)
		goto out_anchor;
	zone_object = kset_find_obj(anchor->kobj.kset, "thermal_zone0");
	if (!zone_object)
		goto out_anchor;
	zone_device = kobj_to_dev(zone_object);
	if (!zone_device->class || !zone_device->class->name ||
	    strcmp(zone_device->class->name, "thermal"))
		goto out_zone;
	/* device_create_with_groups refuses an existing thermal_message name. */
	created = device_create_with_groups(zone_device->class, NULL, 0,
		NULL, compat_groups, "thermal_message");
	if (IS_ERR(created)) {
		error = PTR_ERR(created);
		goto out_zone;
	}
	compat_device = created;
	error = 0;
out_zone:
	kobject_put(zone_object);
out_anchor:
	root_device_unregister(anchor);
	if (!error)
		pr_info("op13_board_temp: user constant board nodes=30000 mC\n");
	return error;
}

static void __exit board_temp_exit(void)
{
	if (compat_device) {
		device_unregister(compat_device);
		compat_device = NULL;
	}
}
module_init(board_temp_init);
module_exit(board_temp_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("User-selected fixed 30C board compatibility nodes");
MODULE_VERSION("2.0");
