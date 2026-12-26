// SPDX-License-Identifier: GPL-2.0-only
/*
 * op13_shell_tempd - Zero-idle-power dynamic shell-temp & SSR helper for OnePlus 13.
 *
 * Design guarantees:
 * 1. Dynamic sysfs discovery (no hardcoded thermal_zoneN, remoteprocN, or SoC base address).
 * 2. Strict zero idle power when unplugged: blocks infinitely in poll(netlink_fd, -1) on
 *    NETLINK_KOBJECT_UEVENT (0 timers, 0 periodic wakeups, 0 fork/exec, 0 wakelocks).
 * 3. While charging: samples persistent pre-opened NTC & battery fds via pread() at most
 *    once per 5-10s, computes (min(real_chassis_ntc, batt_temp) - 2000 mC) clamped safely
 *    inside oplus_chg_v2.ko's |shell_temp - batt_temp| <= 14.9C sanity window, and writes
 *    zones 0/1/2 to /proc/shell-temp only when temperature changes by >= 200 mC (0.2C).
 */

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/netlink.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#define MAX_PRIMARY_NTCS 6
#define MAX_SECONDARY_NTCS 6
#define MAX_ONLINE_FDS 8

#define SHELL_OFFSET_MC 2000        /* Subtract 2.0C (2000 mC) from real temperature */
#define KERNEL_MAX_DIFF_MC 12000    /* Safely within oplus_chg_v2 14.9C (14900 mC) limit */
#define NORMAL_LOW_FLOOR_MC 22000   /* Stay above 21.0C normal_low threshold at room temp */
#define NTC_MIN_VALID_MC 5000       /* Filter out open-circuit NTCs like -40960 / -273000 */
#define NTC_MAX_VALID_MC 75000
#define BATT_MIN_VALID_MC -15000
#define BATT_MAX_VALID_MC 85000
#define WRITE_HYSTERESIS_MC 200     /* 0.2C write threshold */
#define MIN_SAMPLE_INTERVAL_MS 5000 /* Coalesce rapid PD/PPS uevent bursts */
#define CHARGE_POLL_TIMEOUT_MS 10000

struct daemon_ctx {
    int primary_ntc_fds[MAX_PRIMARY_NTCS];
    int primary_ntc_count;
    int secondary_ntc_fds[MAX_SECONDARY_NTCS];
    int secondary_ntc_count;
    int tz_batt_fd;
    int psy_batt_temp_fd;
    int psy_batt_status_fd;
    int online_fds[MAX_ONLINE_FDS];
    int online_count;
    int proc_shell_fd;
    int last_written_mc;
    bool has_written;
};

static int64_t monotonic_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0;
    }
    return (int64_t)ts.tv_sec * 1000LL + (int64_t)(ts.tv_nsec / 1000000L);
}

static void write_one_shot(const char *path, const char *val) {
    int fd = open(path, O_WRONLY | O_TRUNC | O_CLOEXEC);
    if (fd < 0) {
        return;
    }
    size_t len = strlen(val);
    ssize_t unused = write(fd, val, len);
    (void)unused;
    close(fd);
}

static bool read_small_file(const char *path, char *buf, size_t cap) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        return false;
    }
    ssize_t n = read(fd, buf, cap - 1);
    close(fd);
    if (n <= 0) {
        return false;
    }
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' ')) {
        n--;
    }
    buf[n] = '\0';
    return true;
}

static bool pread_int(int fd, int *out) {
    if (fd < 0) {
        return false;
    }
    char buf[48];
    ssize_t n = pread(fd, buf, sizeof(buf) - 1, 0);
    if (n <= 0) {
        return false;
    }
    buf[n] = '\0';
    char *end = NULL;
    long v = strtol(buf, &end, 10);
    if (end == buf) {
        return false;
    }
    *out = (int)v;
    return true;
}

static bool pread_token(int fd, char *buf, size_t cap) {
    if (fd < 0 || cap == 0) {
        return false;
    }
    ssize_t n = pread(fd, buf, cap - 1, 0);
    if (n <= 0) {
        return false;
    }
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' ')) {
        n--;
    }
    buf[n] = '\0';
    return true;
}

static void sweep_cnss_dir(const char *dir_path) {
    DIR *d = opendir(dir_path);
    if (!d) {
        return;
    }
    struct dirent *de;
    char path[512];
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.') {
            continue;
        }
        if (strstr(de->d_name, "cnss") == NULL) {
            continue;
        }
        int n = snprintf(path, sizeof(path), "%s/%s/recovery", dir_path, de->d_name);
        if (n > 0 && (size_t)n < sizeof(path)) {
            write_one_shot(path, "1");
        }
    }
    closedir(d);
}

/* Dynamically enable non-panic SSR recovery on all remoteproc* and cnss* devices. */
static void sweep_ssr_and_chg_nodes(const char *root) {
    char path[512];
    snprintf(path, sizeof(path), "%s/sys/kernel/dload/dload_mode", root);
    write_one_shot(path, "mini");
    snprintf(path, sizeof(path), "%s/sys/kernel/dload/emmc_dload", root);
    write_one_shot(path, "1");
    snprintf(path, sizeof(path), "%s/sys/module/oplus_chg_v2/parameters/oplus_log_level", root);
    write_one_shot(path, "0");

    char rproc_root[384];
    snprintf(rproc_root, sizeof(rproc_root), "%s/sys/class/remoteproc", root);
    DIR *d = opendir(rproc_root);
    if (d) {
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (strncmp(de->d_name, "remoteproc", 10) != 0) {
                continue;
            }
            snprintf(path, sizeof(path), "%s/%s/coredump", rproc_root, de->d_name);
            write_one_shot(path, "enabled");
            snprintf(path, sizeof(path), "%s/%s/recovery", rproc_root, de->d_name);
            write_one_shot(path, "enabled");
        }
        closedir(d);
    }

    snprintf(path, sizeof(path), "%s/sys/bus/platform/drivers/cnss2", root);
    sweep_cnss_dir(path);
    snprintf(path, sizeof(path), "%s/sys/devices/platform/soc", root);
    sweep_cnss_dir(path);
}

static bool is_primary_chassis_ntc(const char *type_name) {
    return strcmp(type_name, "sys-therm-3") == 0 ||
           strcmp(type_name, "sys-therm-4") == 0 ||
           strcmp(type_name, "sys-therm-6") == 0;
}

static bool is_secondary_chassis_ntc(const char *type_name) {
    return strcmp(type_name, "sys-therm-5") == 0 ||
           strcmp(type_name, "sys-therm-0") == 0 ||
           strcmp(type_name, "sys-therm-2") == 0;
}

static void init_ctx(struct daemon_ctx *ctx, const char *root) {
    memset(ctx, 0, sizeof(*ctx));
    for (int i = 0; i < MAX_PRIMARY_NTCS; i++) ctx->primary_ntc_fds[i] = -1;
    for (int i = 0; i < MAX_SECONDARY_NTCS; i++) ctx->secondary_ntc_fds[i] = -1;
    for (int i = 0; i < MAX_ONLINE_FDS; i++) ctx->online_fds[i] = -1;
    ctx->tz_batt_fd = -1;
    ctx->psy_batt_temp_fd = -1;
    ctx->psy_batt_status_fd = -1;
    ctx->proc_shell_fd = -1;

    char dir_path[384];
    char type_path[512];
    char temp_path[512];
    char type_buf[64];

    /* 1. Dynamically discover thermal zones by semantic type name (never by index). */
    snprintf(dir_path, sizeof(dir_path), "%s/sys/class/thermal", root);
    DIR *td = opendir(dir_path);
    if (td) {
        struct dirent *de;
        while ((de = readdir(td)) != NULL) {
            if (strncmp(de->d_name, "thermal_zone", 12) != 0) {
                continue;
            }
            snprintf(type_path, sizeof(type_path), "%s/%s/type", dir_path, de->d_name);
            if (!read_small_file(type_path, type_buf, sizeof(type_buf))) {
                continue;
            }
            snprintf(temp_path, sizeof(temp_path), "%s/%s/temp", dir_path, de->d_name);
            if (is_primary_chassis_ntc(type_buf) && ctx->primary_ntc_count < MAX_PRIMARY_NTCS) {
                int fd = open(temp_path, O_RDONLY | O_CLOEXEC);
                if (fd >= 0) {
                    ctx->primary_ntc_fds[ctx->primary_ntc_count++] = fd;
                }
            } else if (is_secondary_chassis_ntc(type_buf) && ctx->secondary_ntc_count < MAX_SECONDARY_NTCS) {
                int fd = open(temp_path, O_RDONLY | O_CLOEXEC);
                if (fd >= 0) {
                    ctx->secondary_ntc_fds[ctx->secondary_ntc_count++] = fd;
                }
            } else if (strcmp(type_buf, "battery") == 0 && ctx->tz_batt_fd < 0) {
                ctx->tz_batt_fd = open(temp_path, O_RDONLY | O_CLOEXEC);
            }
        }
        closedir(td);
    }

    /* 2. Open explicit external power_supply nodes + battery temp/status fallback. */
    const char *known_chargers[] = {"usb", "ac", "wireless", "dc"};
    for (size_t i = 0; i < sizeof(known_chargers) / sizeof(known_chargers[0]); i++) {
        if (ctx->online_count >= MAX_ONLINE_FDS) {
            break;
        }
        snprintf(temp_path, sizeof(temp_path), "%s/sys/class/power_supply/%s/online", root, known_chargers[i]);
        int fd = open(temp_path, O_RDONLY | O_CLOEXEC);
        if (fd >= 0) {
            ctx->online_fds[ctx->online_count++] = fd;
        }
    }
    snprintf(temp_path, sizeof(temp_path), "%s/sys/class/power_supply/battery/temp", root);
    ctx->psy_batt_temp_fd = open(temp_path, O_RDONLY | O_CLOEXEC);
    snprintf(temp_path, sizeof(temp_path), "%s/sys/class/power_supply/battery/status", root);
    ctx->psy_batt_status_fd = open(temp_path, O_RDONLY | O_CLOEXEC);

    snprintf(temp_path, sizeof(temp_path), "%s/proc/shell-temp", root);
    ctx->proc_shell_fd = open(temp_path, O_WRONLY | O_CLOEXEC);
}

static void close_ctx(struct daemon_ctx *ctx) {
    for (int i = 0; i < ctx->primary_ntc_count; i++) close(ctx->primary_ntc_fds[i]);
    for (int i = 0; i < ctx->secondary_ntc_count; i++) close(ctx->secondary_ntc_fds[i]);
    for (int i = 0; i < ctx->online_count; i++) close(ctx->online_fds[i]);
    if (ctx->tz_batt_fd >= 0) close(ctx->tz_batt_fd);
    if (ctx->psy_batt_temp_fd >= 0) close(ctx->psy_batt_temp_fd);
    if (ctx->psy_batt_status_fd >= 0) close(ctx->psy_batt_status_fd);
    if (ctx->proc_shell_fd >= 0) close(ctx->proc_shell_fd);
}

static bool is_charging(const struct daemon_ctx *ctx) {
    for (int i = 0; i < ctx->online_count; i++) {
        int val = 0;
        if (pread_int(ctx->online_fds[i], &val) && val > 0) {
            return true;
        }
    }
    char status[32];
    if (pread_token(ctx->psy_batt_status_fd, status, sizeof(status))) {
        if (strcmp(status, "Charging") == 0) {
            return true;
        }
    }
    return false;
}

static bool read_battery_mc(const struct daemon_ctx *ctx, int *out_mc) {
    int v = 0;
    if (pread_int(ctx->tz_batt_fd, &v) && v >= BATT_MIN_VALID_MC && v <= BATT_MAX_VALID_MC) {
        *out_mc = v;
        return true;
    }
    if (pread_int(ctx->psy_batt_temp_fd, &v)) {
        int mc = v * 100;
        if (mc >= BATT_MIN_VALID_MC && mc <= BATT_MAX_VALID_MC) {
            *out_mc = mc;
            return true;
        }
    }
    return false;
}

static int min_valid_ntc(const int *fds, int count, bool *found) {
    int best = 0;
    *found = false;
    for (int i = 0; i < count; i++) {
        int v = 0;
        if (!pread_int(fds[i], &v)) {
            continue;
        }
        if (v < NTC_MIN_VALID_MC || v > NTC_MAX_VALID_MC) {
            continue;
        }
        if (!*found || v < best) {
            best = v;
            *found = true;
        }
    }
    return best;
}

static int compute_target_shell_mc(const struct daemon_ctx *ctx, bool *ok) {
    int batt_mc = 0;
    bool has_batt = read_battery_mc(ctx, &batt_mc);
    bool has_ntc = false;
    int ntc_mc = min_valid_ntc(ctx->primary_ntc_fds, ctx->primary_ntc_count, &has_ntc);
    if (!has_ntc) {
        ntc_mc = min_valid_ntc(ctx->secondary_ntc_fds, ctx->secondary_ntc_count, &has_ntc);
    }

    if (!has_batt && !has_ntc) {
        *ok = false;
        return 0;
    }
    if (!has_batt) {
        batt_mc = ntc_mc;
    }
    if (!has_ntc) {
        ntc_mc = batt_mc;
    }

    /* Cap chassis NTC at batt_mc so momentary SoC CPU load spikes don't inflate back-cover temp. */
    int real_mc = ntc_mc < batt_mc ? ntc_mc : batt_mc;
    int shell_mc = real_mc - SHELL_OFFSET_MC;

    int min_allowed = batt_mc - KERNEL_MAX_DIFF_MC;
    if (real_mc >= NORMAL_LOW_FLOOR_MC && min_allowed < NORMAL_LOW_FLOOR_MC) {
        min_allowed = NORMAL_LOW_FLOOR_MC;
    }
    if (min_allowed < NTC_MIN_VALID_MC) {
        min_allowed = NTC_MIN_VALID_MC;
    }
    int max_allowed = batt_mc + KERNEL_MAX_DIFF_MC;

    if (shell_mc < min_allowed) {
        shell_mc = min_allowed;
    }
    if (shell_mc > max_allowed) {
        shell_mc = max_allowed;
    }
    *ok = true;
    return shell_mc;
}

static bool update_shell_temp_if_needed(struct daemon_ctx *ctx, bool force) {
    if (ctx->proc_shell_fd < 0) {
        return false;
    }
    bool ok = false;
    int target_mc = compute_target_shell_mc(ctx, &ok);
    if (!ok) {
        return false;
    }
    if (!force && ctx->has_written) {
        int diff = target_mc - ctx->last_written_mc;
        if (diff < 0) diff = -diff;
        if (diff < WRITE_HYSTERESIS_MC) {
            return true;
        }
    }
    char line[32];
    for (int zone = 0; zone < 3; zone++) {
        int n = snprintf(line, sizeof(line), "%d %d\n", zone, target_mc);
        if (n > 0) {
            ssize_t w = write(ctx->proc_shell_fd, line, (size_t)n);
            (void)w;
        }
    }
    ctx->last_written_mc = target_mc;
    ctx->has_written = true;
    return true;
}

static int open_power_uevent_socket(void) {
    int fd = socket(PF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC, NETLINK_KOBJECT_UEVENT);
    if (fd < 0) {
        return -1;
    }
    int rcvbuf = 64 * 1024;
    setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &rcvbuf, sizeof(rcvbuf));

    struct sockaddr_nl addr;
    memset(&addr, 0, sizeof(addr));
    addr.nl_family = AF_NETLINK;
    addr.nl_pid = 0;
    addr.nl_groups = 1;
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static bool drain_uevents_has_power_supply(int nl_fd) {
    char buf[4096];
    bool saw_power = false;
    for (;;) {
        ssize_t n = recv(nl_fd, buf, sizeof(buf) - 1, MSG_DONTWAIT);
        if (n <= 0) {
            break;
        }
        buf[n] = '\0';
        for (ssize_t off = 0; off < n; ) {
            const char *field = buf + off;
            size_t len = strlen(field);
            if (strcmp(field, "SUBSYSTEM=power_supply") == 0) {
                saw_power = true;
            }
            off += (ssize_t)len + 1;
        }
    }
    return saw_power;
}

int main(int argc, char **argv) {
    if (argc == 3 && strcmp(argv[1], "--selftest") == 0) {
        const char *mock_root = argv[2];
        sweep_ssr_and_chg_nodes(mock_root);
        struct daemon_ctx ctx;
        init_ctx(&ctx, mock_root);
        bool charging = is_charging(&ctx);
        bool updated = update_shell_temp_if_needed(&ctx, true);
        printf("charging=%d updated=%d shell_mc=%d primary=%d secondary=%d online=%d\n",
               charging ? 1 : 0, updated ? 1 : 0, ctx.last_written_mc,
               ctx.primary_ntc_count, ctx.secondary_ntc_count, ctx.online_count);
        close_ctx(&ctx);
        return updated ? 0 : 1;
    }

    sweep_ssr_and_chg_nodes("");

    struct daemon_ctx ctx;
    init_ctx(&ctx, "");
    update_shell_temp_if_needed(&ctx, true);

    int nl_fd = open_power_uevent_socket();
    if (nl_fd < 0) {
        close_ctx(&ctx);
        return 0;
    }

    struct pollfd pfd;
    pfd.fd = nl_fd;
    pfd.events = POLLIN;

    bool was_charging = is_charging(&ctx);
    int64_t last_sample_ms = monotonic_ms();

    for (;;) {
        bool charging = is_charging(&ctx);
        if (charging != was_charging) {
            update_shell_temp_if_needed(&ctx, false);
            last_sample_ms = monotonic_ms();
            was_charging = charging;
        }

        /*
         * Strict 0-power idle guarantee:
         * When unplugged, timeout = -1 (infinite kernel wait, 0 timers, 0 wakeups).
         * When plugged in, timeout = 10000 ms (10s lightweight pread update).
         */
        int timeout_ms = charging ? CHARGE_POLL_TIMEOUT_MS : -1;
        pfd.revents = 0;
        int rc = poll(&pfd, 1, timeout_ms);
        if (rc < 0) {
            if (errno == EINTR) {
                continue;
            }
            break;
        }
        bool power_event = false;
        if (rc > 0 && (pfd.revents & POLLIN)) {
            power_event = drain_uevents_has_power_supply(nl_fd);
            if (!charging && !power_event) {
                /* Ignore non-power_supply uevents immediately with zero sysfs I/O. */
                continue;
            }
        }

        charging = is_charging(&ctx);
        if (charging) {
            int64_t now_ms = monotonic_ms();
            if (rc == 0 || !was_charging || (now_ms - last_sample_ms) >= MIN_SAMPLE_INTERVAL_MS) {
                update_shell_temp_if_needed(&ctx, false);
                last_sample_ms = now_ms;
            }
        } else if (was_charging) {
            /* Update once on unplug transition, then return to infinite sleep. */
            update_shell_temp_if_needed(&ctx, false);
        }
        was_charging = charging;
    }

    close(nl_fd);
    close_ctx(&ctx);
    return 0;
}
