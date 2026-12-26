// SPDX-License-Identifier: GPL-2.0
/*
 * OnePlus 13 ADFR minimum-FPS restore helper.
 *
 * The OnePlus display driver resets sa_min_fps to the current timing refresh
 * rate in oplus_adfr_status_reset() whenever the panel powers on or its timing
 * changes.  HyperOS does not send the ColorOS follow-up command, so the panel
 * remains at 120 Hz while idle.  Keep the original OnePlus ADFR configuration
 * and restore only /sys/kernel/oplus_display/min_fps after that rare event.
 *
 * Runtime cost: no polling and no periodic timer.  A kretprobe schedules one
 * delayed driver call only when the driver's reset function returns.
 */

#include <linux/atomic.h>
#include <linux/err.h>
#include <linux/jiffies.h>
#include <linux/kprobes.h>
#include <linux/kobject.h>
#include <linux/module.h>
#include <linux/workqueue.h>

#define LTPO_TARGET_SYMBOL "oplus_adfr_status_reset"
#define LTPO_SET_MIN_FPS_SYMBOL "oplus_adfr_set_min_fps_attr"

typedef ssize_t (*oplus_set_min_fps_fn_t)(struct kobject *obj,
					  struct kobj_attribute *attr,
					  const char *buf, size_t count);

static oplus_set_min_fps_fn_t oplus_set_min_fps;

static unsigned int min_fps = 60;
module_param(min_fps, uint, 0644);
MODULE_PARM_DESC(min_fps, "ADFR minimum FPS restored after panel reset (1..120)");

static unsigned int delay_ms = 350;
module_param(delay_ms, uint, 0644);
MODULE_PARM_DESC(delay_ms, "Delay after panel reset before restoring min_fps (0..5000 ms)");

static bool apply_on_load = true;
module_param(apply_on_load, bool, 0444);
MODULE_PARM_DESC(apply_on_load, "Apply min_fps once when the module loads");

static atomic64_t reset_events = ATOMIC64_INIT(0);
static atomic64_t successful_writes = ATOMIC64_INIT(0);
static atomic_t last_error = ATOMIC_INIT(0);

static void ltpo_restore_workfn(struct work_struct *work);
static DECLARE_DELAYED_WORK(ltpo_restore_work, ltpo_restore_workfn);

static int ltpo_write_min_fps(unsigned int fps)
{
	char value[16];
	ssize_t ret;
	int len;

	if (fps < 1 || fps > 120)
		return -ERANGE;
	if (!oplus_set_min_fps)
		return -ENOSYS;

	len = scnprintf(value, sizeof(value), "%u\n", fps);
	ret = oplus_set_min_fps(NULL, NULL, value, len);
	if (ret < 0)
		return ret;
	if (ret != len)
		return -EIO;

	return 0;
}

static int ltpo_resolve_setter(void)
{
	struct kprobe probe = {
		.symbol_name = LTPO_SET_MIN_FPS_SYMBOL,
	};
	int ret;

	ret = register_kprobe(&probe);
	if (ret)
		return ret;

	oplus_set_min_fps = (oplus_set_min_fps_fn_t)probe.addr;
	unregister_kprobe(&probe);

	return oplus_set_min_fps ? 0 : -ENOENT;
}

static void ltpo_restore_workfn(struct work_struct *work)
{
	unsigned int fps = READ_ONCE(min_fps);
	int ret;

	(void)work;
	ret = ltpo_write_min_fps(fps);
	atomic_set(&last_error, ret);
	if (!ret) {
		atomic64_inc(&successful_writes);
		pr_debug("op13_ltpo_restore: restored min_fps=%u\n", fps);
	} else {
		pr_err_ratelimited("op13_ltpo_restore: min_fps=%u write failed: %d\n",
				   fps, ret);
	}
}

static int ltpo_reset_return(struct kretprobe_instance *instance,
			     struct pt_regs *regs)
{
	unsigned int wait_ms = min(READ_ONCE(delay_ms), 5000U);

	(void)instance;
	(void)regs;
	atomic64_inc(&reset_events);
	mod_delayed_work(system_unbound_wq, &ltpo_restore_work,
			 msecs_to_jiffies(wait_ms));
	return 0;
}

static struct kretprobe ltpo_reset_probe = {
	.handler = ltpo_reset_return,
	.maxactive = 4,
	.kp.symbol_name = LTPO_TARGET_SYMBOL,
};

static int __init op13_ltpo_restore_init(void)
{
	int ret;

	if (min_fps < 1 || min_fps > 120)
		return -ERANGE;

	ret = ltpo_resolve_setter();
	if (ret) {
		pr_err("op13_ltpo_restore: cannot resolve %s: %d\n",
		       LTPO_SET_MIN_FPS_SYMBOL, ret);
		return ret;
	}

	ret = register_kretprobe(&ltpo_reset_probe);
	if (ret) {
		pr_err("op13_ltpo_restore: cannot probe %s: %d\n",
		       LTPO_TARGET_SYMBOL, ret);
		return ret;
	}

	if (apply_on_load)
		mod_delayed_work(system_unbound_wq, &ltpo_restore_work, 0);

	pr_info("op13_ltpo_restore: active, min_fps=%u delay_ms=%u\n",
		min_fps, min(delay_ms, 5000U));
	return 0;
}

static void __exit op13_ltpo_restore_exit(void)
{
	unregister_kretprobe(&ltpo_reset_probe);
	cancel_delayed_work_sync(&ltpo_restore_work);
	pr_info("op13_ltpo_restore: stopped, events=%lld writes=%lld last_error=%d\n",
		(long long)atomic64_read(&reset_events),
		(long long)atomic64_read(&successful_writes),
		atomic_read(&last_error));
}

module_init(op13_ltpo_restore_init);
module_exit(op13_ltpo_restore_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("OpenAI Codex");
MODULE_DESCRIPTION("Event-driven OnePlus 13 ADFR min_fps restore helper");
MODULE_VERSION("0.1.3");
MODULE_SOFTDEP("pre: msm_drm");
