/* Embedded into the current carrier. All external calls resolve to its PLT.
 * State is a new loader-zeroed word beyond the carrier's existing BSS.
 * Atomics avoid a data race; probes are not single-flight. A concurrent miss
 * completing later may publish a new deadline one second after that miss. */
typedef long long i64;
struct timespec { long tv_sec, tv_nsec; };
extern int carrier_strcmp(const char *, const char *);
extern int carrier_clock_gettime(int, struct timespec *);
extern int original_exists(const char *);
extern i64 missing_until;
static const char target[] = "/sys/class/oplus_chg/wireless/max_w_power";

static i64 monotonic_ns(void) {
    struct timespec now;
    /* CLOCK_MONOTONIC is 1 in Android bionic and Linux. */
    if (carrier_clock_gettime(1, &now) != 0) return 0;
    return now.tv_sec * 1000000000LL + now.tv_nsec;
}
int cached_target(const char *path) {
    if (!path || carrier_strcmp(path, target) != 0) return 0;
    i64 until = __atomic_load_n(&missing_until, __ATOMIC_ACQUIRE);
    if (!until) return 0;
    i64 now = monotonic_ns();
    return now > 0 && now < until;
}
int capability_exists(const char *path) {
    if (!path || carrier_strcmp(path, target) != 0) return original_exists(path);
    if (cached_target(path)) return 0;
    int result = original_exists(path);
    /* The locator proves original_exists returns false only for ENOENT.
     * EACCES and other stat errors must remain present, reaching original
     * fopen/error handling. Never cache a successful value or any online bit. */
    i64 now = result ? 0 : monotonic_ns();
    __atomic_store_n(&missing_until, now > 0 ? now + 1000000000LL : 0,
                     __ATOMIC_RELEASE);
    return result;
}
